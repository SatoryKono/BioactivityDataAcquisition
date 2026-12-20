"""Isolated RF-115 inventory of the effective_subclasses reference inputs.

Refs #14634. This module does not freeze a gold reference, does not publish
expected subclass labels, and does not write Gold or Silver tables. Zero
accepted gain is the expected isolated outcome while protocol A, the 979
owner CSV, and the blind cards remain absent.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from .csv_io import read_csv_records
from .reference_coverage import (
    EXTENDED_REFERENCE_FIELDS,
    SUPPORTED_REFERENCE_FIELDS,
)
from .stage0.io import atomic_write_bytes, canonical_csv_bytes, canonical_json_bytes

RULE_VERSION = "rf115-reference-inventory-1.0.0"
ISSUE = 14634
GOLD_VERSION = 13
GOLD_ROWS = 9142
GOLD_TARGET_IDS_SHA256 = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"  # pragma: allowlist secret
GOLD_DELTA_ID = "1ae0e175-045e-418f-b537-e6623be4aabb"
CLAIMED_CARDS = 1536
CLAIMED_OVERLAP_979_685 = 228
CLAIMED_OUTSIDE_CONTROLS = 100
CLAIMED_RF008_979_OVERLAP = 19
CLAIMED_ISOMERASE = 48
CLAIMED_FORM_HOLD = 15
PROTOCOL_A_IDS = 254
INDEPENDENT_COUNT = 685
USER22_COUNT = 22
PROPOSALS22_COUNT = 22
RF008_COHORT = 112
RF008_CLASS_CONTROLS = 90
REGISTRY_TOTAL = 979
L2C_COUNT = 6
L2C_HOLD_COUNT = 4
INDEPENDENT_USER22_OVERLAP = 7
EVIDENCE_RELATIVE = Path("reports/evidence/target-gold-v13")
REGISTRY_RELATIVE = Path("configs/reference/iuphar/reviewed-subclasses/v1")
RF005A_INDEPENDENT = "rf005a-independent.csv"
RF005A_USER22 = "rf005a-user22.csv"
RF005A_PROPOSALS22 = "rf005a-proposals-22.csv"
RF005A_CONTROL_SET = "rf005a-control-set.json"
RF005A_INDEPENDENT_JSON = "rf005a-independent.json"
RF005B_QUALIFICATION = "rf005b-qualification.json"
RF100_READINESS = "rf100-readiness.json"
RF005C_REMAINING = "rf005c-remaining.csv"
REGISTRY_MANIFEST = "manifest.json"
REGISTRY_BLOCKED = "BLOCKED.md"
REGISTRY_INPUT = "input.csv"
SUMMARY_NAME = "rf115-reference-inventory.json"
LEDGER_NAME = "rf115-named-controls.csv"
BLIND_REVIEW_V2 = "blind-review-v2.csv"
BLIND_REVIEW = "blind-review.csv"
OUTSIDE_CONTROLS = "outside-controls.csv"
REVIEWER_V2 = "reviewer-v2.zip"
PROTOCOL_A_KEY = "protocol-A-254-ids"
RF008_CLASS_CONTROLS_KEY = "rf008-class-control-90-ids"
FIELD_RF008_COHORT = "rf008_cohort"
FIELD_RF008_INDEPENDENT = "rf008_independent_references"
FIELD_RF008_CLASS_CONTROLS = "rf008_separate_user_class_controls"
FIELD_EXTENSION_RF008 = "extension_intersection_with_rf008"
FIELD_CHEMBL = "chembl"
FIELD_COMPOSITE = "composite"
FIELD_TARGET = "target"
READY = "READY"
BLOCKED = "BLOCKED"
ABSENT = "ABSENT"
PRESENT = "PRESENT"
TARGET_ID = "target_id"
IN_L2C = "in_l2c"
HOLD_IS_GOLD = "hold_is_gold"
BLIND_V2_SHA256 = "f47ca21d72e1afdc8b656fde8b049520fcbdde839d60a01103d4188160872a4c"  # pragma: allowlist secret
BLIND_V1_SHA256 = "c997204975d94ba44897a92f1cfd0847dccbc72fa1fad2242cdbf3fed46b5895"  # pragma: allowlist secret
REGISTRY_INPUT_SHA256 = "9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f"  # pragma: allowlist secret
REGISTRY_ORDER_SHA256 = "8fe3d0204b0f295fcd13435465ad58807658b8b0c1a55d0317bf303d066a801b"  # pragma: allowlist secret
INDEPENDENT_LF_SHA256 = "2f8b6da5beaece8e121cd3849793141fc6fefc9278c37de11650c8366097387e"  # pragma: allowlist secret
USER22_LF_SHA256 = "56680fcb4b8ee5a1931d6dacdbc8795061bba38e12112a841a7a5433a1ff2c2a"  # pragma: allowlist secret
PROPOSALS22_LF_SHA256 = "435399ac6cc209431f8ec15a32c697168fa1a9dedd2ebc9ab04dca1afc7de04f"  # pragma: allowlist secret
INPUT_SHA256 = {
    RF005A_INDEPENDENT: (
        "c43c977e70f3076d43259996355fff4a6466ff731be23f8e7fad560efe6ebf2c"  # pragma: allowlist secret
    ),
    RF005A_USER22: (
        "684ba9892002f89ab02d056198f3165accb0d84639d2c720aa216461d0ead679"  # pragma: allowlist secret
    ),
    RF005A_PROPOSALS22: (
        "64b6227751d7f8388fdd771af0a6f1901008434c0cbabe69d25bd85770169fe0"  # pragma: allowlist secret
    ),
    RF005A_CONTROL_SET: (
        "102ab2ef3208cf9c989666d06e6217208412db77d0c9785fdb6f0fc59c482495"  # pragma: allowlist secret
    ),
    RF005A_INDEPENDENT_JSON: (
        "27b265468efbd513f079c4816b4b31a5d00a3946030f7a10391cb3d659dd37a6"  # pragma: allowlist secret
    ),
    RF005B_QUALIFICATION: (
        "296bfe86ae2d9606ce35769c8385403b5af5dfffd5f12e4643419fd739f0955f"  # pragma: allowlist secret
    ),
    RF100_READINESS: (
        "390b31dca1393316f9da830a90e0f30cb1c6a2052bb1099e3d07cb4cf0188855"  # pragma: allowlist secret
    ),
    RF005C_REMAINING: (
        "b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521"  # pragma: allowlist secret
    ),
}
REGISTRY_SHA256 = {
    REGISTRY_MANIFEST: (
        "3ed77b58d85d8af035add98847f49231ca3211aeae815f61344c4e742ce5e2ad"  # pragma: allowlist secret
    ),
    REGISTRY_BLOCKED: (
        "996b203a2a1af1009236d39420d5f44bdb668ca741acfcae5f29380ae11db079"  # pragma: allowlist secret
    ),
}
NAMED_CONTROL_IDS = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL2364674",
    "CHEMBL2364679",
    "CHEMBL2730",
    "CHEMBL4105913",
    "CHEMBL4523497",
    "CHEMBL4630804",
    "CHEMBL4680035",
    "CHEMBL5045",
)
L2C_HOLD_IDS = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL4105913",
    "CHEMBL4630804",
)
LEDGER_FIELDS = (
    TARGET_ID,
    "in_independent_685",
    "in_user22",
    "in_rf008_proposals_22",
    IN_L2C,
    "prior_independent_verdict",
    "class_observed",
    "subclass_status",
    HOLD_IS_GOLD,
    "reason",
)
ABSENT_INPUTS = (
    BLIND_REVIEW_V2,
    BLIND_REVIEW,
    OUTSIDE_CONTROLS,
    REVIEWER_V2,
    PROTOCOL_A_KEY,
    RF008_CLASS_CONTROLS_KEY,
)


def lf_digest(ids: Iterable[str]) -> str:
    """Return the SHA-256 of sorted IDs joined by LF with a trailing LF."""
    payload = ("\n".join(sorted(ids)) + "\n").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_digest(path: Path) -> str:
    """Return the SHA-256 of a file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _checked_bytes(path: Path, expected: str) -> bytes:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected:
        raise ValueError(f"hash mismatch for {path.name}: {digest}")
    return raw


