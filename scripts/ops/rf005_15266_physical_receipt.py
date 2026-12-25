"""Physical per-ID receipt for RF-005 remainder #15266 (43 Gold, 1572 Silver-only).

Reads the pinned candidate Delta tables and writes deterministic CSV/JSON
receipts. Does not rewrite historical #15101/#15156 registers and does not
switch production defaults.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.infrastructure.audit.gold_v13_audit import tier
from bioetl.infrastructure.storage.atomic import atomic_write_text

REPO_ROOT = Path(__file__).resolve().parents[2]
CAMPAIGN_ROOT = REPO_ROOT / "data/campaigns/target-classification-15101/output"
EVIDENCE_DIR = REPO_ROOT / "reports/evidence/15266"
MANIFEST_PATH = (
    REPO_ROOT / "reports/evidence/15156/replacement-criterion-v1/proposal-manifest.json"
)
EXPECTED_MANIFEST_SHA256 = (
    "c657d5d3878d4496236aa57cee28058c17e86add906a506ecdd83ce189b2eac7"
)
PINNED_CANDIDATE_COMMIT = "a4a6acb6391accdc3b8b0a8d5e7e6bd4ad3b0d1d"
PINNED_MAIN = "610bd38fdbdfaad26616c744f0400fd925e35b8e"

GOLD43_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/gold-missing-parent-before-43.csv"
)
GOLD22_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/gold-parent-and-array-added-22.csv"
)
GOLD21_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/gold-remaining-21-from-regression.csv"
)
SILVER1572_PATH = REPO_ROOT / "reports/evidence/15156/silver-only-1572.csv"
SCALAR431_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/silver-only-scalar-missing-431.csv"
)
BOTH401_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/silver-only-missing-both-401.csv"
)
NOCOMP2_PATH = (
    REPO_ROOT
    / "reports/evidence/15156/replacement-criterion-v1/silver-only-no-component-2.csv"
)
GOLD_DISP_PATH = REPO_ROOT / "reports/evidence/15156/rf005-gold-43-disposition.csv"
SILVER_DISP_PATH = (
    REPO_ROOT / "reports/evidence/15156/rf005-silver-1572-disposition.csv"
)

UNCHARACTERIZED = "Uncharacterized proteins"
INCOMPLETE_IDS = ("CHEMBL3390824", "CHEMBL5500294", "CHEMBL5500295")
BOUNDARY_IDS = (
    "CHEMBL5500294",
    "CHEMBL5500295",
    "CHEMBL3390824",
    "CHEMBL2065",
    "CHEMBL6067278",
    "CHEMBL2669",
)

TABLES = {
    "target_silver": CAMPAIGN_ROOT / "silver/chembl/target",
    "target_gold": CAMPAIGN_ROOT / "gold/chembl/target",
    "composite_silver": CAMPAIGN_ROOT / "silver/composite/target",
    "composite_gold": CAMPAIGN_ROOT / "gold/composite/target",
}


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _ids_digest(ids: Sequence[str]) -> str:
    return _sha256_bytes("".join(f"{key}\n" for key in sorted(ids)).encode())


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def _csv_ids(path: Path) -> list[str]:
    return [row["target_id"] for row in _csv_rows(path)]


def _is_null(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and value.strip() == ""


def _text(value: object) -> str:
    if _is_null(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_json(raw: object) -> object:
    if _is_null(raw):
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _accessions(raw: object) -> list[str]:
    parsed = _parse_json(raw)
    if isinstance(parsed, list):
        return [str(item) for item in parsed if not _is_null(item)]
    if _is_null(raw):
        return []
    return [_text(raw)]


def _evidence(raw: object) -> dict[str, object]:
    parsed = _parse_json(raw)
    return parsed if isinstance(parsed, dict) else {}


def _row_id(row: Mapping[str, object]) -> str:
    for key in ("target_id", "chembl.target.target_id"):
        value = row.get(key)
        if not _is_null(value):
            return str(value)
    raise ValueError("row is missing target_id")


def _component_id(row: Mapping[str, object]) -> object:
    for key in ("primary_component_id", "chembl.target.primary_component_id"):
        if key in row and not _is_null(row.get(key)):
            return row.get(key)
    return None


def _component_accessions(row: Mapping[str, object]) -> object:
    for key in ("component_accessions", "chembl.target.component_accessions"):
        if key in row and not _is_null(row.get(key)):
            return row.get(key)
    return None


def complete_identity(row: Mapping[str, object]) -> bool:
    """Return True when the row has one component id and one accession."""
    return (not _is_null(_component_id(row))) and len(
        _accessions(_component_accessions(row))
    ) == 1


def _delta_arrow_table(table: Any) -> Any:
    try:
        return table.to_pyarrow_table(engine="datafusion")
    except TypeError as exc:
        if "engine" not in str(exc):
            raise
        return table.to_pyarrow_table()


def load_delta_table(path: Path) -> tuple[Any, list[dict[str, object]]]:
    from deltalake import DeltaTable

    table = DeltaTable(str(path))
    rows = [dict(row) for row in _delta_arrow_table(table).to_pylist()]
    if rows and "_is_current" in rows[0]:
        rows = [row for row in rows if bool(row.get("_is_current"))]
    return table, rows


def _index(rows: Sequence[Mapping[str, object]]) -> dict[str, dict[str, object]]:
    indexed: dict[str, dict[str, object]] = {}
    for row in rows:
        key = _row_id(row)
        if key in indexed:
            raise ValueError(f"duplicate target_id {key}")
        indexed[key] = dict(row)
    return indexed


def _active_parquet_hashes(path: Path, table: Any) -> list[dict[str, str]]:
    files: list[dict[str, str]] = []
    for uri in sorted(table.file_uris()):
        file_path = Path(uri)
        relative = str(file_path.relative_to(path))
        files.append(
            {
                "path": relative.replace("\\", "/"),
                "sha256": _sha256_file(file_path),
            }
        )
    return files


def table_identity(name: str, path: Path) -> dict[str, object]:
    table, rows = load_delta_table(path)
    ids = [_row_id(row) for row in rows]
    return {
        "name": name,
        "path": str(path.relative_to(REPO_ROOT)).replace("\\", "/"),
        "delta_id": table.metadata().id,
        "version": int(table.version()),
        "rows": len(rows),
        "keys_sha256_lf": _ids_digest(ids),
        "active_parquet": _active_parquet_hashes(path, table),
        "profile_sha256": sorted(
            {
                _text(row.get("target_class_profile_sha256"))
                for row in rows
                if not _is_null(row.get("target_class_profile_sha256"))
            }
        ),
    }


def _surface_fields(row: Mapping[str, object] | None) -> dict[str, str]:
    if row is None:
        return {
            "present": "false",
            "effective_class": "",
            "effective_subclasses": "",
            "target_working_subclass": "",
            "target_subclass_status": "",
            "decision_status": "",
            "tier": "",
            "evidence_source": "",
            "evidence_reason": "",
            "step8_decision": "",
            "step8_reason": "",
            "hold": "",
            "component_id": "",
            "component_accessions": "",
            "complete_identity": "",
        }
    evidence = _evidence(row.get("target_subclass_evidence"))
    step8 = evidence.get("candidate_step8")
    step8_map = step8 if isinstance(step8, dict) else {}
    hold = evidence.get("owner_review_hold") or evidence.get("owner_review_disposition")
    labels = row.get("effective_subclasses")
    tier_value = ""
    if labels is None or isinstance(labels, str):
        try:
            tier_value = tier({"effective_subclasses": labels})
        except (TypeError, ValueError, json.JSONDecodeError):
            tier_value = "invalid_array"
    return {
        "present": "true",
        "effective_class": _text(row.get("effective_class")),
        "effective_subclasses": _text(row.get("effective_subclasses")),
        "target_working_subclass": _text(row.get("target_working_subclass")),
        "target_subclass_status": _text(row.get("target_subclass_status")),
        "decision_status": _text(row.get("decision_status")),
        "tier": tier_value,
        "evidence_source": _text(evidence.get("source")),
        "evidence_reason": _text(evidence.get("reason")),
        "step8_decision": _text(step8_map.get("decision")),
        "step8_reason": _text(step8_map.get("reason")),
        "hold": "true" if hold else "false",
        "component_id": _text(_component_id(row)),
        "component_accessions": _text(_component_accessions(row)),
        "complete_identity": "true" if complete_identity(row) else "false",
    }


def _fallback_legal(
    row: Mapping[str, object] | None, identity_row: Mapping[str, object] | None
) -> str:
    if row is None:
        return "absent"
    working = _text(row.get("target_working_subclass"))
    if working != UNCHARACTERIZED:
        return "not_variant_b"
    probe = identity_row if identity_row is not None else row
    if not complete_identity(probe):
        return "illegal_incomplete_identity"
    evidence = _evidence(row.get("target_subclass_evidence"))
    step8 = evidence.get("candidate_step8")
    reason = step8.get("reason") if isinstance(step8, dict) else None
    if reason != "UNKNOWN_PARENT":
        return "illegal_parent_not_unknown"
    hold = evidence.get("owner_review_hold") or evidence.get("owner_review_disposition")
    if hold:
        return "illegal_hold_bypassed"
    labels = row.get("effective_subclasses")
    try:
        if labels is not None and tier({"effective_subclasses": labels}) == "specific":
            return "illegal_uncharacterized_specific"
    except (TypeError, ValueError, json.JSONDecodeError):
        return "illegal_uncharacterized_specific"
    return "legal_variant_b"


def _write_csv(
    path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, str]]
) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer, fieldnames=list(fieldnames), lineterminator="\n", extrasaction="raise"
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in fieldnames})
    atomic_write_text(path, buffer.getvalue())


def _prefixed(prefix: str, fields: Mapping[str, str]) -> dict[str, str]:
    return {f"{prefix}_{key}": value for key, value in fields.items()}


def build_receipts() -> dict[str, object]:
    if _sha256_file(MANIFEST_PATH) != EXPECTED_MANIFEST_SHA256:
        raise ValueError("RF-005 proposal manifest SHA-256 mismatch")

    gold43 = _csv_ids(GOLD43_PATH)
    gold22 = set(_csv_ids(GOLD22_PATH))
    gold21 = set(_csv_ids(GOLD21_PATH))
    silver1572 = _csv_ids(SILVER1572_PATH)
    scalar431 = set(_csv_ids(SCALAR431_PATH))
    both401 = set(_csv_ids(BOTH401_PATH))
    nocomp2 = set(_csv_ids(NOCOMP2_PATH))
    gold_disp = {row["target_id"]: row for row in _csv_rows(GOLD_DISP_PATH)}
    silver_disp = {row["target_id"]: row for row in _csv_rows(SILVER_DISP_PATH)}

    identities = {name: table_identity(name, path) for name, path in TABLES.items()}
    loaded = {name: _index(load_delta_table(path)[1]) for name, path in TABLES.items()}
    target_silver = loaded["target_silver"]
    target_gold = loaded["target_gold"]
    composite_silver = loaded["composite_silver"]
    composite_gold = loaded["composite_gold"]

    physical_silver_only = sorted(set(target_silver) - set(target_gold))
    if physical_silver_only != sorted(silver1572):
        raise ValueError("physical Silver-only set does not match the 1572 register")
    if set(gold43) - set(target_gold):
        raise ValueError("one or more of the 43 Gold IDs is absent from Target Gold")

    gold_fields = [
        "target_id",
        "cohort",
        "register_disposition",
        "historical_class",
        "historical_subclass",
        "target_gold_matches_historical",
        "composite_gold_matches_historical",
        "target_gold_fallback_legality",
        "composite_gold_fallback_legality",
        *[
            f"{surface}_{field}"
            for surface in (
                "target_silver",
                "target_gold",
                "composite_silver",
                "composite_gold",
            )
            for field in (
                "present",
                "effective_class",
                "effective_subclasses",
                "target_working_subclass",
                "target_subclass_status",
                "decision_status",
                "tier",
                "evidence_source",
                "evidence_reason",
                "step8_decision",
                "step8_reason",
                "hold",
                "component_id",
                "component_accessions",
                "complete_identity",
            )
        ],
        "physical_reason",
    ]
    gold_rows: list[dict[str, str]] = []
    gold_retain_lost: list[str] = []
    for target_id in sorted(gold43):
        disp = gold_disp[target_id]
        ts = target_silver.get(target_id)
        tg = target_gold.get(target_id)
        cs = composite_silver.get(target_id)
        cg = composite_gold.get(target_id)
        hist_class = disp["historical_class"]
        hist_sub = disp["historical_subclass"]
        tg_match = (
            tg is not None
            and _text(tg.get("effective_class")) == hist_class
            and _text(tg.get("target_working_subclass")) == hist_sub
        )
        cg_match = (
            cg is not None
            and _text(cg.get("effective_class")) == hist_class
            and _text(cg.get("target_working_subclass")) == hist_sub
        )
        if disp["disposition"] == "RETAIN_15101_ASSIGNMENT" and not tg_match:
            gold_retain_lost.append(target_id)
        reason_parts = [
            f"register={disp['disposition']}",
            f"target_gold={_text(None if tg is None else tg.get('effective_class'))}/"
            f"{_text(None if tg is None else tg.get('target_working_subclass'))}/"
            f"{_text(None if tg is None else tg.get('target_subclass_status'))}",
            f"composite_gold={_text(None if cg is None else cg.get('effective_class'))}/"
            f"{_text(None if cg is None else cg.get('target_working_subclass'))}/"
            f"{_text(None if cg is None else cg.get('target_subclass_status'))}",
        ]
        row = {
            "target_id": target_id,
            "cohort": disp["cohort"],
            "register_disposition": disp["disposition"],
            "historical_class": hist_class,
            "historical_subclass": hist_sub,
            "target_gold_matches_historical": "true" if tg_match else "false",
            "composite_gold_matches_historical": "true" if cg_match else "false",
            "target_gold_fallback_legality": _fallback_legal(tg, tg),
            "composite_gold_fallback_legality": _fallback_legal(cg, ts),
            "physical_reason": "; ".join(reason_parts),
        }
        row.update(_prefixed("target_silver", _surface_fields(ts)))
        row.update(_prefixed("target_gold", _surface_fields(tg)))
        row.update(_prefixed("composite_silver", _surface_fields(cs)))
        row.update(_prefixed("composite_gold", _surface_fields(cg)))
        gold_rows.append(row)

    silver_fields = [
        "target_id",
        "in_431",
        "in_401",
        "in_no_component_2",
        "register_disposition",
        "baseline_class",
        "baseline_working_subclass",
        "mapped_class",
        "mapped_label",
        "target_silver_matches_mapped",
        "composite_silver_matches_mapped",
        "target_silver_fallback_legality",
        "composite_silver_fallback_legality",
        *[
            f"{surface}_{field}"
            for surface in ("target_silver", "composite_silver", "composite_gold")
            for field in (
                "present",
                "effective_class",
                "effective_subclasses",
                "target_working_subclass",
                "target_subclass_status",
                "decision_status",
                "tier",
                "evidence_source",
                "evidence_reason",
                "step8_decision",
                "step8_reason",
                "hold",
                "component_id",
                "component_accessions",
                "complete_identity",
            )
        ],
        "physical_reason",
    ]
    silver_rows: list[dict[str, str]] = []
    mapped_standalone_fallback: list[str] = []
    preserve_lost: list[str] = []
    known_parent_filled: list[str] = []
    illegal_fallback: list[str] = []
    uncharacterized_specific: list[str] = []
    for target_id in sorted(silver1572):
        disp = silver_disp[target_id]
        ts = target_silver[target_id]
        cs = composite_silver.get(target_id)
        cg = composite_gold.get(target_id)
        ts_fields = _surface_fields(ts)
        mapped_match_ts = (
            disp["disposition"] == "MAPPED_CANDIDATE"
            and ts_fields["effective_class"] == disp["mapped_class"]
            and ts_fields["target_working_subclass"] == disp["mapped_label"]
        )
        mapped_match_cs = (
            cs is not None
            and disp["disposition"] == "MAPPED_CANDIDATE"
            and _text(cs.get("effective_class")) == disp["mapped_class"]
            and _text(cs.get("target_working_subclass")) == disp["mapped_label"]
        )
        if (
            disp["disposition"] == "MAPPED_CANDIDATE"
            and ts_fields["target_working_subclass"] == UNCHARACTERIZED
        ):
            mapped_standalone_fallback.append(target_id)
        if disp["disposition"] == "PRESERVE_WORKING_SUBCLASS" and (
            ts_fields["target_working_subclass"] != disp["baseline_working_subclass"]
            or ts_fields["effective_class"] != disp["baseline_class"]
        ):
            preserve_lost.append(target_id)
        if (
            disp["disposition"] == "KNOWN_PARENT_NULL_SUBCLASS"
            and ts_fields["target_working_subclass"]
        ):
            known_parent_filled.append(target_id)
        ts_legal = _fallback_legal(ts, ts)
        cs_legal = _fallback_legal(cs, ts)
        if ts_legal.startswith("illegal") or cs_legal.startswith("illegal"):
            illegal_fallback.append(target_id)
        if (
            ts_fields["target_working_subclass"] == UNCHARACTERIZED
            and ts_fields["tier"] == "specific"
        ):
            uncharacterized_specific.append(target_id)
        row = {
            "target_id": target_id,
            "in_431": "true" if target_id in scalar431 else "false",
            "in_401": "true" if target_id in both401 else "false",
            "in_no_component_2": "true" if target_id in nocomp2 else "false",
            "register_disposition": disp["disposition"],
            "baseline_class": disp["baseline_class"],
            "baseline_working_subclass": disp["baseline_working_subclass"],
            "mapped_class": disp["mapped_class"],
            "mapped_label": disp["mapped_label"],
            "target_silver_matches_mapped": "true" if mapped_match_ts else "false",
            "composite_silver_matches_mapped": "true" if mapped_match_cs else "false",
            "target_silver_fallback_legality": ts_legal,
            "composite_silver_fallback_legality": cs_legal,
            "physical_reason": (
                f"register={disp['disposition']}; "
                f"target_silver={ts_fields['effective_class']}/"
                f"{ts_fields['target_working_subclass']}/"
                f"{ts_fields['target_subclass_status']}; "
                f"source={ts_fields['evidence_source']}; "
                f"reason={ts_fields['evidence_reason']}; "
                f"step8={ts_fields['step8_reason'] or ts_fields['step8_decision']}"
            ),
        }
        row.update(_prefixed("target_silver", ts_fields))
        row.update(_prefixed("composite_silver", _surface_fields(cs)))
        row.update(_prefixed("composite_gold", _surface_fields(cg)))
        silver_rows.append(row)

    def _count_filled(rows: Sequence[Mapping[str, object]], field: str) -> int:
        return sum(not _is_null(row.get(field)) for row in rows)

    gold_physical = [target_gold[target_id] for target_id in gold43]
    silver_physical = [target_silver[target_id] for target_id in silver1572]
    composite_silver_physical = [
        composite_silver[target_id] for target_id in silver1572
    ]

    remaining = [
        {
            "id": "GOLD_22_RETAIN_LOST_ON_TARGET",
            "detail": (
                "21 of 22 historical #15101 Gold assignments are Variant B fallback "
                "on Target Gold; only CHEMBL2112 retains Enzyme/Translocase."
            ),
            "ids": gold_retain_lost,
        },
        {
            "id": "CHEMBL2669_COMPOSITE_MAPPED",
            "detail": (
                "Catalog maps protein_class 154 to Enzyme / Regulatory enzyme subunit, "
                "and Composite Silver carries that L4 name, but classification fields "
                "on Composite Silver/Gold remain Variant B fallback. "
                "candidate_protein_classifications is absent from the Composite table."
            ),
            "ids": ["CHEMBL2669"],
        },
        {
            "id": "CHEMBL2065_CONTROL_VS_FULL",
            "detail": (
                "Full Target Silver has Enzyme/Hydrolase and Target Gold is absent. "
                "Native control Silver 1000 campaign is not in this checkout, so the "
                "control-side NULL cannot be physically re-read."
            ),
            "ids": ["CHEMBL2065"],
        },
        {
            "id": "SILVER_MAPPED_148_STANDALONE_FALLBACK",
            "detail": (
                "129 of 148 register mapped candidates are Variant B fallback on "
                "standalone Target Silver."
            ),
            "ids": mapped_standalone_fallback,
        },
        {
            "id": "SILVER_PRESERVE_WORKING_LOST",
            "detail": "Five historically filled Silver-only working subclasses became Variant B fallback.",
            "ids": preserve_lost,
        },
        {
            "id": "NATIVE_CONTROL_1000_922",
            "detail": "Native control campaign tables are absent; CHEMBL2065 control split stays unverified.",
            "ids": ["CHEMBL2065"],
        },
        {
            "id": "LEGACY_370_NULL_REPLAY",
            "detail": "Same-input Target 3.7.0 / Composite 1.7.0 replay is not available without Bronze.",
            "ids": [],
        },
    ]

    boundaries: dict[str, object] = {}
    for target_id in BOUNDARY_IDS:
        boundaries[target_id] = {
            "target_silver": _surface_fields(target_silver.get(target_id)),
            "target_gold": _surface_fields(target_gold.get(target_id)),
            "composite_silver": _surface_fields(composite_silver.get(target_id)),
            "composite_gold": _surface_fields(composite_gold.get(target_id)),
        }

    receipt = {
        "issue": 15266,
        "parent_issue": 15230,
        "qualification_status": "BLOCKED",
        "production_cutover": False,
        "closes_parent": False,
        "pinned_main": PINNED_MAIN,
        "pinned_candidate_commit": PINNED_CANDIDATE_COMMIT,
        "manifest_sha256": EXPECTED_MANIFEST_SHA256,
        "rf117": {
            "status": "BLOCKED",
            "exception": "RF117-LEGACY-GOLD-EXCEPTION-2026-12-23",
            "pass": False,
        },
        "tables": identities,
        "cohorts": {
            "gold_43": {
                "rows": len(gold43),
                "ids_sha256_lf": _ids_digest(gold43),
                "gold22": len(gold22),
                "gold21": len(gold21),
            },
            "silver_only_1572": {
                "rows": len(silver1572),
                "ids_sha256_lf": _ids_digest(silver1572),
                "scalar_missing_431": len(scalar431),
                "missing_both_401": len(both401),
                "no_component_2": len(nocomp2),
            },
        },
        "measured": {
            "gold_43_target_gold_class_filled": _count_filled(
                gold_physical, "effective_class"
            ),
            "gold_43_target_gold_working_filled": _count_filled(
                gold_physical, "target_working_subclass"
            ),
            "silver_1572_target_silver_class_filled": _count_filled(
                silver_physical, "effective_class"
            ),
            "silver_1572_target_silver_working_filled": _count_filled(
                silver_physical, "target_working_subclass"
            ),
            "silver_1572_target_silver_working_null": [
                target_id
                for target_id in silver1572
                if _is_null(target_silver[target_id].get("target_working_subclass"))
            ],
            "silver_1572_composite_silver_working_null": [
                target_id
                for target_id in silver1572
                if _is_null(composite_silver[target_id].get("target_working_subclass"))
            ],
            "gold_retain_lost_target_gold": gold_retain_lost,
            "mapped_148_standalone_fallback": len(mapped_standalone_fallback),
            "preserve_working_lost": preserve_lost,
            "known_parent_null_now_filled": known_parent_filled,
            "illegal_fallback": illegal_fallback,
            "uncharacterized_counted_specific": uncharacterized_specific,
            "incomplete_identity_null": {
                target_id: {
                    "target_silver_working": _text(
                        target_silver[target_id].get("target_working_subclass")
                    ),
                    "step8_reason": _surface_fields(target_silver[target_id])[
                        "step8_reason"
                    ],
                    "complete_identity": complete_identity(target_silver[target_id]),
                }
                for target_id in INCOMPLETE_IDS
            },
        },
        "boundaries": boundaries,
        "remaining_acceptance": remaining,
        "register_expectations_are_not_specific_growth": True,
        "cascade_symbols_unmodified": True,
    }
    return {
        "gold_fields": gold_fields,
        "gold_rows": gold_rows,
        "silver_fields": silver_fields,
        "silver_rows": silver_rows,
        "receipt": receipt,
        "composite_silver_working_filled": _count_filled(
            composite_silver_physical, "target_working_subclass"
        ),
    }


def write_receipts(payload: Mapping[str, object] | None = None) -> dict[str, object]:
    built = dict(payload) if payload is not None else build_receipts()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    gold_path = EVIDENCE_DIR / "gold-43-receipt.csv"
    silver_path = EVIDENCE_DIR / "silver-1572-receipt.csv"
    receipt_path = EVIDENCE_DIR / "qualification-receipt.json"
    _write_csv(gold_path, built["gold_fields"], built["gold_rows"])  # type: ignore[arg-type]
    _write_csv(silver_path, built["silver_fields"], built["silver_rows"])  # type: ignore[arg-type]
    receipt = built["receipt"]
    atomic_write_text(
        receipt_path,
        serialize_json_canonical(receipt) + "\n",  # type: ignore[arg-type]
    )
    sums = []
    for path in (gold_path, silver_path, receipt_path):
        sums.append(f"{_sha256_file(path)}  {path.name}")
    atomic_write_text(EVIDENCE_DIR / "SHA256SUMS", "\n".join(sums) + "\n")
    return cast(dict[str, object], built["receipt"])


def main() -> int:
    receipt = write_receipts()
    cohorts = cast(dict[str, dict[str, object]], receipt["cohorts"])
    remaining = cast(list[dict[str, object]], receipt["remaining_acceptance"])
    print(
        json.dumps(
            {
                "qualification_status": receipt["qualification_status"],
                "gold_43": cohorts["gold_43"]["rows"],
                "silver_1572": cohorts["silver_only_1572"]["rows"],
                "remaining": [item["id"] for item in remaining],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
