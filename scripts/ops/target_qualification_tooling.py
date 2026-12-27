"""Local-run qualification tooling for D1-A rebind, D2-B diagnostics, and D3-A readback.

Provides offline qualification subcommands designed to execute
against local Bronze/Delta/JSONL snapshots without modifying production
defaults (3.7.0 / 1.7.0):

- ``restore-subclasses``: Build isolated P6 Composite copies and recheck owner decisions.
- ``rebind-d1a``: Re-bind and re-sign the ``before-state`` of the 848 ``APPLY``
  entries in ``owner-decisions-v1.jsonl`` against a deterministic pre-owner V40
  snapshot while preserving strict ChEMBL identity (``form_sha256``,
  ``target_components``, accessions, taxon), all 131 ``HOLD``/``REJECT`` rows
  (including all 10 RF-112 refusals), and all 168 ``Multifunctional`` rows.
- ``export-d2b``: Export compact normalized feature slices (JSONL + CSV +
  aggregated summary JSON) for ``step 7`` fallback and
  ``SUBCLASS_REVIEW_REQUIRED`` rows to guide cascade steps 1–6 rule additions.
- ``validate-d3a``: Evaluate the 193 negative scenarios (up to 772 physical
  readbacks) under the D3-A two-class positive-control contract
  (``ADMITTED`` + ``VALID_SEALED_HOLD_OR_UNASSIGNED``) with ``false_admits = 0``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_projection import project_owner
from bioetl.domain.normalization.target_owner_qualification import OwnerQualification
from bioetl.domain.normalization.target_owner_review import (
    OWNER_REVIEW_SHA256,
    OwnerReview,
    owner_reviews,
)
from bioetl.domain.normalization.target_owner_rf003 import (
    qualification_sha256,
    qualify_owner_review,
)
from bioetl.domain.normalization.target_working_subclass_sync import (
    candidate_numeric_identity,
    consistent_accessions,
    owner_evidence,
    owner_source_row,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
    OWNER_QUALIFICATION_SHA256,
    human_owner_qualification,
)
from bioetl.infrastructure.storage.atomic import atomic_write_bytes, atomic_write_text

type Row = Mapping[str, object]

REPO_ROOT = Path(__file__).resolve().parents[2]
_ADMISSION_FILE = "admission-v1.json"
_OWNER_DECISIONS_FILE = "owner-decisions-v1.jsonl"
DEFAULT_CANDIDATE_ROOT = REPO_ROOT / "configs/reference/iuphar/candidate-v4"
DEFAULT_SCENARIOS_PATH = REPO_ROOT / "reports/evidence/14801/scenarios.csv"

D1A_REPORT_SCHEMA = "bioetl_d1a_before_state_rebind_report_v1"
D2B_SUMMARY_SCHEMA = "bioetl_d2b_diagnostic_summary_v1"
D3A_REPORT_SCHEMA = "bioetl_d3a_readback_validation_report_v1"

_EXPECTED_TOTAL_REVIEWS = 979
_EXPECTED_APPLY_COUNT = 848
_EXPECTED_HOLD_REJECT_COUNT = 131
_EXPECTED_RF112_COUNT = 10
_EXPECTED_MULTIFUNCTIONAL_TOTAL = 168
_NULL_LABEL = "<null>"

_ALIAS_CHECK_FIELDS: tuple[str, ...] = (
    "target_id",
    "entity_id",
    "target_type",
    "taxonomy_id",
    "primary_component_id",
    "target_components",
    "component_descriptions",
    "effective_class",
    "effective_subclasses",
    "target_working_subclass",
    "target_subclass_status",
    "decision_status",
)
_SCENARIO_GROUPS = frozenset({"LABEL_BYPASS", "RECONSTRUCTED_103"})
_LEGITIMATE_HOLD_STEP8_REASONS = frozenset(
    {
        "OWNER_REVIEW_HOLD",
        "OUT_OF_SCOPE",
        "INCOMPLETE_IDENTITY_KEY",
        "UNKNOWN_PARENT",
        "NO_ADMITTED_SUBCLASS_EVIDENCE",
        # ADR-065 / ADR-068 explicit nullable exception; not an admitted subclass.
        "SUBCLASS_REVIEW_REQUIRED",
    }
)
_D2B_CSV_COLUMNS: tuple[str, ...] = (
    "target_id",
    "bucket",
    "effective_class",
    "target_working_subclass",
    "effective_subclasses",
    "target_subclass_status",
    "decision_status",
    "iuphar_class",
    "iuphar_match_status",
    "pref_name",
    "taxonomy_id",
    "primary_component_id",
    "component_accessions",
    "component_descriptions",
    "target_ec_numbers",
    "target_xref_go_function",
    "target_gene_synonyms",
    "uniprot_keywords",
    "uniprot_similarity",
    "interpro_xrefs",
    "pfam_xrefs",
    "protein_class_path",
    "cascade_step",
    "cascade_basis",
    "step8_reason",
    "prior_status",
    "prior_reason",
)


def _canonical_json_bytes(payload: object, *, indent: int | None = 2) -> bytes:
    text = (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=indent,
            sort_keys=True,
            separators=(",", ":") if indent is None else None,
        )
        + "\n"
    )
    return text.encode("utf-8")


def _dump_json(path: Path | None, payload: object) -> None:
    raw = _canonical_json_bytes(payload, indent=2)
    if path is None:
        sys.stdout.write(raw.decode("utf-8"))
    else:
        atomic_write_bytes(path, raw)


def _normalize_scalar(value: object) -> object:
    if isinstance(value, str):
        return None if not value.strip() else value
    return value


def _parse_json_object(raw: object) -> dict[str, object] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_json_list(raw: object) -> list[object]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str):
        return _parse_list_string(raw)
    return [raw]


def _parse_list_string(raw: str) -> list[object]:
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return [stripped]
        return list(parsed) if isinstance(parsed, list) else [parsed]
    return [part.strip() for part in stripped.split("|") if part.strip()]


def _field(row: Row, *candidates: str) -> object:
    for key in candidates:
        val = _normalize_scalar(row.get(key))
        if val is not None:
            return val
    return None


def _filter_current(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    if rows and "_is_current" in rows[0]:
        return [row for row in rows if bool(row.get("_is_current"))]
    return rows


def _delta_arrow_table(table: Any) -> Any:
    """Read a Delta snapshot, including older ``deltalake`` builds without ``engine``."""
    try:
        return table.to_pyarrow_table(engine="datafusion")
    except TypeError as exc:
        if "engine" not in str(exc):
            raise
        return table.to_pyarrow_table()


def _load_delta_rows(path: Path) -> list[dict[str, object]]:
    from deltalake import DeltaTable

    table = DeltaTable(str(path))
    arrow_table = _delta_arrow_table(table)
    return _filter_current([dict(row) for row in arrow_table.to_pylist()])


def _load_jsonl_rows(path: Path) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_json_rows(path: Path) -> list[dict[str, object]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return [dict(item) for item in payload]
    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        return [dict(item) for item in payload["rows"]]
    raise ValueError(f"Unsupported JSON table payload in {path}")


def _load_csv_rows(path: Path) -> list[dict[str, object]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [
            {k: _normalize_scalar(v) for k, v in row.items()}
            for row in csv.DictReader(handle)
        ]
    if rows and "_is_current" in rows[0]:
        return [
            row
            for row in rows
            if str(row.get("_is_current")).strip().lower() in {"1", "t", "true", "yes"}
        ]
    return rows


def _load_parquet_rows(path: Path) -> list[dict[str, object]]:
    import pyarrow.parquet as pq

    return _filter_current([dict(row) for row in pq.read_table(path).to_pylist()])


_TABLE_LOADERS: dict[str, Callable[[Path], list[dict[str, object]]]] = {
    ".jsonl": _load_jsonl_rows,
    ".json": _load_json_rows,
    ".csv": _load_csv_rows,
    ".parquet": _load_parquet_rows,
}


def load_table_rows(path: Path) -> list[dict[str, object]]:
    """Read current target rows deterministically from Delta, JSONL, JSON, CSV, or Parquet."""
    if path.is_dir():
        rows = _load_delta_rows(path)
    else:
        loader = _TABLE_LOADERS.get(path.suffix.lower())
        if loader is None:
            raise ValueError(f"Unsupported table format: {path}")
        rows = loader(path)
    return sorted(
        rows,
        key=lambda row: str(_field(row, "target_id", "chembl.target.target_id") or ""),
    )


def _canonical_row(row: Row) -> dict[str, object]:
    """Promote chembl.target.* aliases when unprefixed keys are absent."""
    merged = dict(row)
    prefix = "chembl.target."
    for key, value in row.items():
        if key.startswith(prefix):
            short = key[len(prefix) :]
            if merged.get(short) is None:
                merged[short] = value
    return merged


def _check_composite_aliases(raw_row: Row) -> list[str]:
    return [
        f"alias_mismatch:{field_name}"
        for field_name in _ALIAS_CHECK_FIELDS
        if f"chembl.target.{field_name}" in raw_row
        and field_name in raw_row
        and raw_row[f"chembl.target.{field_name}"] != raw_row[field_name]
    ]


def _check_numeric_field(
    value: object, expected: str, *, mismatch_code: str, invalid_code: str
) -> list[str]:
    try:
        actual = candidate_numeric_identity(value)
    except ValueError:
        return [invalid_code]
    return [] if actual == expected else [mismatch_code]


def _check_target_components(row: Row, component_id: str, accession: str) -> list[str]:
    raw_comp = row.get("target_components")
    if raw_comp is None:
        return []
    comp = _parse_json_object(raw_comp)
    if comp is None:
        return ["target_components_invalid"]
    errors = _check_numeric_field(
        comp.get("component_id"),
        component_id,
        mismatch_code="target_components_component_id_mismatch",
        invalid_code="target_components_component_id_invalid",
    )
    if comp.get("accession") != accession:
        errors.append("target_components_accession_mismatch")
    return errors


def _check_form_sha256(row: Row, expected_sha: str) -> list[str]:
    descriptions = row.get("component_descriptions")
    if not isinstance(descriptions, str) or not descriptions.strip():
        return ["component_descriptions_missing"]
    actual = hashlib.sha256(descriptions.encode("utf-8")).hexdigest()
    return [] if actual == expected_sha else ["form_sha256_mismatch"]


def _verify_identity_binding(
    review: OwnerReview, row: Row, raw_row: Row | None = None
) -> list[str]:
    """Verify strict ChEMBL identity, form_sha256, component_id, taxon, and accession."""
    req = review.request
    errors = _check_composite_aliases(raw_row if raw_row is not None else row)
    if row.get("target_id") != req.target_id:
        errors.append("target_id_mismatch")
    if row.get("entity_id") not in (None, req.entity_id):
        errors.append("entity_id_mismatch")
    if row.get("target_type") != req.entity:
        errors.append("target_type_mismatch")
    errors.extend(
        _check_numeric_field(
            row.get("primary_component_id"),
            req.component_id,
            mismatch_code="primary_component_id_mismatch",
            invalid_code="primary_component_id_invalid",
        )
    )
    errors.extend(
        _check_numeric_field(
            row.get("taxonomy_id"),
            req.taxon,
            mismatch_code="taxonomy_id_mismatch",
            invalid_code="taxonomy_id_invalid",
        )
    )
    if not consistent_accessions(row, req.accession):
        errors.append("accession_mismatch")
    errors.extend(_check_target_components(row, req.component_id, req.accession))
    errors.extend(_check_form_sha256(row, req.form_sha256))
    return errors


def _extract_subclasses(row: Row) -> list[str]:
    items = _parse_json_list(row.get("effective_subclasses"))
    if not all(isinstance(item, str) for item in items):
        raise ValueError("effective_subclasses must contain only strings")
    return sorted({str(item) for item in items if str(item).strip()})


@dataclass(frozen=True, slots=True)
class _OwnerContext:
    policy: CandidatePolicy
    source_sha: str
    ledger_sha: str
    reviews: Mapping[str, OwnerReview]
    raw_by_id: dict[str, bytes]
    verdicts: dict[str, tuple[str, str]]
    apply_ids: list[str]
    hold_reject_ids: list[str]
    rf112_ids: list[str]
    multifunctional_ids: list[str]
    multifunctional_apply_ids: list[str]


def _load_verified_owner_context(
    owner_decisions_path: Path, admission_path: Path
) -> _OwnerContext:
    policy = CandidatePolicy(admission_path.read_bytes())
    raw_owner = owner_decisions_path.read_bytes().replace(b"\r\n", b"\n")
    source_sha = hashlib.sha256(raw_owner).hexdigest()
    if source_sha != OWNER_REVIEW_SHA256:
        raise ValueError(
            f"Unexpected owner-decisions SHA-256: {source_sha} != {OWNER_REVIEW_SHA256}"
        )
    reviews = owner_reviews(raw_owner, policy, layer="target_gold")
    ledger_sha = qualification_sha256(reviews)
    if ledger_sha != OWNER_QUALIFICATION_SHA256:
        raise ValueError(
            f"Unexpected qualification ledger SHA-256: {ledger_sha} != {OWNER_QUALIFICATION_SHA256}"
        )
    raw_by_id = {
        str(json.loads(line)["request"]["target_id"]): line
        for line in raw_owner.splitlines()
        if line.strip()
    }
    verdicts = {tid: qualify_owner_review(review) for tid, review in reviews.items()}
    apply_ids = sorted(tid for tid, (v, _) in verdicts.items() if v == "APPLY")
    hold_reject_ids = sorted(tid for tid, (v, _) in verdicts.items() if v != "APPLY")
    rf112_ids = sorted(
        tid for tid, r in reviews.items() if r.identity_status != "MATCHED_RF112"
    )
    multifunctional_ids = sorted(
        tid
        for tid, r in reviews.items()
        if r.request.previous_working_subclass == "Multifunctional"
    )
    multifunctional_apply_ids = [
        tid for tid in multifunctional_ids if verdicts[tid][0] == "APPLY"
    ]
    _assert_owner_counts(
        reviews=reviews,
        apply_ids=apply_ids,
        hold_reject_ids=hold_reject_ids,
        rf112_ids=rf112_ids,
        multifunctional_ids=multifunctional_ids,
    )
    return _OwnerContext(
        policy=policy,
        source_sha=source_sha,
        ledger_sha=ledger_sha,
        reviews=reviews,
        raw_by_id=raw_by_id,
        verdicts=verdicts,
        apply_ids=apply_ids,
        hold_reject_ids=hold_reject_ids,
        rf112_ids=rf112_ids,
        multifunctional_ids=multifunctional_ids,
        multifunctional_apply_ids=multifunctional_apply_ids,
    )


def _assert_owner_counts(
    *,
    reviews: Mapping[str, OwnerReview],
    apply_ids: list[str],
    hold_reject_ids: list[str],
    rf112_ids: list[str],
    multifunctional_ids: list[str],
) -> None:
    expected = (
        ("reviews", len(reviews), _EXPECTED_TOTAL_REVIEWS),
        ("APPLY rows", len(apply_ids), _EXPECTED_APPLY_COUNT),
        ("HOLD/REJECT rows", len(hold_reject_ids), _EXPECTED_HOLD_REJECT_COUNT),
        ("RF-112 rows", len(rf112_ids), _EXPECTED_RF112_COUNT),
        (
            "Multifunctional rows",
            len(multifunctional_ids),
            _EXPECTED_MULTIFUNCTIONAL_TOTAL,
        ),
    )
    for label, actual, target in expected:
        if actual != target:
            raise ValueError(f"Expected {target} {label}, got {actual}")


def _index_pre_owner_rows(
    pre_owner_rows: Sequence[Row],
) -> dict[str, tuple[dict[str, object], Row]]:
    by_id: dict[str, tuple[dict[str, object], Row]] = {}
    for raw_row in pre_owner_rows:
        canonical = _canonical_row(raw_row)
        tid = str(canonical.get("target_id") or "")
        if not tid:
            continue
        if tid in by_id:
            raise ValueError(f"Duplicate target_id in pre-owner snapshot: {tid}")
        by_id[tid] = (canonical, raw_row)
    return by_id


def _validate_apply_before_state(
    review: OwnerReview,
    policy: CandidatePolicy,
    snap: Row,
    raw_snap: Row,
) -> tuple[list[str], dict[str, object], bool]:
    req = review.request
    errors = _verify_identity_binding(review, snap, raw_snap)
    observed_class = snap.get("effective_class")
    if observed_class != req.previous_class or observed_class != req.proposed_class:
        errors.append(f"parent_class_drift:{req.previous_class}->{observed_class}")
    if (req.proposed_class, review.approved_label) not in policy.vocabulary:
        errors.append("approved_label_outside_vocabulary")

    observed_working = _normalize_scalar(snap.get("target_working_subclass"))
    observed_status = _normalize_scalar(snap.get("target_subclass_status"))
    try:
        observed_subclasses = _extract_subclasses(snap)
    except ValueError:
        errors.append("invalid_effective_subclasses")
        observed_subclasses = []

    multifunctional_ok = False
    if req.operation == "ANNOTATE_ACTIVITY":
        if observed_working != "Multifunctional":
            errors.append(f"multifunctional_scalar_drift:{observed_working}")
        else:
            multifunctional_ok = True
    elif req.operation == "REFINE_FAMILY" and (
        observed_status != "official"
        or observed_working in (None, review.approved_label)
    ):
        errors.append("refine_family_before_state_incompatible")

    field_updates: dict[str, object] = {
        "previous_working_subclass": observed_working,
        "previous_status": observed_status,
        "previous_decision_status": _normalize_scalar(snap.get("decision_status")),
        "previous_subclasses": observed_subclasses,
        "iuphar_class": _normalize_scalar(snap.get("iuphar_class")),
    }
    return sorted(errors), field_updates, multifunctional_ok


def _apply_before_state_updates(
    original_line: bytes, field_updates: Mapping[str, object]
) -> tuple[bytes, list[str]]:
    updated = json.loads(original_line)
    req_dict = updated["request"]
    changed_fields: list[str] = []
    for key, new_val in field_updates.items():
        old_val = req_dict.get(key)
        old_norm = (
            sorted(old_val)
            if key == "previous_subclasses" and isinstance(old_val, list)
            else old_val
        )
        if old_norm != new_val:
            req_dict[key] = new_val
            changed_fields.append(key)
    if not changed_fields:
        return original_line, []
    encoded = json.dumps(
        updated, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return encoded, changed_fields


@dataclass(frozen=True, slots=True)
class RebindResult:
    """Output of deterministic D1-A before-state rebinding."""

    rebound_jsonl: bytes
    report: dict[str, object]


@dataclass(slots=True)
class _RebindAccum:
    violations: list[dict[str, object]]
    output_lines: list[bytes]
    changed_ids: list[str]
    missing_apply_ids: list[str]
    per_operation_changed: Counter[str]
    per_field_changed: Counter[str]
    rebound_unchanged: int = 0
    multifunctional_verified: int = 0


def _new_rebind_accum() -> _RebindAccum:
    return _RebindAccum(
        violations=[],
        output_lines=[],
        changed_ids=[],
        missing_apply_ids=[],
        per_operation_changed=Counter(),
        per_field_changed=Counter(),
    )


def _rebind_hold_or_reject(
    review: OwnerReview, original_line: bytes, accum: _RebindAccum
) -> None:
    if review.request.previous_working_subclass == "Multifunctional":
        accum.multifunctional_verified += 1
    accum.output_lines.append(original_line)


def _rebind_missing_apply(
    tid: str,
    original_line: bytes,
    *,
    allow_partial_snapshot: bool,
    accum: _RebindAccum,
) -> None:
    accum.missing_apply_ids.append(tid)
    if not allow_partial_snapshot:
        accum.violations.append(
            {"target_id": tid, "errors": ["missing_in_pre_owner_snapshot"]}
        )
    accum.output_lines.append(original_line)


def _rebind_apply_row(
    tid: str,
    review: OwnerReview,
    original_line: bytes,
    snap_pair: tuple[dict[str, object], Row],
    policy: CandidatePolicy,
    accum: _RebindAccum,
) -> None:
    errors, field_updates, mf_ok = _validate_apply_before_state(
        review, policy, snap_pair[0], snap_pair[1]
    )
    if mf_ok:
        accum.multifunctional_verified += 1
    if errors:
        accum.violations.append({"target_id": tid, "errors": errors})
        accum.output_lines.append(original_line)
        return
    new_line, changed_fields = _apply_before_state_updates(original_line, field_updates)
    accum.output_lines.append(new_line)
    if not changed_fields:
        accum.rebound_unchanged += 1
        return
    accum.changed_ids.append(tid)
    accum.per_operation_changed[review.request.operation] += 1
    accum.per_field_changed.update(changed_fields)


def _build_rebind_report(
    ctx: _OwnerContext,
    accum: _RebindAccum,
    *,
    snapshot_row_count: int,
    allow_partial_snapshot: bool,
    rebound_bytes: bytes,
) -> dict[str, object]:
    return {
        "schema_version": D1A_REPORT_SCHEMA,
        "source_registry_sha256": ctx.source_sha,
        "source_qualification_ledger_sha256": ctx.ledger_sha,
        "rebound_registry_sha256": hashlib.sha256(rebound_bytes).hexdigest(),
        "snapshot_row_count": snapshot_row_count,
        "allow_partial_snapshot": allow_partial_snapshot,
        "counts": {
            "total_reviews": len(ctx.reviews),
            "apply_total": len(ctx.apply_ids),
            "rebound_changed": len(accum.changed_ids),
            "rebound_unchanged": accum.rebound_unchanged,
            "missing_apply_in_snapshot": len(accum.missing_apply_ids),
            "preserved_hold_reject": len(ctx.hold_reject_ids),
            "rf112_preserved": len(ctx.rf112_ids),
            "multifunctional_total": len(ctx.multifunctional_ids),
            "multifunctional_apply": len(ctx.multifunctional_apply_ids),
            "multifunctional_hold": len(ctx.multifunctional_ids)
            - len(ctx.multifunctional_apply_ids),
            "multifunctional_verified": accum.multifunctional_verified,
            "violations": len(accum.violations),
        },
        "per_operation_changed": dict(sorted(accum.per_operation_changed.items())),
        "per_field_changed": dict(sorted(accum.per_field_changed.items())),
        "changed_target_ids": accum.changed_ids,
        "missing_apply_target_ids": accum.missing_apply_ids,
        "violations": accum.violations,
        "passed": len(accum.violations) == 0,
    }


def rebind_d1a_owner_decisions(
    *,
    owner_decisions_path: Path,
    admission_path: Path,
    pre_owner_rows: Sequence[Row],
    allow_partial_snapshot: bool = False,
) -> RebindResult:
    """Re-bind the 848 APPLY before-states against a deterministic pre-owner V40 snapshot."""
    ctx = _load_verified_owner_context(owner_decisions_path, admission_path)
    by_id = _index_pre_owner_rows(pre_owner_rows)
    accum = _new_rebind_accum()

    for tid in sorted(ctx.raw_by_id):
        original_line = ctx.raw_by_id[tid]
        review = ctx.reviews[tid]
        verdict, _ = ctx.verdicts[tid]
        if verdict != "APPLY":
            _rebind_hold_or_reject(review, original_line, accum)
            continue
        snap_pair = by_id.get(tid)
        if snap_pair is None:
            _rebind_missing_apply(
                tid,
                original_line,
                allow_partial_snapshot=allow_partial_snapshot,
                accum=accum,
            )
            continue
        _rebind_apply_row(tid, review, original_line, snap_pair, ctx.policy, accum)

    rebound_bytes = b"\n".join(accum.output_lines) + b"\n"
    report = _build_rebind_report(
        ctx,
        accum,
        snapshot_row_count=len(by_id),
        allow_partial_snapshot=allow_partial_snapshot,
        rebound_bytes=rebound_bytes,
    )
    return RebindResult(rebound_jsonl=rebound_bytes, report=report)


def _extract_id_list(raw: object, *, key: str = "id") -> list[str]:
    result: list[str] = []
    for item in _parse_json_list(raw):
        if isinstance(item, dict) and item.get(key):
            result.append(str(item[key]))
        elif isinstance(item, str) and item.strip():
            result.append(item.strip())
    return sorted(set(result))


def _protein_class_path(row: Row) -> str:
    """Read L1–L5 in order, rejecting contradictory aliases within a level."""
    parts: list[str] = []
    for level in range(1, 6):
        aliases = (
            f"target_protein_class_name_L{level}",
            f"chembl.target_protein_classification.target_protein_class_name_l{level}",
            f"protein_class_l{level}",
            f"chembl.target_protein_classification.l{level}",
        )
        names = {
            str(value).strip()
            for key in aliases
            if (value := _normalize_scalar(row.get(key))) is not None
        }
        if len(names) > 1:
            raise ValueError(
                f"Conflicting protein classes for {row.get('target_id')} at L{level}"
            )
        if names:
            parts.append(names.pop())
    return " > ".join(parts)


@dataclass(frozen=True, slots=True)
class _RowDiagnosticMeta:
    cascade_step: object
    cascade_basis: object
    step8_step: object
    step8_reason: object
    prior_status: object
    prior_reason: object
    is_step7: bool
    is_review_required: bool


def _extract_diagnostic_meta(row: Row) -> _RowDiagnosticMeta:
    evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
    cascade = evidence.get("candidate_cascade")
    cascade_dict = cascade if isinstance(cascade, dict) else {}
    step8 = evidence.get("candidate_step8")
    step8_dict = step8 if isinstance(step8, dict) else {}
    prior = evidence.get("prior_subclass_evidence")
    prior_dict = prior if isinstance(prior, dict) else {}

    cascade_step = cascade_dict.get("step")
    step8_reason = step8_dict.get("reason")
    status = str(_normalize_scalar(row.get("target_subclass_status")) or "")
    is_step7 = cascade_step == 7 or (
        status == "fallback" and evidence.get("reason") == "candidate_step_7"
    )
    return _RowDiagnosticMeta(
        cascade_step=cascade_step,
        cascade_basis=cascade_dict.get("basis"),
        step8_step=step8_dict.get("step"),
        step8_reason=step8_reason,
        prior_status=prior_dict.get("status") or evidence.get("status"),
        prior_reason=prior_dict.get("reason") or evidence.get("reason"),
        is_step7=is_step7,
        is_review_required=step8_reason == "SUBCLASS_REVIEW_REQUIRED",
    )


def _extract_diagnostic_features(
    row: Row,
) -> tuple[list[str], list[str], list[str], list[str], str, str]:
    joined = _parse_json_object(row.get("candidate_joined_protein")) or {}
    pfam = _extract_id_list(
        _field(row, "pfam_xrefs", "uniprot.protein.pfam_xrefs")
        or joined.get("pfam_xrefs")
    )
    interpro = _extract_id_list(
        _field(row, "interpro_xrefs", "uniprot.protein.interpro_xrefs")
        or joined.get("interpro_xrefs")
    )
    go_terms = _extract_id_list(
        _field(row, "target_xref_go_function") or joined.get("go_terms")
    )
    keywords = _extract_id_list(
        _field(row, "uniprot_keywords", "uniprot.protein.keywords")
        or joined.get("keywords"),
        key="name",
    )
    similarity = str(
        _field(row, "similarity_comment", "uniprot.protein.similarity_comment")
        or joined.get("similarity_comment")
        or ""
    )
    return pfam, interpro, go_terms, keywords, similarity, _protein_class_path(row)


def _build_diagnostic_record(
    tid: str,
    row: Row,
    meta: _RowDiagnosticMeta,
    features: tuple[list[str], list[str], list[str], list[str], str, str],
) -> dict[str, object]:
    pfam, interpro, go_terms, keywords, similarity, pclass_path = features
    eff_class = str(_normalize_scalar(row.get("effective_class")) or "")
    status = str(_normalize_scalar(row.get("target_subclass_status")) or "")
    return {
        "target_id": tid,
        "bucket": "step_7_fallback" if meta.is_step7 else "subclass_review_required",
        "effective_class": eff_class or None,
        "target_working_subclass": _normalize_scalar(
            row.get("target_working_subclass")
        ),
        "effective_subclasses": row.get("effective_subclasses"),
        "target_subclass_status": status or None,
        "decision_status": _normalize_scalar(row.get("decision_status")),
        "iuphar_class": _normalize_scalar(row.get("iuphar_class")),
        "iuphar_match_status": _normalize_scalar(row.get("iuphar_match_status")),
        "pref_name": _normalize_scalar(row.get("pref_name")),
        "taxonomy_id": _normalize_scalar(row.get("taxonomy_id")),
        "primary_component_id": _normalize_scalar(row.get("primary_component_id")),
        "component_accessions": row.get("component_accessions"),
        "component_descriptions": row.get("component_descriptions"),
        "target_ec_numbers": row.get("target_ec_numbers"),
        "target_xref_go_function": "|".join(go_terms) if go_terms else None,
        "target_gene_synonyms": row.get("target_gene_synonyms"),
        "uniprot_keywords": "|".join(keywords) if keywords else None,
        "uniprot_similarity": similarity or None,
        "interpro_xrefs": "|".join(interpro) if interpro else None,
        "pfam_xrefs": "|".join(pfam) if pfam else None,
        "protein_class_path": pclass_path or None,
        "cascade_step": meta.cascade_step,
        "cascade_basis": meta.cascade_basis,
        "step8_reason": meta.step8_reason,
        "prior_status": meta.prior_status,
        "prior_reason": meta.prior_reason,
    }


def _record_step_distribution(
    meta: _RowDiagnosticMeta,
    working: object,
    status: str,
    step_counts: Counter[str],
    step8_reason_counts: Counter[str],
) -> None:
    if meta.cascade_step is not None:
        step_counts[f"step_{meta.cascade_step}"] += 1
    elif meta.step8_reason:
        step8_reason_counts[str(meta.step8_reason)] += 1
    elif working is not None:
        step_counts[f"non_cascade:{status or 'unknown'}"] += 1
    else:
        step_counts["unassigned_no_step8"] += 1


@dataclass(frozen=True, slots=True)
class DiagnosticExportResult:
    """Outputs of the D2-B diagnostic feature exporter."""

    rows: list[dict[str, object]]
    summary: dict[str, object]


@dataclass(slots=True)
class _D2BAccum:
    exported: list[dict[str, object]]
    step_counts: Counter[str]
    step8_reason_counts: Counter[str]
    step7_by_class: Counter[str]
    review_by_class: Counter[str]
    review_by_status: Counter[str]
    review_by_decision: Counter[str]
    step7_pfam: Counter[str]
    step7_interpro: Counter[str]
    step7_go: Counter[str]
    step7_keywords: Counter[str]
    step7_protein_class: Counter[str]
    pre_step8_assigned: int = 0


def _new_d2b_accum() -> _D2BAccum:
    return _D2BAccum(
        exported=[],
        step_counts=Counter(),
        step8_reason_counts=Counter(),
        step7_by_class=Counter(),
        review_by_class=Counter(),
        review_by_status=Counter(),
        review_by_decision=Counter(),
        step7_pfam=Counter(),
        step7_interpro=Counter(),
        step7_go=Counter(),
        step7_keywords=Counter(),
        step7_protein_class=Counter(),
    )


def _accumulate_step7_features(
    accum: _D2BAccum,
    *,
    eff_class: str,
    pfam: list[str],
    interpro: list[str],
    go_terms: list[str],
    keywords: list[str],
    pclass_path: str,
) -> None:
    accum.step7_by_class[eff_class or _NULL_LABEL] += 1
    accum.step7_pfam.update(pfam)
    accum.step7_interpro.update(interpro)
    accum.step7_go.update(go_terms)
    accum.step7_keywords.update(keywords)
    if pclass_path:
        accum.step7_protein_class[pclass_path] += 1


def _accumulate_review_required(
    accum: _D2BAccum, row: Row, *, eff_class: str, status: str
) -> None:
    accum.review_by_class[eff_class or _NULL_LABEL] += 1
    accum.review_by_status[status or _NULL_LABEL] += 1
    decision = str(_normalize_scalar(row.get("decision_status")) or _NULL_LABEL)
    accum.review_by_decision[decision] += 1


def _accumulate_d2b_row(accum: _D2BAccum, raw_row: Row) -> None:
    row = _canonical_row(raw_row)
    tid = str(row.get("target_id") or "")
    if not tid:
        return
    meta = _extract_diagnostic_meta(row)
    working = _normalize_scalar(row.get("target_working_subclass"))
    status = str(_normalize_scalar(row.get("target_subclass_status")) or "")
    eff_class = str(_normalize_scalar(row.get("effective_class")) or "")
    if working is not None and not meta.is_step7 and meta.step8_step != 8:
        accum.pre_step8_assigned += 1
    _record_step_distribution(
        meta, working, status, accum.step_counts, accum.step8_reason_counts
    )
    if not meta.is_step7 and not meta.is_review_required:
        return
    features = _extract_diagnostic_features(row)
    pfam, interpro, go_terms, keywords, _, pclass_path = features
    if meta.is_step7:
        _accumulate_step7_features(
            accum,
            eff_class=eff_class,
            pfam=pfam,
            interpro=interpro,
            go_terms=go_terms,
            keywords=keywords,
            pclass_path=pclass_path,
        )
    else:
        _accumulate_review_required(accum, row, eff_class=eff_class, status=status)
    accum.exported.append(_build_diagnostic_record(tid, row, meta, features))


def _build_d2b_summary(
    accum: _D2BAccum, *, table_label: str, total_rows: int
) -> dict[str, object]:
    return {
        "schema_version": D2B_SUMMARY_SCHEMA,
        "table_label": table_label,
        "total_rows": total_rows,
        "pre_step8_assigned_count": accum.pre_step8_assigned,
        "step_7_fallback_count": sum(accum.step7_by_class.values()),
        "subclass_review_required_count": sum(accum.review_by_class.values()),
        "step_distribution": dict(sorted(accum.step_counts.items())),
        "step8_reason_distribution": dict(sorted(accum.step8_reason_counts.items())),
        "step_7_by_effective_class": dict(sorted(accum.step7_by_class.items())),
        "subclass_review_required_by_class": dict(
            sorted(accum.review_by_class.items())
        ),
        "subclass_review_required_by_status": dict(
            sorted(accum.review_by_status.items())
        ),
        "subclass_review_required_by_decision_status": dict(
            sorted(accum.review_by_decision.items())
        ),
        "top_step_7_pfam": dict(accum.step7_pfam.most_common(30)),
        "top_step_7_interpro": dict(accum.step7_interpro.most_common(30)),
        "top_step_7_go_function": dict(accum.step7_go.most_common(30)),
        "top_step_7_keywords": dict(accum.step7_keywords.most_common(30)),
        "top_step_7_protein_class_paths": dict(
            accum.step7_protein_class.most_common(30)
        ),
    }


def export_d2b_diagnostics(
    table_rows: Sequence[Row],
    *,
    table_label: str = "candidate_table",
) -> DiagnosticExportResult:
    """Extract step-7 fallback and SUBCLASS_REVIEW_REQUIRED feature rows and summary."""
    accum = _new_d2b_accum()
    for raw_row in table_rows:
        _accumulate_d2b_row(accum, raw_row)
    accum.exported.sort(key=lambda item: (str(item["bucket"]), str(item["target_id"])))
    summary = _build_d2b_summary(
        accum, table_label=table_label, total_rows=len(table_rows)
    )
    return DiagnosticExportResult(rows=accum.exported, summary=summary)


def _write_d2b_jsonl(path: Path, rows: Sequence[Mapping[str, object]]) -> None:
    lines = [
        json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        for row in rows
    ]
    atomic_write_text(path, ("\n".join(lines) + ("\n" if lines else "")))


def _write_d2b_csv(path: Path, rows: Sequence[Mapping[str, object]]) -> None:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(_D2B_CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                col: "" if row.get(col) is None else row.get(col)
                for col in _D2B_CSV_COLUMNS
            }
        )
    atomic_write_text(path, buf.getvalue())


def write_d2b_outputs(
    result: DiagnosticExportResult,
    *,
    output_jsonl: Path | None,
    output_csv: Path | None,
    output_summary: Path | None,
) -> None:
    """Atomically write D2-B JSONL, CSV, and summary artifacts."""
    if output_jsonl is not None:
        _write_d2b_jsonl(output_jsonl, result.rows)
    if output_csv is not None:
        _write_d2b_csv(output_csv, result.rows)
    _dump_json(output_summary, result.summary)


def _load_193_scenarios(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            row
            for row in csv.DictReader(handle)
            if row.get("group") in _SCENARIO_GROUPS
        ]


def _mutate_scenario_row(
    row: Row, case: Mapping[str, str]
) -> tuple[dict[str, object], str, bool]:
    """Apply the scenario mutation identically to test_rf007_15159_prep._mutate."""
    actual = _parse_json_list(row.get("effective_subclasses"))
    copy = json.loads(case["copy_labels"])
    mutation = case["mutation"]
    if mutation == "unbound_label_only" and actual == copy:
        mutation = "remove_support"
    mutated = dict(row)
    if mutation == "remove_support":
        mutated["target_subclass_evidence"] = "{}"
        mutated["classification_evidence_refs"] = "[]"
        mutated["target_subclass_status"] = "unassigned"
    else:
        mutated["effective_subclasses"] = json.dumps(copy)
    is_noop = all(
        mutated.get(k) == row.get(k)
        for k in (
            "effective_subclasses",
            "target_subclass_evidence",
            "classification_evidence_refs",
            "target_subclass_status",
        )
    )
    return mutated, mutation, is_noop


def _is_legitimate_hold_or_unassigned(
    row: Row,
    reviews: Mapping[str, OwnerReview] | None,
) -> tuple[bool, str]:
    """Check whether an unassigned row has a legitimate HOLD/REJECT or step-8 reason."""
    if _normalize_scalar(row.get("target_working_subclass")) is not None:
        return False, "assigned"
    tid = str(row.get("target_id") or "")
    evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
    if "owner_review_disposition" in evidence or "owner_review_hold" in evidence:
        return True, "owner_review_hold_evidence"
    step8 = evidence.get("candidate_step8")
    if (
        isinstance(step8, dict)
        and str(step8.get("reason")) in _LEGITIMATE_HOLD_STEP8_REASONS
    ):
        return True, f"step8:{step8['reason']}"
    if reviews is not None and tid in reviews:
        verdict, reason = qualify_owner_review(reviews[tid])
        if verdict in {"HOLD", "REJECT"}:
            return True, f"rf003:{verdict}:{reason}"
    return False, "unexplained_unassigned"


def _validate_readback_row(
    row: Row,
    *,
    owner_layer: str,
    compact_composite_gold: bool,
) -> bool:
    if compact_composite_gold:
        fields = composite_classification_fields_for_version("2.0.0")
        row = {
            "target_id": row["target_id"],
            **{key: row[key] for key in fields if key in row},
        }
    # Native Composite Gold also drops seed component columns. As in the
    # published V2 schema, recover their scope from the bound EC observation.
    if compact_composite_gold or owner_layer in {
        "composite_gold",
        "composite_gold_classification_projection",
    }:
        return valid_projected_effective_subclasses(
            row,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=owner_layer,
        )
    return valid_effective_subclasses(
        row,
        projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
        owner_layer=owner_layer,
    )


@dataclass(frozen=True, slots=True)
class ReadbackSpec:
    """One named physical readback table for D3-A validation."""

    name: str
    owner_layer: str
    rows: Sequence[Row]
    compact_composite_gold: bool = False


def _evaluate_scenario_case(
    spec: ReadbackSpec,
    case: Mapping[str, str],
    row: Row | None,
    *,
    reviews: Mapping[str, OwnerReview] | None,
    seal_scope: Any | None,
) -> tuple[str, dict[str, object] | None]:
    tid = case["target_id"]
    if row is None:
        return "missing_target", {
            "readback": spec.name,
            "target_id": tid,
            "case_id": case["case_id"],
            "status": "MISSING_TARGET",
        }

    if seal_scope is not None and owner_evidence(row):
        seal_scope.seal((spec.owner_layer,), tid, owner_source_row(row))

    mutated, applied_mutation, is_noop = _mutate_scenario_row(row, case)
    orig_valid = _validate_readback_row(
        row,
        owner_layer=spec.owner_layer,
        compact_composite_gold=spec.compact_composite_gold,
    )
    mut_valid = _validate_readback_row(
        mutated,
        owner_layer=spec.owner_layer,
        compact_composite_gold=spec.compact_composite_gold,
    )
    if mut_valid:
        return "false_admits", {
            "readback": spec.name,
            "target_id": tid,
            "case_id": case["case_id"],
            "status": "FALSE_ADMIT",
            "mutation": applied_mutation,
        }
    if is_noop:
        return "mutation_noop", {
            "readback": spec.name,
            "target_id": tid,
            "case_id": case["case_id"],
            "status": "MUTATION_NOOP",
        }
    return _classify_original_positive_control(
        spec.name, case, row, orig_valid, reviews
    )


def _classify_original_positive_control(
    readback_name: str,
    case: Mapping[str, str],
    row: Row,
    orig_valid: bool,
    reviews: Mapping[str, OwnerReview] | None,
) -> tuple[str, dict[str, object] | None]:
    if not orig_valid:
        return "original_invalid", {
            "readback": readback_name,
            "target_id": case["target_id"],
            "case_id": case["case_id"],
            "status": "ORIGINAL_INVALID",
            "reason": "validator_rejected_original",
        }
    assigned = _normalize_scalar(
        row.get("target_working_subclass")
    ) is not None and bool(_parse_json_list(row.get("effective_subclasses")))
    if assigned:
        return "admitted", None
    legitimate, hold_basis = _is_legitimate_hold_or_unassigned(row, reviews)
    if legitimate:
        return "valid_sealed_hold_or_unassigned", None
    return "original_invalid", {
        "readback": readback_name,
        "target_id": case["target_id"],
        "case_id": case["case_id"],
        "status": "ORIGINAL_INVALID",
        "reason": hold_basis,
    }


def _evaluate_readback_spec(
    spec: ReadbackSpec,
    cases: Sequence[Mapping[str, str]],
    *,
    reviews: Mapping[str, OwnerReview] | None,
    seal_scope: Any | None,
    totals: Counter[str],
    failures: list[dict[str, object]],
) -> dict[str, object]:
    by_id: dict[str, dict[str, object]] = {}
    for raw_row in spec.rows:
        canonical = _canonical_row(raw_row)
        tid = str(canonical.get("target_id") or "")
        if tid:
            by_id[tid] = canonical

    counts: Counter[str] = Counter()
    for case in cases:
        outcome, failure = _evaluate_scenario_case(
            spec,
            case,
            by_id.get(case["target_id"]),
            reviews=reviews,
            seal_scope=seal_scope,
        )
        counts[outcome] += 1
        if failure is not None:
            failures.append(failure)

    totals.update(counts)
    return {
        "owner_layer": spec.owner_layer,
        "compact_composite_gold": spec.compact_composite_gold,
        "scenarios_evaluated": len(cases),
        "admitted": counts["admitted"],
        "valid_sealed_hold_or_unassigned": counts["valid_sealed_hold_or_unassigned"],
        "original_invalid": counts["original_invalid"],
        "mutation_noop": counts["mutation_noop"],
        "missing_target": counts["missing_target"],
        "false_admits": counts["false_admits"],
    }


def validate_d3a_readbacks(
    *,
    scenarios_path: Path,
    readbacks: Sequence[ReadbackSpec],
    owner_decisions_path: Path | None = None,
    admission_path: Path | None = None,
    seal_live_owner_rows: bool = True,
) -> dict[str, object]:
    """Validate 193 scenarios across physical readbacks using the D3-A two-class contract."""
    cases = _load_193_scenarios(scenarios_path)
    if len(cases) != 193:
        raise ValueError(f"Expected 193 scenarios, found {len(cases)}")

    policy: CandidatePolicy | None = None
    owner_raw: bytes | None = None
    reviews: Mapping[str, OwnerReview] | None = None
    if owner_decisions_path is not None and admission_path is not None:
        policy = CandidatePolicy(admission_path.read_bytes())
        owner_raw = owner_decisions_path.read_bytes().replace(b"\r\n", b"\n")
        reviews = owner_reviews(owner_raw, policy, layer="target_gold")

    per_readback: dict[str, dict[str, object]] = {}
    totals: Counter[str] = Counter()
    failures: list[dict[str, object]] = []

    if seal_live_owner_rows and owner_raw is not None and policy is not None:
        with human_owner_qualification(owner_raw, policy) as scope:
            for spec in readbacks:
                per_readback[spec.name] = _evaluate_readback_spec(
                    spec,
                    cases,
                    reviews=reviews,
                    seal_scope=scope,
                    totals=totals,
                    failures=failures,
                )
    else:
        for spec in readbacks:
            per_readback[spec.name] = _evaluate_readback_spec(
                spec,
                cases,
                reviews=reviews,
                seal_scope=None,
                totals=totals,
                failures=failures,
            )

    passed = (
        totals["false_admits"] == 0
        and totals["original_invalid"] == 0
        and totals["mutation_noop"] == 0
        and totals["missing_target"] == 0
        and len(readbacks) > 0
    )
    return {
        "schema_version": D3A_REPORT_SCHEMA,
        "positive_control_contract": "D3-A:two_class(ADMITTED + VALID_SEALED_HOLD_OR_UNASSIGNED)",
        "scenarios_count": len(cases),
        "readback_count": len(readbacks),
        "total_readbacks": len(cases) * len(readbacks),
        "totals": {
            "admitted": totals["admitted"],
            "valid_sealed_hold_or_unassigned": totals[
                "valid_sealed_hold_or_unassigned"
            ],
            "original_invalid": totals["original_invalid"],
            "mutation_noop": totals["mutation_noop"],
            "missing_target": totals["missing_target"],
            "false_admits": totals["false_admits"],
        },
        "per_readback": per_readback,
        "failures": failures,
        "passed": passed,
    }


def _parse_readback_arg(raw: str) -> tuple[str, str, Path, bool]:
    """Parse NAME=LAYER:PATH[:compact] CLI spec."""
    if "=" not in raw:
        raise ValueError(f"Expected NAME=LAYER:PATH[:compact], got: {raw}")
    name, rest = raw.split("=", 1)
    parts = rest.split(":", 1)
    if len(parts) != 2:
        raise ValueError(f"Expected NAME=LAYER:PATH[:compact], got: {raw}")
    layer, path_part = parts
    compact = path_part.endswith(":compact")
    if compact:
        path_part = path_part[: -len(":compact")]
    return name.strip(), layer.strip(), Path(path_part), compact


def _cmd_rebind_d1a(args: argparse.Namespace) -> int:
    rows = load_table_rows(args.pre_owner_snapshot)
    result = rebind_d1a_owner_decisions(
        owner_decisions_path=args.owner_decisions,
        admission_path=args.admission,
        pre_owner_rows=rows,
        allow_partial_snapshot=bool(args.allow_partial_snapshot),
    )
    if result.report["passed"] and args.output_jsonl is not None:
        atomic_write_bytes(args.output_jsonl, result.rebound_jsonl)
    _dump_json(args.report, result.report)
    return 0 if result.report["passed"] else 2


def _cmd_export_d2b(args: argparse.Namespace) -> int:
    rows = load_table_rows(args.input_table)
    result = export_d2b_diagnostics(
        rows, table_label=args.label or args.input_table.name
    )
    write_d2b_outputs(
        result,
        output_jsonl=args.output_jsonl,
        output_csv=args.output_csv,
        output_summary=args.output_summary,
    )
    return 0


def _cmd_validate_d3a(args: argparse.Namespace) -> int:
    specs: list[ReadbackSpec] = []
    for raw in args.readback:
        name, layer, path, compact = _parse_readback_arg(raw)
        specs.append(
            ReadbackSpec(
                name=name,
                owner_layer=layer,
                rows=load_table_rows(path),
                compact_composite_gold=compact,
            )
        )
    report = validate_d3a_readbacks(
        scenarios_path=args.scenarios,
        readbacks=specs,
        owner_decisions_path=args.owner_decisions,
        admission_path=args.admission,
        seal_live_owner_rows=not args.no_live_seal,
    )
    _dump_json(args.output, report)
    return 0 if report["passed"] else 2


# Isolated Composite readback. Never modify the classifier's pre-owner state.
_SUBCLASSES = "effective_subclasses"
_UNRESOLVED = ["Unresolved enzyme subclass"]


def restored_subclasses(raw: str | None, previous: Sequence[str]) -> str | None:
    """Restore only explicit placeholders. Preserve nulls and informative arrays."""
    if raw is None:
        return None
    observed = json.loads(raw)
    if not isinstance(observed, list) or not all(isinstance(x, str) for x in observed):
        raise ValueError("Expected a JSON array of subclass labels")
    if observed != [] and observed != _UNRESOLVED:
        return raw
    if isinstance(previous, str) or not all(
        isinstance(x, str) and x.strip() for x in previous
    ):
        raise ValueError("Invalid original subclasses")
    if not previous or _UNRESOLVED[0] in previous:
        return raw
    return json.dumps(list(previous), ensure_ascii=False, separators=(",", ":"))


def _file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_digest(path: Path, expected: str) -> None:
    if _file_hash(path) != expected:
        raise ValueError(f"Input fingerprint mismatch: {path.name}")


def _parent_review_status(parent: object, old_parent: object) -> str:
    """Describe the observed parent without proposing a replacement."""
    if parent is None and old_parent:
        return "missing"
    return "changed" if parent != old_parent else "unchanged"


def _restoration_plan(
    silver: Mapping[str, Row], gold: Mapping[str, Row], registry: Sequence[Row]
) -> dict[str, dict[str, Any]]:
    """Use one decision per target for both layers, including held cases."""
    if silver.keys() != gold.keys():
        raise ValueError("Composite Silver and Gold IDs differ")
    plan: dict[str, dict[str, Any]] = {}
    for request in registry:
        key = request["target_id"]
        if not isinstance(key, str) or not key or key in plan or key not in silver:
            raise ValueError(f"Duplicate or missing target: {key}")
        row = silver[key]
        if row != gold[key]:
            raise ValueError(f"Composite classification mismatch: {key}")
        before = row[_SUBCLASSES]
        previous = request["previous_subclasses"]
        if not isinstance(previous, list) or (
            before is not None and not isinstance(before, str)
        ):
            raise ValueError(f"Invalid subclass encoding: {key}")
        after = restored_subclasses(before, previous)
        parent = row["effective_class"]
        old_parent = request["previous_class"]
        plan[key] = {
            "target_id": key,
            "before": before,
            "after": after,
            "prior_class": old_parent,
            "current_class": parent,
            "parent_review": _parent_review_status(parent, old_parent),
        }
    return plan


def _changed_row(
    row: dict[str, Any], replacements: Mapping[str, str], *, silver: bool
) -> None:
    """Refresh only the derived Silver digest. No owner decision is issued here."""
    key = row["target_id"]
    if key not in replacements:
        return
    if silver:
        from bioetl.application.composite.helpers.target_classification_features import (
            row_hash,
        )

        if row_hash(row) != row["content_hash"]:
            raise ValueError(f"Stale source content_hash: {key}")
    row[_SUBCLASSES] = replacements[key]
    if silver:
        new_hash = row_hash(row)
        if not new_hash or new_hash == row["content_hash"]:
            raise ValueError(f"Unbound classification digest: {key}")
        row["content_hash"] = new_hash


_SILVER = "composite_silver_classification_projection"
_GOLD = "composite_gold_classification_projection"
_FIELD = "effective_subclasses"
_REQUIRED = frozenset(
    {
        "target_id",
        "target_type",
        "effective_class",
        _FIELD,
        "target_working_subclass",
        "target_subclass_status",
        "target_subclass_evidence",
        "decision_status",
        "iuphar_class",
    }
)

type OwnerRow = dict[str, object]


def _read_owner_trace(path: Path, ids: set[str]) -> dict[str, OwnerRow]:
    """Require four identical inputs per reviewed Composite target."""
    rows: dict[str, OwnerRow] = {}
    counts: Counter[str] = Counter()
    with path.open("rb") as source:
        for line in source:
            event = json.loads(line)
            if event["composite"] is not True or event["method"] != "project_owner":
                continue
            before = event["before"]
            target = before["target_id"]
            if target not in ids:
                continue
            if (
                not _REQUIRED <= before.keys()
                or rows.setdefault(target, before) != before
            ):
                raise ValueError(
                    f"Incomplete or conflicting pre-owner input for {target}"
                )
            counts[target] += 1
    if rows.keys() != ids or set(counts.values()) != {4}:
        raise ValueError("Expected four pre-owner observations per reviewed target")
    return rows


def _owner_snapshot(root: Path, trace: Path, ids: set[str]) -> dict[str, OwnerRow]:
    from deltalake import DeltaTable

    before = _read_owner_trace(trace, ids)
    table = DeltaTable(str(root / "data/output/silver/composite/target"))
    records: dict[str, OwnerRow] = {}
    for batch in table.to_pyarrow_dataset().to_batches(
        batch_size=128, use_threads=False
    ):
        for row in batch.to_pylist():
            target = row["target_id"]
            if target not in ids:
                continue
            if target in records or row["target_type"] != before[target]["target_type"]:
                raise ValueError(f"Ambiguous Silver identity for {target}")
            records[target] = {**row, **before[target]}
    if records.keys() != ids:
        raise ValueError("Missing reviewed target in Composite Silver")
    return records


def _run_owner_check(
    scope: OwnerQualification,
    policy: CandidatePolicy,
    reviews: Mapping[str, OwnerReview],
    inputs: Mapping[str, OwnerRow],
    replacements: Mapping[str, str],
) -> dict[str, OwnerRow]:
    results: dict[str, OwnerRow] = {}
    for target, before in sorted(inputs.items()):
        review = reviews[target]
        row = before.copy()
        if target in replacements:
            labels = json.loads(replacements[target])
            if not labels or labels != sorted(review.request.previous_subclasses):
                raise ValueError(f"Unbound replacement for {target}")
            if json.loads(str(row[_FIELD])) not in ([], ["Unresolved enzyme subclass"]):
                raise ValueError(f"Non-placeholder pre-owner array for {target}")
            row[_FIELD] = replacements[target]
        check = "PASS"
        try:
            review.check_original(row)
        except ValueError as exc:
            check = str(exc)
        project_owner(review, row, policy, composite=True)
        result = scope.dispositions[_GOLD][target]
        if result != scope.dispositions[_SILVER][target]:
            raise ValueError(f"Owner layers disagree for {target}")
        results[target] = {
            "target_id": target,
            "decision_id": result["decision_id"],
            "disposition": result["disposition"],
            "reason": result["reason"],
            "original_check": check,
            "write_gate": scope.authorizations[target].verdict,
        }
    return results


def recheck(
    root: Path,
    trace: Path,
    pins: tuple[str, str],
    replacements: dict[str, str],
) -> list[OwnerRow]:
    """Compare the original and restored inputs in separate in-memory scopes."""
    from scripts.ops.target_classification_migration import _owner_qualification_context

    registry = root / "configs/reference/iuphar/candidate-v4"
    policy = CandidatePolicy((registry / _ADMISSION_FILE).read_bytes())
    reviews = owner_reviews(
        (registry / _OWNER_DECISIONS_FILE).read_bytes(), policy, layer=_SILVER
    )
    if not replacements.keys() <= reviews.keys():
        raise ValueError("Replacement outside owner registry")

    options = (root, root / "configs", "4.0.0", pins)
    reviewer = "ai-source-bound-independent"
    with _owner_qualification_context(*options, reviewer_kind=reviewer) as scope:
        if scope is None:
            raise ValueError("Missing owner qualification")
        ids = {
            i for i, a in scope.authorizations.items() if a.formal_verdict == "APPROVED"
        }
        if len(ids) != 552:
            raise ValueError("Expected 552 formally approved targets")
        inputs = _owner_snapshot(root, trace, ids)
        baseline = _run_owner_check(scope, policy, reviews, inputs, {})
    audit = json.loads((root / "owner-admission-audit.json").read_bytes())[
        "dispositions"
    ]
    for target, result in baseline.items():
        for layer in (_SILVER, _GOLD):
            record = audit[layer][target]
            if any(
                result[k] != record[k] for k in ("decision_id", "disposition", "reason")
            ):
                raise ValueError(
                    f"Baseline does not reproduce owner audit for {target}"
                )
    with _owner_qualification_context(*options, reviewer_kind=reviewer) as restored:
        if restored is None:
            raise ValueError("Missing owner qualification")
        actual = _run_owner_check(restored, policy, reviews, inputs, replacements)
    return [
        {
            **row,
            "baseline_disposition": baseline[target]["disposition"],
            "baseline_original_check": baseline[target]["original_check"],
            "baseline_reason": baseline[target]["reason"],
        }
        for target, row in actual.items()
    ]


def _composite_source(root: Path, layer: str, receipt: Row) -> Any:
    from deltalake import DeltaTable

    path = root / "data/output" / layer / "composite/target"
    table = DeltaTable(str(path))
    if table.metadata().id != receipt["uuid"] or table.version() != receipt["version"]:
        raise ValueError(f"Unverified {layer} snapshot")
    hashes = {
        Path(f).relative_to(path).as_posix(): _file_hash(Path(f))
        for f in table.file_uris()
    }
    if not hashes or hashes != receipt["files"]:
        raise ValueError(f"Different {layer} input files")
    return table


def _projection_index(table: Any) -> dict[str, Row]:
    index: dict[str, Row] = {}
    for batch in table.to_pyarrow_dataset().to_batches(
        columns=["target_id", _SUBCLASSES, "effective_class"], use_threads=False
    ):
        for row in batch.to_pylist():
            key = row.pop("target_id")
            if not key or key in index:
                raise ValueError(f"Invalid or duplicate Composite key: {key}")
            index[key] = row
    return index


def _copy_restored_layer(
    source: Any, output: Path, layer: str, replacements: Mapping[str, str]
) -> dict[str, Any]:
    """Re-read the separate Delta copy and compare all columns in key order."""
    import pyarrow as pa
    from deltalake import DeltaTable, write_deltalake

    data = source.to_pyarrow_dataset().to_table(use_threads=False)
    ids = data.column("target_id").to_pylist()
    columns = [_SUBCLASSES, "content_hash"] if layer == "silver" else [_SUBCLASSES]
    updates = {k: data.column(k).to_pylist() for k in columns}
    for j, key in enumerate(ids):
        if key in replacements:
            row = data.slice(j, 1).to_pylist()[0]
            _changed_row(row, replacements, silver=layer == "silver")
            for k in columns:
                updates[k][j] = row[k]
    for k, values in updates.items():
        field = data.schema.field(k)
        data = data.set_column(
            data.schema.get_field_index(k), field, pa.array(values, type=field.type)
        )
    dest = output / layer / "composite/target"
    write_deltalake(
        dest,
        data,
        mode="error",
        description="Qualification-only restoration. No owner admission or production release.",
    )
    copy = DeltaTable(str(dest))
    observed = copy.to_pyarrow_dataset().to_table(use_threads=False)
    sort = [("target_id", "ascending")]
    if copy.metadata().id == source.metadata().id or not data.sort_by(sort).equals(
        observed.sort_by(sort)
    ):
        raise ValueError(f"{layer} readback failed")
    return {
        "rows": len(ids),
        "uuid": copy.metadata().id,
        "version": copy.version(),
        "files": {Path(f).name: _file_hash(Path(f)) for f in copy.file_uris()},
    }


def _restore_inputs(root: Path, measurement: Mapping[str, Any]) -> dict[str, Any]:
    return {
        layer: _composite_source(
            root, layer, measurement["tables"][f"{layer}_composite_target"]
        )
        for layer in ("silver", "gold")
    }


def _parent_review(
    plan: Mapping[str, dict[str, Any]],
    changes: Mapping[str, str],
    history: Path,
    policy: CandidatePolicy,
) -> list[dict[str, Any]]:
    """Prepare parent candidates from the #15350 transitions, without authorizing writes."""
    _check_digest(
        history, "b0dde1cc4163ac76358646e0c96f26a9861c37de06dd913a07beb764e15f633a"
    )
    previous = {x["target_id"]: x for x in _load_jsonl_rows(history)}
    result = []
    for key in sorted(changes):
        row = plan[key]
        if row["parent_review"] == "unchanged":
            continue
        prior = row["prior_class"]
        observed = previous.get(key)
        matched = bool(
            observed
            and observed["prior"]["effective_class"] == prior
            and observed["prior"]["effective_subclasses"] == json.loads(changes[key])
        )
        if row["parent_review"] == "missing" and not matched:
            raise ValueError(f"No matching historical parent for {key}")
        compatible = all(
            (prior, label) in policy.vocabulary for label in json.loads(changes[key])
        )
        result.append(
            {
                **row,
                "history_confirmed": matched,
                "in_owner_vocabulary": compatible,
                "proposed_parent": prior
                if matched and compatible and row["parent_review"] == "missing"
                else None,
                "automatic_write": False,
            }
        )
    return result