def _csv_rows(path: Path, expected: str) -> tuple[dict[str, str], ...]:
    _headers, rows = read_csv_records(_checked_bytes(path, expected))
    return rows


def _json_object(path: Path, expected: str) -> dict[str, object]:
    loaded = json.loads(_checked_bytes(path, expected).decode("utf-8"))
    if not isinstance(loaded, dict):
        raise TypeError(f"{path.name} must contain a JSON object")
    return loaded


def _unique_ids(rows: tuple[dict[str, str], ...], label: str) -> set[str]:
    ids = [row[TARGET_ID] for row in rows]
    unique = set(ids)
    if len(ids) != len(unique):
        raise ValueError(f"{label} contains duplicate target_id values")
    return unique


def _index(rows: tuple[dict[str, str], ...]) -> dict[str, dict[str, str]]:
    return {row[TARGET_ID]: row for row in rows}


def _flag(value: bool) -> str:
    return "1" if value else "0"


def _absent_paths(repo_root: Path) -> dict[str, str]:
    evidence = repo_root / EVIDENCE_RELATIVE
    registry = repo_root / REGISTRY_RELATIVE
    found: dict[str, str] = {}
    candidates = {
        BLIND_REVIEW_V2: (
            repo_root / BLIND_REVIEW_V2,
            evidence / BLIND_REVIEW_V2,
        ),
        BLIND_REVIEW: (
            repo_root / BLIND_REVIEW,
            evidence / BLIND_REVIEW,
        ),
        OUTSIDE_CONTROLS: (
            repo_root / OUTSIDE_CONTROLS,
            evidence / OUTSIDE_CONTROLS,
        ),
        REVIEWER_V2: (
            repo_root / REVIEWER_V2,
            evidence / REVIEWER_V2,
        ),
        REGISTRY_INPUT: (registry / REGISTRY_INPUT,),
    }
    for name, paths in candidates.items():
        present = any(path.is_file() for path in paths)
        found[name] = PRESENT if present else ABSENT
    for name in (PROTOCOL_A_KEY, RF008_CLASS_CONTROLS_KEY):
        present = any(
            (folder / (name + suffix)).is_file()
            for folder in (repo_root, evidence, registry)
            for suffix in ("", ".csv", ".json")
        )
        found[name] = PRESENT if present else ABSENT
    return found


