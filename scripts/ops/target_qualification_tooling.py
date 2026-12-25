"""Local-run qualification tooling for D1-A rebind, D2-B diagnostics, and D3-A readback.

Provides three deterministic, atomic-write subcommands designed to execute
against local Bronze/Delta/JSONL snapshots without modifying production
defaults (3.7.0 / 1.7.0):

- ``rebind-d1a``: Re-bind and re-sign the ``before-state`` of the 848 ``APPLY``
  entries in ``owner-decisions-v1.jsonl`` against a deterministic pre-owner V40
  snapshot while preserving strict ChEMBL identity (``form_sha256``,
  ``target_components``, accessions, taxon), all 131 ``HOLD``/``REJECT`` rows
  (including all 10 RF-112 refusals), and all 113 ``Multifunctional`` rows.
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
from collections.abc import Mapping, Sequence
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

_SCENARIO_GROUPS = frozenset({"LABEL_BYPASS", "RECONSTRUCTED_103"})
_LEGITIMATE_HOLD_STEP8_REASONS = frozenset(
    {
        "OWNER_REVIEW_HOLD",
        "OUT_OF_SCOPE",
        "INCOMPLETE_IDENTITY_KEY",
        "UNKNOWN_PARENT",
        "NO_ADMITTED_SUBCLASS_EVIDENCE",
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
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return None if stripped == "" else value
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
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, tuple):
        return list(raw)
    if isinstance(raw, str):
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
    return [raw]


def _field(row: Row, *candidates: str) -> object:
    for key in candidates:
        if key in row and row[key] is not None:
            val = _normalize_scalar(row[key])
            if val is not None:
                return val
    return None


def _load_delta_rows(path: Path) -> list[dict[str, object]]:
    from deltalake import DeltaTable

    table = DeltaTable(str(path))
    arrow_table = table.to_pyarrow_table(engine="datafusion")
    rows = [dict(row) for row in arrow_table.to_pylist()]
    if rows and "_is_current" in rows[0]:
        rows = [row for row in rows if bool(row.get("_is_current"))]
    return rows


def load_table_rows(path: Path) -> list[dict[str, object]]:
    """Read current target rows deterministically from Delta, JSONL, JSON, CSV, or Parquet."""
    if path.is_dir():
        rows = _load_delta_rows(path)
    elif path.suffix.lower() == ".jsonl":
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    elif path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            rows = [dict(item) for item in payload]
        elif isinstance(payload, dict) and isinstance(payload.get("rows"), list):
            rows = [dict(item) for item in payload["rows"]]
        else:
            raise ValueError(f"Unsupported JSON table payload in {path}")
    elif path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            raw_rows = list(csv.DictReader(handle))
        rows = [{k: _normalize_scalar(v) for k, v in row.items()} for row in raw_rows]
        if rows and "_is_current" in rows[0]:
            rows = [
                row
                for row in rows
                if str(row.get("_is_current")).strip().lower()
                in {"1", "t", "true", "yes"}
            ]
    elif path.suffix.lower() == ".parquet":
        import pyarrow.parquet as pq

        rows = [dict(row) for row in pq.read_table(path).to_pylist()]
        if rows and "_is_current" in rows[0]:
            rows = [row for row in rows if bool(row.get("_is_current"))]
    else:
        raise ValueError(f"Unsupported table format: {path}")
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
            if short not in merged or merged[short] is None:
                merged[short] = value
    return merged


def _verify_identity_binding(
    review: OwnerReview, row: Row, raw_row: Row | None = None
) -> list[str]:
    """Verify strict ChEMBL identity, form_sha256, component_id, taxon, and accession."""
    req = review.request
    errors: list[str] = []
    source_for_aliases = raw_row if raw_row is not None else row
    for field_name in (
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
    ):
        prefixed = f"chembl.target.{field_name}"
        if (
            prefixed in source_for_aliases
            and field_name in source_for_aliases
            and source_for_aliases[prefixed] != source_for_aliases[field_name]
        ):
            errors.append(f"alias_mismatch:{field_name}")
    if row.get("target_id") != req.target_id:
        errors.append("target_id_mismatch")
    entity_id = row.get("entity_id")
    if entity_id is not None and entity_id != req.entity_id:
        errors.append("entity_id_mismatch")
    target_type = row.get("target_type")
    if target_type != req.entity:
        errors.append("target_type_mismatch")
    try:
        if (
            candidate_numeric_identity(row.get("primary_component_id"))
            != req.component_id
        ):
            errors.append("primary_component_id_mismatch")
    except ValueError:
        errors.append("primary_component_id_invalid")
    try:
        if candidate_numeric_identity(row.get("taxonomy_id")) != req.taxon:
            errors.append("taxonomy_id_mismatch")
    except ValueError:
        errors.append("taxonomy_id_invalid")
    if not consistent_accessions(row, req.accession):
        errors.append("accession_mismatch")
    if "target_components" in row and row["target_components"] is not None:
        comp = _parse_json_object(row["target_components"])
        if comp is None:
            errors.append("target_components_invalid")
        else:
            try:
                if (
                    candidate_numeric_identity(comp.get("component_id"))
                    != req.component_id
                ):
                    errors.append("target_components_component_id_mismatch")
            except ValueError:
                errors.append("target_components_component_id_invalid")
            if comp.get("accession") != req.accession:
                errors.append("target_components_accession_mismatch")
    descriptions = row.get("component_descriptions")
    if not isinstance(descriptions, str) or not descriptions.strip():
        errors.append("component_descriptions_missing")
    elif hashlib.sha256(descriptions.encode("utf-8")).hexdigest() != req.form_sha256:
        errors.append("form_sha256_mismatch")
    return errors


def _extract_subclasses(row: Row) -> list[str]:
    raw = row.get("effective_subclasses")
    items = _parse_json_list(raw)
    if not all(isinstance(item, str) for item in items):
        raise ValueError("effective_subclasses must contain only strings")
    return sorted({str(item) for item in items if str(item).strip()})


@dataclass(frozen=True, slots=True)
class RebindResult:
    """Output of deterministic D1-A before-state rebinding."""

    rebound_jsonl: bytes
    report: dict[str, object]


def rebind_d1a_owner_decisions(
    *,
    owner_decisions_path: Path,
    admission_path: Path,
    pre_owner_rows: Sequence[Row],
    allow_partial_snapshot: bool = False,
) -> RebindResult:
    """Re-bind the 848 APPLY before-states against a deterministic pre-owner V40 snapshot."""
    policy = CandidatePolicy(admission_path.read_bytes())
    raw_owner = owner_decisions_path.read_bytes().replace(b"\r\n", b"\n")
    source_sha = hashlib.sha256(raw_owner).hexdigest()
    if source_sha != OWNER_REVIEW_SHA256:
        raise ValueError(
            f"Unexpected owner-decisions SHA-256: {source_sha} != {OWNER_REVIEW_SHA256}"
        )
    reviews = owner_reviews(raw_owner, policy, layer="target_gold")
    if len(reviews) != _EXPECTED_TOTAL_REVIEWS:
        raise ValueError(
            f"Expected {_EXPECTED_TOTAL_REVIEWS} reviews, got {len(reviews)}"
        )
    ledger_sha = qualification_sha256(reviews)
    if ledger_sha != OWNER_QUALIFICATION_SHA256:
        raise ValueError(
            f"Unexpected qualification ledger SHA-256: {ledger_sha} != {OWNER_QUALIFICATION_SHA256}"
        )

    by_id: dict[str, tuple[dict[str, object], Row]] = {}
    for raw_row in pre_owner_rows:
        canonical = _canonical_row(raw_row)
        tid = str(canonical.get("target_id") or "")
        if not tid:
            continue
        if tid in by_id:
            raise ValueError(f"Duplicate target_id in pre-owner snapshot: {tid}")
        by_id[tid] = (canonical, raw_row)

    raw_by_id: dict[str, bytes] = {}
    for line in raw_owner.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        tid = str(parsed["request"]["target_id"])
        raw_by_id[tid] = line

    verdicts = {tid: qualify_owner_review(review) for tid, review in reviews.items()}
    apply_ids = sorted(tid for tid, (v, _) in verdicts.items() if v == "APPLY")
    hold_reject_ids = sorted(tid for tid, (v, _) in verdicts.items() if v != "APPLY")
    rf112_ids = sorted(
        tid
        for tid, review in reviews.items()
        if review.identity_status != "MATCHED_RF112"
    )
    multifunctional_ids = sorted(
        tid
        for tid, review in reviews.items()
        if review.request.previous_working_subclass == "Multifunctional"
    )
    if len(apply_ids) != _EXPECTED_APPLY_COUNT:
        raise ValueError(
            f"Expected {_EXPECTED_APPLY_COUNT} APPLY rows, got {len(apply_ids)}"
        )
    if len(hold_reject_ids) != _EXPECTED_HOLD_REJECT_COUNT:
        raise ValueError(
            f"Expected {_EXPECTED_HOLD_REJECT_COUNT} HOLD/REJECT rows, got {len(hold_reject_ids)}"
        )
    if len(rf112_ids) != _EXPECTED_RF112_COUNT:
        raise ValueError(
            f"Expected {_EXPECTED_RF112_COUNT} RF-112 rows, got {len(rf112_ids)}"
        )
    multifunctional_apply_ids = sorted(
        tid for tid in multifunctional_ids if verdicts[tid][0] == "APPLY"
    )
    if len(multifunctional_ids) != _EXPECTED_MULTIFUNCTIONAL_TOTAL:
        raise ValueError(
            f"Expected {_EXPECTED_MULTIFUNCTIONAL_TOTAL} Multifunctional rows, got {len(multifunctional_ids)}"
        )

    violations: list[dict[str, object]] = []
    output_lines: list[bytes] = []
    changed_ids: list[str] = []
    per_operation_changed: Counter[str] = Counter()
    per_field_changed: Counter[str] = Counter()
    rebound_unchanged = 0
    missing_apply_ids: list[str] = []
    multifunctional_verified = 0

    for tid in sorted(raw_by_id):
        original_line = raw_by_id[tid]
        review = reviews[tid]
        verdict, _reason = verdicts[tid]

        if verdict != "APPLY":
            # HOLD / REJECT rows (including all 10 RF-112 and 55 NO_OP Multifunctional)
            # are preserved byte-for-byte without modification.
            if review.request.previous_working_subclass == "Multifunctional":
                multifunctional_verified += 1
            output_lines.append(original_line)
            continue

        snap_pair = by_id.get(tid)
        if snap_pair is None:
            missing_apply_ids.append(tid)
            if not allow_partial_snapshot:
                violations.append(
                    {"target_id": tid, "errors": ["missing_in_pre_owner_snapshot"]}
                )
            output_lines.append(original_line)
            continue

        snap, raw_snap = snap_pair
        id_errors = _verify_identity_binding(review, snap, raw_snap)
        req = review.request
        observed_class = snap.get("effective_class")
        if observed_class != req.previous_class or observed_class != req.proposed_class:
            id_errors.append(
                f"parent_class_drift:{req.previous_class}->{observed_class}"
            )
        if (req.proposed_class, review.approved_label) not in policy.vocabulary:
            id_errors.append("approved_label_outside_vocabulary")

        observed_working = _normalize_scalar(snap.get("target_working_subclass"))
        observed_status = _normalize_scalar(snap.get("target_subclass_status"))
        observed_decision_status = _normalize_scalar(snap.get("decision_status"))
        observed_iuphar_class = _normalize_scalar(snap.get("iuphar_class"))
        try:
            observed_subclasses = _extract_subclasses(snap)
        except ValueError:
            id_errors.append("invalid_effective_subclasses")
            observed_subclasses = []

        if req.operation == "ANNOTATE_ACTIVITY":
            if observed_working != "Multifunctional":
                id_errors.append(f"multifunctional_scalar_drift:{observed_working}")
            else:
                multifunctional_verified += 1
        elif req.operation == "REFINE_FAMILY":
            if observed_status != "official" or observed_working in (
                None,
                review.approved_label,
            ):
                id_errors.append("refine_family_before_state_incompatible")

        if id_errors:
            violations.append({"target_id": tid, "errors": sorted(id_errors)})
            output_lines.append(original_line)
            continue

        updated = json.loads(original_line)
        req_dict = updated["request"]
        field_updates = {
            "previous_working_subclass": observed_working,
            "previous_status": observed_status,
            "previous_decision_status": observed_decision_status,
            "previous_subclasses": observed_subclasses,
            "iuphar_class": observed_iuphar_class,
        }
        row_changed_fields: list[str] = []
        for key, new_val in field_updates.items():
            old_val = req_dict.get(key)
            if key == "previous_subclasses":
                old_norm = sorted(old_val) if isinstance(old_val, list) else old_val
                if old_norm != new_val:
                    req_dict[key] = new_val
                    row_changed_fields.append(key)
            elif old_val != new_val:
                req_dict[key] = new_val
                row_changed_fields.append(key)

        if row_changed_fields:
            changed_ids.append(tid)
            per_operation_changed[req.operation] += 1
            for field_name in row_changed_fields:
                per_field_changed[field_name] += 1
            output_lines.append(
                json.dumps(
                    updated,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            )
        else:
            rebound_unchanged += 1
            output_lines.append(original_line)

    rebound_bytes = b"\n".join(output_lines) + b"\n"
    rebound_sha = hashlib.sha256(rebound_bytes).hexdigest()

    report: dict[str, object] = {
        "schema_version": D1A_REPORT_SCHEMA,
        "source_registry_sha256": source_sha,
        "source_qualification_ledger_sha256": ledger_sha,
        "rebound_registry_sha256": rebound_sha,
        "snapshot_row_count": len(by_id),
        "allow_partial_snapshot": allow_partial_snapshot,
        "counts": {
            "total_reviews": len(reviews),
            "apply_total": len(apply_ids),
            "rebound_changed": len(changed_ids),
            "rebound_unchanged": rebound_unchanged,
            "missing_apply_in_snapshot": len(missing_apply_ids),
            "preserved_hold_reject": len(hold_reject_ids),
            "rf112_preserved": len(rf112_ids),
            "multifunctional_total": len(multifunctional_ids),
            "multifunctional_apply": len(multifunctional_apply_ids),
            "multifunctional_hold": len(multifunctional_ids)
            - len(multifunctional_apply_ids),
            "multifunctional_verified": multifunctional_verified,
            "violations": len(violations),
        },
        "per_operation_changed": dict(sorted(per_operation_changed.items())),
        "per_field_changed": dict(sorted(per_field_changed.items())),
        "changed_target_ids": changed_ids,
        "missing_apply_target_ids": missing_apply_ids,
        "violations": violations,
        "passed": len(violations) == 0,
    }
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
    parts = [
        str(
            _field(
                row,
                f"protein_class_l{lvl}",
                f"chembl.target_protein_classification.l{lvl}",
            )
            or ""
        )
        for lvl in range(1, 6)
    ]
    non_empty = [p for p in parts if p]
    return " > ".join(non_empty)


@dataclass(frozen=True, slots=True)
class DiagnosticExportResult:
    """Outputs of the D2-B diagnostic feature exporter."""

    rows: list[dict[str, object]]
    summary: dict[str, object]


def export_d2b_diagnostics(
    table_rows: Sequence[Row],
    *,
    table_label: str = "candidate_table",
) -> DiagnosticExportResult:
    """Extract step-7 fallback and SUBCLASS_REVIEW_REQUIRED feature rows and summary."""
    exported: list[dict[str, object]] = []
    step_counts: Counter[str] = Counter()
    step8_reason_counts: Counter[str] = Counter()
    step7_by_class: Counter[str] = Counter()
    review_by_class: Counter[str] = Counter()
    review_by_status: Counter[str] = Counter()
    review_by_decision: Counter[str] = Counter()
    step7_pfam: Counter[str] = Counter()
    step7_interpro: Counter[str] = Counter()
    step7_go: Counter[str] = Counter()
    step7_keywords: Counter[str] = Counter()
    step7_protein_class: Counter[str] = Counter()
    pre_step8_assigned = 0
    step7_count = 0
    review_required_count = 0

    for raw_row in table_rows:
        row = _canonical_row(raw_row)
        tid = str(row.get("target_id") or "")
        if not tid:
            continue
        evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
        cascade_info = evidence.get("candidate_cascade")
        cascade_dict = cascade_info if isinstance(cascade_info, dict) else {}
        step8_info = evidence.get("candidate_step8")
        step8_dict = step8_info if isinstance(step8_info, dict) else {}
        prior_info = evidence.get("prior_subclass_evidence")
        prior_dict = prior_info if isinstance(prior_info, dict) else {}

        cascade_step = cascade_dict.get("step")
        cascade_basis = cascade_dict.get("basis")
        step8_reason = step8_dict.get("reason")
        status = str(_normalize_scalar(row.get("target_subclass_status")) or "")
        working = _normalize_scalar(row.get("target_working_subclass"))
        eff_class = str(_normalize_scalar(row.get("effective_class")) or "")

        is_step7 = cascade_step == 7 or (
            status == "fallback" and evidence.get("reason") == "candidate_step_7"
        )
        is_review_required = step8_reason == "SUBCLASS_REVIEW_REQUIRED"

        if working is not None and not is_step7 and step8_dict.get("step") != 8:
            pre_step8_assigned += 1
        if cascade_step is not None:
            step_counts[f"step_{cascade_step}"] += 1
        elif step8_reason:
            step8_reason_counts[str(step8_reason)] += 1
        elif working is not None:
            step_counts[f"non_cascade:{status or 'unknown'}"] += 1
        else:
            step_counts["unassigned_no_step8"] += 1

        if not is_step7 and not is_review_required:
            continue

        bucket = "step_7_fallback" if is_step7 else "subclass_review_required"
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
        pclass_path = _protein_class_path(row)

        if is_step7:
            step7_count += 1
            step7_by_class[eff_class or "<null>"] += 1
            step7_pfam.update(pfam)
            step7_interpro.update(interpro)
            step7_go.update(go_terms)
            step7_keywords.update(keywords)
            if pclass_path:
                step7_protein_class[pclass_path] += 1
        else:
            review_required_count += 1
            review_by_class[eff_class or "<null>"] += 1
            review_by_status[status or "<null>"] += 1
            review_by_decision[
                str(_normalize_scalar(row.get("decision_status")) or "<null>")
            ] += 1

        exported.append(
            {
                "target_id": tid,
                "bucket": bucket,
                "effective_class": eff_class or None,
                "target_working_subclass": working,
                "effective_subclasses": row.get("effective_subclasses"),
                "target_subclass_status": status or None,
                "decision_status": _normalize_scalar(row.get("decision_status")),
                "iuphar_class": _normalize_scalar(row.get("iuphar_class")),
                "iuphar_match_status": _normalize_scalar(
                    row.get("iuphar_match_status")
                ),
                "pref_name": _normalize_scalar(row.get("pref_name")),
                "taxonomy_id": _normalize_scalar(row.get("taxonomy_id")),
                "primary_component_id": _normalize_scalar(
                    row.get("primary_component_id")
                ),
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
                "cascade_step": cascade_step,
                "cascade_basis": cascade_basis,
                "step8_reason": step8_reason,
                "prior_status": prior_dict.get("status") or evidence.get("status"),
                "prior_reason": prior_dict.get("reason") or evidence.get("reason"),
            }
        )

    exported.sort(key=lambda item: (str(item["bucket"]), str(item["target_id"])))
    summary: dict[str, object] = {
        "schema_version": D2B_SUMMARY_SCHEMA,
        "table_label": table_label,
        "total_rows": len(table_rows),
        "pre_step8_assigned_count": pre_step8_assigned,
        "step_7_fallback_count": step7_count,
        "subclass_review_required_count": review_required_count,
        "step_distribution": dict(sorted(step_counts.items())),
        "step8_reason_distribution": dict(sorted(step8_reason_counts.items())),
        "step_7_by_effective_class": dict(sorted(step7_by_class.items())),
        "subclass_review_required_by_class": dict(sorted(review_by_class.items())),
        "subclass_review_required_by_status": dict(sorted(review_by_status.items())),
        "subclass_review_required_by_decision_status": dict(
            sorted(review_by_decision.items())
        ),
        "top_step_7_pfam": dict(step7_pfam.most_common(30)),
        "top_step_7_interpro": dict(step7_interpro.most_common(30)),
        "top_step_7_go_function": dict(step7_go.most_common(30)),
        "top_step_7_keywords": dict(step7_keywords.most_common(30)),
        "top_step_7_protein_class_paths": dict(step7_protein_class.most_common(30)),
    }
    return DiagnosticExportResult(rows=exported, summary=summary)


def write_d2b_outputs(
    result: DiagnosticExportResult,
    *,
    output_jsonl: Path | None,
    output_csv: Path | None,
    output_summary: Path | None,
) -> None:
    """Atomically write D2-B JSONL, CSV, and summary artifacts."""
    if output_jsonl is not None:
        lines = [
            json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            for row in result.rows
        ]
        atomic_write_text(output_jsonl, ("\n".join(lines) + ("\n" if lines else "")))
    if output_csv is not None:
        buf = io.StringIO(newline="")
        writer = csv.DictWriter(
            buf, fieldnames=list(_D2B_CSV_COLUMNS), lineterminator="\n"
        )
        writer.writeheader()
        for row in result.rows:
            writer.writerow(
                {
                    col: "" if row.get(col) is None else row.get(col)
                    for col in _D2B_CSV_COLUMNS
                }
            )
        atomic_write_text(output_csv, buf.getvalue())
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
        projected = {
            "target_id": row["target_id"],
            **{key: row[key] for key in fields if key in row},
        }
        return valid_projected_effective_subclasses(
            projected,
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

    def _evaluate_one(spec: ReadbackSpec, seal_scope: Any | None) -> dict[str, object]:
        by_id = {
            str(_canonical_row(row).get("target_id") or ""): _canonical_row(row)
            for row in spec.rows
            if _canonical_row(row).get("target_id")
        }
        counts: Counter[str] = Counter()
        for case in cases:
            tid = case["target_id"]
            row = by_id.get(tid)
            if row is None:
                counts["missing_target"] += 1
                failures.append(
                    {
                        "readback": spec.name,
                        "target_id": tid,
                        "case_id": case["case_id"],
                        "status": "MISSING_TARGET",
                    }
                )
                continue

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
                counts["false_admits"] += 1
                failures.append(
                    {
                        "readback": spec.name,
                        "target_id": tid,
                        "case_id": case["case_id"],
                        "status": "FALSE_ADMIT",
                        "mutation": applied_mutation,
                    }
                )
                continue

            if is_noop:
                counts["mutation_noop"] += 1
                failures.append(
                    {
                        "readback": spec.name,
                        "target_id": tid,
                        "case_id": case["case_id"],
                        "status": "MUTATION_NOOP",
                    }
                )
                continue

            assigned = _normalize_scalar(
                row.get("target_working_subclass")
            ) is not None and bool(_parse_json_list(row.get("effective_subclasses")))
            if orig_valid and assigned:
                counts["admitted"] += 1
            elif orig_valid and not assigned:
                legitimate, hold_basis = _is_legitimate_hold_or_unassigned(row, reviews)
                if legitimate:
                    counts["valid_sealed_hold_or_unassigned"] += 1
                else:
                    counts["original_invalid"] += 1
                    failures.append(
                        {
                            "readback": spec.name,
                            "target_id": tid,
                            "case_id": case["case_id"],
                            "status": "ORIGINAL_INVALID",
                            "reason": hold_basis,
                        }
                    )
            else:
                counts["original_invalid"] += 1
                failures.append(
                    {
                        "readback": spec.name,
                        "target_id": tid,
                        "case_id": case["case_id"],
                        "status": "ORIGINAL_INVALID",
                        "reason": "validator_rejected_original",
                    }
                )

        for key, value in counts.items():
            totals[key] += value
        return {
            "owner_layer": spec.owner_layer,
            "compact_composite_gold": spec.compact_composite_gold,
            "scenarios_evaluated": len(cases),
            "admitted": counts["admitted"],
            "valid_sealed_hold_or_unassigned": counts[
                "valid_sealed_hold_or_unassigned"
            ],
            "original_invalid": counts["original_invalid"],
            "mutation_noop": counts["mutation_noop"],
            "missing_target": counts["missing_target"],
            "false_admits": counts["false_admits"],
        }

    if seal_live_owner_rows and owner_raw is not None and policy is not None:
        with human_owner_qualification(owner_raw, policy) as scope:
            for spec in readbacks:
                per_readback[spec.name] = _evaluate_one(spec, scope)
    else:
        for spec in readbacks:
            per_readback[spec.name] = _evaluate_one(spec, None)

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
    compact = False
    if path_part.endswith(":compact"):
        compact = True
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    rebind = sub.add_parser(
        "rebind-d1a",
        help="Re-bind before-state of 848 APPLY rows against a deterministic pre-owner V40 snapshot",
    )
    rebind.add_argument(
        "--owner-decisions",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / "owner-decisions-v1.jsonl",
    )
    rebind.add_argument(
        "--admission",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / "admission-v1.json",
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
        default=DEFAULT_CANDIDATE_ROOT / "owner-decisions-v1.jsonl",
    )
    val.add_argument(
        "--admission",
        type=Path,
        default=DEFAULT_CANDIDATE_ROOT / "admission-v1.json",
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