def _cmd_restore(args: argparse.Namespace) -> int:
    """Reproduce the P6 correction as a local inspection copy, never a live seal."""
    root = args.attempt_root.resolve(strict=True)
    out = args.output.resolve()
    if out.exists() or out.is_relative_to(root):
        raise ValueError("Use a new output directory outside the attempt")
    raw = args.measurement.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.measurement_sha256:
        raise ValueError("Measurement fingerprint mismatch")
    measurement = json.loads(raw)
    _check_digest(args.trace, measurement["trace"]["sha256"])
    audit_path = root / "owner-admission-audit.json"
    _check_digest(audit_path, measurement["owner_audit"])
    audit = json.loads(audit_path.read_bytes())
    if audit["exit_code"] != 0 or audit["production_cutover"] is not False:
        raise ValueError("Only successful qualification attempts are supported")
    pins = (audit["review_release_sha256"], audit["write_admission_sha256"])
    registry = root / "configs/reference/iuphar/candidate-v4" / _OWNER_DECISIONS_FILE
    _check_digest(registry, OWNER_REVIEW_SHA256)
    requests = [item["request"] for item in _load_jsonl_rows(registry)]
    sources = _restore_inputs(root, measurement)
    silver, gold = (_projection_index(sources[n]) for n in ("silver", "gold"))
    plan = _restoration_plan(silver, gold, requests)
    changes = {k: v["after"] for k, v in plan.items() if v["before"] != v["after"]}
    if (len(silver), len(plan), len(changes)) != (10714, 979, 754):
        raise ValueError("Unexpected P6 restoration cohort")
    decisions = recheck(root, args.trace, pins, changes)
    _check_digest(args.trace, measurement["trace"]["sha256"])
    policy = CandidatePolicy(registry.with_name(_ADMISSION_FILE).read_bytes())
    parents = _parent_review(plan, changes, args.parent_history, policy)
    already = ["CHEMBL2111", "CHEMBL3039"]
    if any(
        i not in plan or i in changes or json.loads(plan[i]["after"]) != ["Translocase"]
        for i in already
    ):
        raise ValueError("Expected both previously restored Translocase controls")
    out.mkdir(parents=True)
    layers = {n: _copy_restored_layer(t, out, n, changes) for n, t in sources.items()}
    _restore_inputs(root, measurement)
    _dump_json(out / "restoration.json", [plan[i] for i in sorted(plan)])
    _dump_json(out / "parent-review.json", parents)
    _dump_json(out / "owner-recheck.json", decisions)
    summary = {
        "source_sha": measurement["head"],
        "measurement_sha256": args.measurement_sha256,
        "qualified": False,
        "production_cutover": False,
        "layers": layers,
        "changed": len(changes),
        "already_restored": already,
        "reviewed": len(changes) + len(already),
        "parent_candidates": sum(x["proposed_parent"] is not None for x in parents),
        "parents": dict(Counter(r["parent_review"] for r in parents)),
        "owner": dict(Counter(str(r["disposition"]) for r in decisions)),
    }
    _dump_json(out / "summary.json", summary)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    restore = sub.add_parser(
        "restore-subclasses",
        help="Build isolated Composite copies and recheck P6 owner decisions",
    )
    restore.add_argument("--attempt-root", type=Path, required=True)
    restore.add_argument("--measurement", type=Path, required=True)
    restore.add_argument("--measurement-sha256", required=True)
    restore.add_argument("--trace", type=Path, required=True)
    restore.add_argument("--parent-history", type=Path, required=True)
    restore.add_argument("--output", type=Path, required=True)
    restore.set_defaults(func=_cmd_restore)

    rebind = sub.add_parser(
        "rebind-d1a",
        help="Re-bind before-state of 848 APPLY rows against a deterministic pre-owner V40 snapshot",
    )
    rebind.add_argument(
        "--owner-decisions",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / _OWNER_DECISIONS_FILE,
    )
    rebind.add_argument(
        "--admission",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / _ADMISSION_FILE,
    )
    rebind.add_argument(
        "--pre-owner-snapshot",
        type=Path,
        required=True,
        help="Pre-owner V40 Delta directory or JSONL/JSON/CSV/Parquet snapshot",
    )
    rebind.add_argument(
        "--output-jsonl",
        type=Path,
        help="Destination path for re-bound owner-decisions JSONL (written only when passed)",
    )
    rebind.add_argument(
        "--report", type=Path, help="Destination JSON audit receipt path"
    )
    rebind.add_argument(
        "--allow-partial-snapshot",
        action="store_true",
        help="Allow missing APPLY IDs during partial/subset dry runs",
    )
    rebind.set_defaults(func=_cmd_rebind_d1a)

    diag = sub.add_parser(
        "export-d2b",
        help="Export step-7 fallback and SUBCLASS_REVIEW_REQUIRED features and summary",
    )
    diag.add_argument(
        "--input-table",
        type=Path,
        required=True,
        help="Candidate Delta directory or JSONL/JSON/CSV/Parquet table",
    )
    diag.add_argument("--label", help="Human-readable label for summary report")
    diag.add_argument("--output-jsonl", type=Path)
    diag.add_argument("--output-csv", type=Path)
    diag.add_argument("--output-summary", type=Path)
    diag.set_defaults(func=_cmd_export_d2b)

    val = sub.add_parser(
        "validate-d3a",
        help="Run D3-A two-class positive-control validation over 193 scenarios (up to 772 readbacks)",
    )
    val.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS_PATH)
    val.add_argument(
        "--readback",
        action="append",
        required=True,
        help="Readback spec NAME=LAYER:PATH[:compact] (repeatable for 4x193=772 readbacks)",
    )
    val.add_argument(
        "--owner-decisions",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / _OWNER_DECISIONS_FILE,
    )
    val.add_argument(
        "--admission",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / _ADMISSION_FILE,
    )
    val.add_argument(
        "--no-live-seal",
        action="store_true",
        help="Evaluate without live write-time owner seal context",
    )
    val.add_argument("--output", type=Path)
    val.set_defaults(func=_cmd_validate_d3a)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