def _require_absent(status: Mapping[str, str]) -> None:
    present = [name for name, value in status.items() if value != ABSENT]
    if present:
        raise ValueError(
            "RF-115 freeze inputs appeared without a new inventory: "
            + ",".join(sorted(present))
        )


def _rf008_omits_subclasses() -> bool:
    fields = SUPPORTED_REFERENCE_FIELDS | EXTENDED_REFERENCE_FIELDS
    return "effective_subclasses" not in fields


def _named_reason(target_id: str, independent: Mapping[str, str] | None) -> str:
    if target_id == "CHEMBL2730":
        return "TRANSFERASE_REQUIRES_SEPARATE_LABELING"
    if target_id == "CHEMBL4523497":
        return "LYASE_REQUIRES_SEPARATE_LABELING"
    if target_id in L2C_HOLD_IDS:
        return "L2C_PARENT_ROLE_HOLD_NOT_GOLD"
    if target_id in {"CHEMBL2364674", "CHEMBL2364679"}:
        return "GOLD_SUBCLASS_LOSS_UNCONFIRMED"
    if independent and independent.get("verdict") == "HOLD":
        return "PRIOR_HOLD_NOT_GOLD"
    return "MEMBERSHIP_ONLY_NOT_FROZEN_GOLD"


def _class_observed(
    target_id: str,
    independent: Mapping[str, dict[str, str]],
    user22: Mapping[str, dict[str, str]],
) -> str:
    if target_id in user22:
        return user22[target_id]["user_class"]
    if target_id in independent:
        return independent[target_id]["gold_parent"]
    return ""


def build_named_controls(
    independent_rows: Mapping[str, dict[str, str]],
    user22_rows: Mapping[str, dict[str, str]],
    proposals_ids: set[str],
) -> list[dict[str, str]]:
    """Build membership rows without publishing expected subclass labels."""
    independent_ids = set(independent_rows)
    user22_ids = set(user22_rows)
    rows: list[dict[str, str]] = []
    for target_id in NAMED_CONTROL_IDS:
        independent = independent_rows.get(target_id)
        in_l2c = bool(independent and independent.get(IN_L2C) == "1")
        rows.append(
            {
                TARGET_ID: target_id,
                "in_independent_685": _flag(target_id in independent_ids),
                "in_user22": _flag(target_id in user22_ids),
                "in_rf008_proposals_22": _flag(target_id in proposals_ids),
                IN_L2C: _flag(in_l2c),
                "prior_independent_verdict": (
                    independent["verdict"] if independent else ""
                ),
                "class_observed": _class_observed(
                    target_id, independent_rows, user22_rows
                ),
                "subclass_status": "UNCONFIRMED",
                HOLD_IS_GOLD: "0",
                "reason": _named_reason(target_id, independent),
            }
        )
    return rows


def load_repository_inputs(repo_root: Path) -> dict[str, object]:
    """Load hash-pinned in-repo RF-115 inputs."""
    evidence = repo_root / EVIDENCE_RELATIVE
    registry = repo_root / REGISTRY_RELATIVE
    independent = _csv_rows(
        evidence / RF005A_INDEPENDENT, INPUT_SHA256[RF005A_INDEPENDENT]
    )
    user22 = _csv_rows(evidence / RF005A_USER22, INPUT_SHA256[RF005A_USER22])
    proposals = _csv_rows(
        evidence / RF005A_PROPOSALS22, INPUT_SHA256[RF005A_PROPOSALS22]
    )
    remaining = _csv_rows(evidence / RF005C_REMAINING, INPUT_SHA256[RF005C_REMAINING])
    control_set = _json_object(
        evidence / RF005A_CONTROL_SET, INPUT_SHA256[RF005A_CONTROL_SET]
    )
    independent_meta = _json_object(
        evidence / RF005A_INDEPENDENT_JSON,
        INPUT_SHA256[RF005A_INDEPENDENT_JSON],
    )
    qualification = _json_object(
        evidence / RF005B_QUALIFICATION, INPUT_SHA256[RF005B_QUALIFICATION]
    )
    readiness = _json_object(evidence / RF100_READINESS, INPUT_SHA256[RF100_READINESS])
    manifest = _json_object(
        registry / REGISTRY_MANIFEST, REGISTRY_SHA256[REGISTRY_MANIFEST]
    )
    _checked_bytes(registry / REGISTRY_BLOCKED, REGISTRY_SHA256[REGISTRY_BLOCKED])
    return {
        "independent": independent,
        "user22": user22,
        "proposals": proposals,
        "remaining": remaining,
        "control_set": control_set,
        "independent_meta": independent_meta,
        "qualification": qualification,
        "readiness": readiness,
        "manifest": manifest,
    }


def _assert_count_and_digest(
    ids: set[str], expected_count: int, expected_digest: str, label: str
) -> None:
    if len(ids) != expected_count:
        raise ValueError(f"{label} is not {expected_count} unique IDs")
    if lf_digest(ids) != expected_digest:
        raise ValueError(f"{label} sorted-ID digest mismatch")


def _assert_cohorts(
    independent_ids: set[str],
    user22_ids: set[str],
    proposals_ids: set[str],
    remaining_ids: set[str],
    proposals: tuple[dict[str, str], ...],
) -> None:
    _assert_count_and_digest(
        independent_ids,
        INDEPENDENT_COUNT,
        INDEPENDENT_LF_SHA256,
        "independent cohort",
    )
    _assert_count_and_digest(
        user22_ids, USER22_COUNT, USER22_LF_SHA256, "user22 cohort"
    )
    _assert_count_and_digest(
        proposals_ids,
        PROPOSALS22_COUNT,
        PROPOSALS22_LF_SHA256,
        "proposals-22 cohort",
    )
    if not independent_ids <= remaining_ids:
        raise ValueError("independent IDs are not a subset of remaining")
    if independent_ids & proposals_ids:
        raise ValueError("RF-008 proposals-22 intersect the 685 extensions")
    if any(row.get("in_extension_685") != "0" for row in proposals):
        raise ValueError("proposals-22 in_extension_685 is not uniformly 0")
    if len(independent_ids & user22_ids) != INDEPENDENT_USER22_OVERLAP:
        raise ValueError("independent ∩ user22 is not 7")


def _control_counts(control_set: Mapping[str, object]) -> dict[str, int]:
    controls = control_set.get("controls")
    if not isinstance(controls, dict):
        raise TypeError("control-set.controls must be an object")
    counts = {
        FIELD_RF008_COHORT: int(controls[FIELD_RF008_COHORT]),
        FIELD_RF008_INDEPENDENT: int(controls[FIELD_RF008_INDEPENDENT]),
        FIELD_RF008_CLASS_CONTROLS: int(controls[FIELD_RF008_CLASS_CONTROLS]),
        FIELD_EXTENSION_RF008: int(controls[FIELD_EXTENSION_RF008]),
    }
    expected = {
        FIELD_RF008_COHORT: RF008_COHORT,
        FIELD_RF008_INDEPENDENT: PROPOSALS22_COUNT,
        FIELD_RF008_CLASS_CONTROLS: RF008_CLASS_CONTROLS,
        FIELD_EXTENSION_RF008: 0,
    }
    drifted = [key for key, value in expected.items() if counts[key] != value]
    if drifted:
        raise ValueError("RF-008 control-set counts drifted")
    return counts


def _readiness_marks(readiness: Mapping[str, object]) -> dict[str, str]:
    statuses = readiness.get("statuses")
    if not isinstance(statuses, dict):
        raise TypeError("rf100 statuses must be an object")
    marks = {
        FIELD_CHEMBL: str(statuses[FIELD_CHEMBL]),
        FIELD_COMPOSITE: str(statuses[FIELD_COMPOSITE]),
        FIELD_TARGET: str(statuses[FIELD_TARGET]),
    }
    expected = {
        FIELD_CHEMBL: READY,
        FIELD_COMPOSITE: BLOCKED,
        FIELD_TARGET: READY,
    }
    drifted = [key for key, value in expected.items() if marks[key] != value]
    if drifted:
        raise ValueError("RF-100 readiness marks drifted")
    return marks


def _registry_block(manifest: Mapping[str, object]) -> dict[str, object]:
    if manifest.get("status") != "EXTERNAL_INPUT_REQUIRED":
        raise ValueError("979 registry manifest is not EXTERNAL_INPUT_REQUIRED")
    if manifest.get("total") != REGISTRY_TOTAL:
        raise ValueError("979 registry total drifted")
    if manifest.get("input_sha256") != REGISTRY_INPUT_SHA256:
        raise ValueError("979 registry input hash drifted")
    if manifest.get("sorted_keys_sha256") != REGISTRY_ORDER_SHA256:
        raise ValueError("979 registry key hash drifted")
    if manifest.get("l2c_overlap") != L2C_COUNT:
        raise ValueError("979 registry L2C overlap drifted")
    return {
        "decisions": 0,
        "input_csv": ABSENT,
        "manifest_status": "EXTERNAL_INPUT_REQUIRED",
        "status": BLOCKED,
        "total_claimed": REGISTRY_TOTAL,
    }


def _tuple_rows(inputs: Mapping[str, object], key: str) -> tuple[dict[str, str], ...]:
    rows = inputs[key]
    if not isinstance(rows, tuple):
        raise TypeError(f"{key} rows must be a tuple")
    return rows


def _mapping_input(inputs: Mapping[str, object], key: str) -> dict[str, object]:
    value = inputs[key]
    if not isinstance(value, dict):
        raise TypeError(f"{key} must be a mapping")
    return value


def _assert_l2c(
    independent_rows: tuple[dict[str, str], ...],
    independent_index: Mapping[str, dict[str, str]],
) -> None:
    l2c_ids = {row[TARGET_ID] for row in independent_rows if row.get(IN_L2C) == "1"}
    l2c_hold = {
        target_id
        for target_id in l2c_ids
        if independent_index[target_id]["verdict"] == "HOLD"
    }
    if len(l2c_ids) != L2C_COUNT or l2c_hold != set(L2C_HOLD_IDS):
        raise ValueError("L2C HOLD membership drifted")


def build_inventory(repo_root: Path) -> tuple[dict[str, object], list[dict[str, str]]]:
    """Build the isolated RF-115 inventory and named-control ledger."""
    inputs = load_repository_inputs(repo_root)
    independent_rows = _tuple_rows(inputs, "independent")
    user22_rows = _tuple_rows(inputs, "user22")
    proposals_rows = _tuple_rows(inputs, "proposals")
    remaining_rows = _tuple_rows(inputs, "remaining")
    independent_ids = _unique_ids(independent_rows, RF005A_INDEPENDENT)
    user22_ids = _unique_ids(user22_rows, RF005A_USER22)
    proposals_ids = _unique_ids(proposals_rows, RF005A_PROPOSALS22)
    remaining_ids = _unique_ids(remaining_rows, RF005C_REMAINING)
    _assert_cohorts(
        independent_ids,
        user22_ids,
        proposals_ids,
        remaining_ids,
        proposals_rows,
    )
    absent = _absent_paths(repo_root)
    _require_absent(absent)
    if not _rf008_omits_subclasses():
        raise ValueError("RF-008 field sets now include effective_subclasses")
    independent_index = _index(independent_rows)
    user22_index = _index(user22_rows)
    _assert_l2c(independent_rows, independent_index)
    named = build_named_controls(independent_index, user22_index, proposals_ids)
    control_set = _mapping_input(inputs, "control_set")
    readiness = _mapping_input(inputs, "readiness")
    manifest = _mapping_input(inputs, "manifest")
    summary = {
        "accepted_gain": 0,
        "approved_gold_cards": 0,
        "as_of": "2026-12-20",
        "blind_cards": {
            "archive_v1_sha256": BLIND_V1_SHA256,
            "blind_review_v2_sha256": BLIND_V2_SHA256,
            "status": BLOCKED,
        },
        "claimed": {
            "cards": CLAIMED_CARDS,
            "formula": "979 + 685 - 228 + 100",
            "isomerase": CLAIMED_ISOMERASE,
            "form_hold_r0012": CLAIMED_FORM_HOLD,
            "overlap_979_685": CLAIMED_OVERLAP_979_685,
            "outside_controls": CLAIMED_OUTSIDE_CONTROLS,
            "rf008_intersect_979": CLAIMED_RF008_979_OVERLAP,
            "status": "CLAIMED_UNVERIFIED",
        },
        "freeze": BLOCKED,
        "gold": {
            "delta_id": GOLD_DELTA_ID,
            "rows": GOLD_ROWS,
            "sorted_target_id_lf_sha256": GOLD_TARGET_IDS_SHA256,
            "version": GOLD_VERSION,
            "writes": 0,
        },
        HOLD_IS_GOLD: False,
        "inputs": {
            "absent": absent,
            "pinned_sha256": {
                **INPUT_SHA256,
                **{
                    f"reviewed-subclasses/v1/{name}": digest
                    for name, digest in REGISTRY_SHA256.items()
                },
            },
        },
        "issue": ISSUE,
        "protocol_a": {
            "closed_ids": PROTOCOL_A_IDS,
            "reason": "signed protocol A and the 254-ID key are absent",
            "status": BLOCKED,
        },
        "recomputed": {
            "independent_in_remaining": INDEPENDENT_COUNT,
            "independent_intersect_proposals_22": 0,
            "independent_intersect_user22": INDEPENDENT_USER22_OVERLAP,
            "independent_sorted_lf_sha256": INDEPENDENT_LF_SHA256,
            "independent_unique": INDEPENDENT_COUNT,
            "l2c_hold": L2C_HOLD_COUNT,
            "l2c_independent": L2C_COUNT,
            "proposals_22_sorted_lf_sha256": PROPOSALS22_LF_SHA256,
            "proposals_22_unique": PROPOSALS22_COUNT,
            "rf008_fields_include_effective_subclasses": False,
            "user22_sorted_lf_sha256": USER22_LF_SHA256,
            "user22_unique": USER22_COUNT,
        },
        "registry_979": _registry_block(manifest),
        "rf008_control_set": _control_counts(control_set),
        "rf100": _readiness_marks(readiness),
        "rule_version": RULE_VERSION,
        "silver_writes": 0,
        "unrecomputable_without_absent_inputs": [
            "228 = 979 ∩ 685",
            "19 = RF-008 22+90 ∩ 979",
            "90 class-control IDs",
            "100 outside controls",
            "1536 blind cards",
            "48 Isomerase / 15 FORM_HOLD R0012",
            "protocol A 254 IDs",
        ],
    }
    return summary, named


def write_published_inventory(repo_root: Path) -> dict[str, object]:
    """Write the isolated summary JSON and named-control ledger."""
    summary, named = build_inventory(repo_root)
    evidence = repo_root / EVIDENCE_RELATIVE
    atomic_write_bytes(
        evidence / SUMMARY_NAME,
        canonical_json_bytes(summary),
        root=repo_root,
    )
    atomic_write_bytes(
        evidence / LEDGER_NAME,
        canonical_csv_bytes(LEDGER_FIELDS, named),
        root=repo_root,
    )
    return summary


def main() -> None:
    """Rebuild the published RF-115 inventory from the repository root."""
    write_published_inventory(Path(__file__).resolve().parents[2])


if __name__ == "__main__":
    main()
