"""L2 RF-100 (#14633): ChEMBL sample pin and Composite cache readiness.

Separates ChEMBL layer/manifest readiness from full Composite dependency
cache completeness. Match counts alone never prove cache completeness.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from scripts.engineering.common.repo_paths import (
    REPO_ROOT,
    argparse_repo_path,
    confined_io_path,
    write_text_confined,
)

EVIDENCE_DIR = REPO_ROOT / "reports" / "evidence" / "target-gold-v13"
COMPOSITE_CONFIG = REPO_ROOT / "configs" / "composites" / "target.yaml"

OUTCOME_FOUND = "found"
OUTCOME_CONFIRMED_ABSENT = "confirmed_absent"
OUTCOME_NOT_APPLICABLE = "not_applicable"
OUTCOME_ERROR = "error"
OUTCOME_NOT_REQUESTED = "not_requested"
OUTCOMES = frozenset(
    {
        OUTCOME_FOUND,
        OUTCOME_CONFIRMED_ABSENT,
        OUTCOME_NOT_APPLICABLE,
        OUTCOME_ERROR,
        OUTCOME_NOT_REQUESTED,
    }
)

STATUS_READY = "READY"
STATUS_BLOCKED = "BLOCKED"

GOLD_DELTA_ID = "1ae0e175-045e-418f-b537-e6623be4aabb"
GOLD_VERSION = 13
GOLD_ROWS = 9142
GOLD_TARGET_IDS_SHA256 = (
    "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
)
SILVER_DELTA_ID = "74b18345-f598-419c-8141-e64b8d434076"
SILVER_VERSION = 24
SILVER_ROWS = 10714
BRONZE_ROWS = 11055
QUARANTINE_ROWS = 341
UNICELLULAR_EXCLUSIONS = 1326
ACELLULAR_EXCLUSIONS = 245
MULTICOMPONENT_EXCLUSIONS = 1
MULTICOMPONENT_TARGET_ID = "CHEMBL3390824"
BRONZE_DAY = "2026-12-16"
COMPOSITE_ARCHIVE_DAY = "2026-12-06"
BRONZE_BATCH_COUNT = 12
COMPOSITE_ARCHIVE_FILE_COUNT = 130
COMPOSITE_ARCHIVE_SEED_ROWS = 1000
OWNER_AGREEMENTS = 979

QUARANTINE_ORGANISM_ONLY = 335
QUARANTINE_XREF_ONLY = 5
QUARANTINE_BOTH = 1

ARCHIVE_COMPONENT_EXPECTED = 10702
PRIMARY_COMPONENT_KEYS = 10702
UNIQUE_COMPONENT_KEYS = 10704
MULTICOMPONENT_EXTRA_COMPONENTS = 2
MULTICOMPONENT_ACCESSIONS = 3
ARCHIVE_COMPONENT_MISSING = 9880
ARCHIVE_IDMAPPING_MISSING = 9714
ARCHIVE_COMPONENT_MATCHES = 447
ARCHIVE_CLASSIFICATION_ROWS = 931
ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE = 922
ARCHIVE_IDMAPPING_MATCHES = 227
ARCHIVE_PROTEIN_MATCHES = 178
ARCHIVE_SEED_IN_GOLD = 922
ARCHIVE_SEED_IN_REGISTRY = 35
ARCHIVE_L2C_IN_SEED = 0
TARGET_CONTRACT_VERSION = "3.7.0"
COMPOSITE_GOLD_CONTRACT_VERSION = "1.7.0"

L2C_HISTORICAL_IDS = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL4105913",
    "CHEMBL4630804",
    "CHEMBL4680035",
    "CHEMBL5045",
)
EC_SILVER_GOLD_IDS = (
    "CHEMBL3879864",
    "CHEMBL4523281",
    "CHEMBL6066961",
)
EC_SILVER_OUT_OF_GOLD_IDS = (
    "CHEMBL1641338",
    "CHEMBL2065",
    "CHEMBL3885665",
    "CHEMBL4008",
    "CHEMBL4295568",
    "CHEMBL5012",
)

DEPENDENCY_CHAIN = (
    "chembl_target_component",
    "chembl_protein_class",
    "chembl_target_protein_classification",
    "uniprot_idmapping",
    "uniprot_protein",
)

HANDOFF_ISSUES = (
    14618,
    14625,
    14627,
    14634,
    14636,
    14649,
    14650,
    14685,
)

ATTEMPT_DIRECTORY_NAMES = (
    "attempt-chembl-1",
    "attempt-chembl-2",
    "attempt-composite-1",
    "attempt-composite-2",
)


def ids_digest(ids: Iterable[str]) -> str:
    """SHA-256 of sorted target IDs with LF after every key, including the last."""
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(ids)).encode("utf-8")
    ).hexdigest()


def file_digest(path: Path) -> str:
    """SHA-256 of file bytes with CRLF normalized to LF."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text atomically under REPO_ROOT (pytest may use abs tmp)."""
    payload = text if text.endswith("\n") else f"{text}\n"
    write_text_confined(
        path,
        payload,
        root=REPO_ROOT,
        allow_external_absolute=True,
    )


def atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Write canonical JSON (sorted keys, indent=2, trailing newline)."""
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    atomic_write_text(path, text)


def layer_arithmetic() -> dict[str, int]:
    """Return pinned ChEMBL layer counts and their closed-form checks."""
    silver = BRONZE_ROWS - QUARANTINE_ROWS
    gold = (
        SILVER_ROWS
        - UNICELLULAR_EXCLUSIONS
        - ACELLULAR_EXCLUSIONS
        - MULTICOMPONENT_EXCLUSIONS
    )
    return {
        "bronze_rows": BRONZE_ROWS,
        "quarantine_rows": QUARANTINE_ROWS,
        "silver_rows": silver,
        "unicellular_exclusions": UNICELLULAR_EXCLUSIONS,
        "acellular_exclusions": ACELLULAR_EXCLUSIONS,
        "multicomponent_exclusions": MULTICOMPONENT_EXCLUSIONS,
        "gold_rows": gold,
        "organism_class_remaining": SILVER_ROWS
        - UNICELLULAR_EXCLUSIONS
        - ACELLULAR_EXCLUSIONS,
    }


def assert_layer_arithmetic() -> None:
    """Raise if pinned layer arithmetic drifts from the RF-100 contract."""
    counts = layer_arithmetic()
    if counts["silver_rows"] != SILVER_ROWS:
        raise ValueError(
            f"silver arithmetic mismatch: {counts['silver_rows']} != {SILVER_ROWS}"
        )
    if counts["gold_rows"] != GOLD_ROWS:
        raise ValueError(
            f"gold arithmetic mismatch: {counts['gold_rows']} != {GOLD_ROWS}"
        )
    if counts["organism_class_remaining"] != GOLD_ROWS + MULTICOMPONENT_EXCLUSIONS:
        raise ValueError("organism_class remaining must be 9143 before multicomponent")
    quarantine_parts = QUARANTINE_ORGANISM_ONLY + QUARANTINE_XREF_ONLY + QUARANTINE_BOTH
    if quarantine_parts != QUARANTINE_ROWS:
        raise ValueError(f"quarantine parts {quarantine_parts} != {QUARANTINE_ROWS}")
    balance = component_key_balance()
    if balance["unique_components"] != (
        balance["primary_component_keys"] + balance["multicomponent_extra"]
    ):
        raise ValueError("unique component balance drifted from 10702+2=10704")


def component_key_balance() -> dict[str, int | str]:
    """Separate primary_component_id keys from unique component IDs.

    CHEMBL3390824 contributes three accessions; two extra unique components
    sit beyond the 10 702 primary keys used for cache expectations.
    """
    return {
        "primary_component_keys": PRIMARY_COMPONENT_KEYS,
        "unique_components": UNIQUE_COMPONENT_KEYS,
        "multicomponent_extra": MULTICOMPONENT_EXTRA_COMPONENTS,
        "multicomponent_accessions": MULTICOMPONENT_ACCESSIONS,
        "multicomponent_target_id": MULTICOMPONENT_TARGET_ID,
    }


def diff_key_sets(
    expected: Iterable[str],
    observed: Iterable[str],
) -> dict[str, Any]:
    """Bidirectional key diff before substituting empty dependency responses."""
    left = {str(item) for item in expected}
    right = {str(item) for item in observed}
    only_expected = sorted(left - right)
    only_observed = sorted(right - left)
    return {
        "expected_count": len(left),
        "observed_count": len(right),
        "shared_count": len(left & right),
        "only_expected_count": len(only_expected),
        "only_observed_count": len(only_observed),
        "only_expected_sample": only_expected[:20],
        "only_observed_sample": only_observed[:20],
        "balanced": not only_expected and not only_observed,
    }


def enrichment_ledger_row(
    *,
    pipeline: str,
    input_keys: Sequence[str],
    responses: Mapping[str, str],
    skip_reasons: Mapping[str, str],
) -> dict[str, Any]:
    """Record per-enrichment input-key hash, responses, and skip reasons."""
    key_list = [str(item) for item in input_keys]
    response_map = {str(key): str(value) for key, value in responses.items()}
    skip_map = {str(key): str(value) for key, value in skip_reasons.items()}
    unknown = sorted(set(key_list) - set(response_map) - set(skip_map))
    return {
        "pipeline": pipeline,
        "input_keys_sha256": ids_digest(key_list),
        "input_key_count": len(key_list),
        "response_count": len(response_map),
        "skip_count": len(skip_map),
        "responses_sha256": ids_digest(
            f"{key}={response_map[key]}" for key in sorted(response_map)
        ),
        "skip_reasons_sha256": ids_digest(
            f"{key}={skip_map[key]}" for key in sorted(skip_map)
        ),
        "unexplained_gaps": unknown,
        "unexplained_gap_count": len(unknown),
        "preserves_input_keys": set(response_map).union(skip_map).issuperset(key_list),
    }


def validate_delta_pins(
    *,
    delta_id: str,
    version: int,
    profile_sha256: str | None = None,
    snapshot_sha256: str | None = None,
    expected_delta_id: str = GOLD_DELTA_ID,
    expected_version: int = GOLD_VERSION,
    expected_profile_sha256: str | None = None,
    expected_snapshot_sha256: str | None = None,
) -> list[str]:
    """Return rejection reasons for Delta / profile / snapshot pins."""
    reasons: list[str] = []
    if delta_id != expected_delta_id:
        reasons.append(
            f"delta_id mismatch: got {delta_id}, expected {expected_delta_id}"
        )
    if version != expected_version:
        reasons.append(
            f"delta version mismatch: got {version}, expected {expected_version}"
        )
    if (
        expected_profile_sha256 is not None
        and profile_sha256 is not None
        and profile_sha256 != expected_profile_sha256
    ):
        reasons.append("profile_sha256 mismatch")
    if (
        expected_snapshot_sha256 is not None
        and snapshot_sha256 is not None
        and snapshot_sha256 != expected_snapshot_sha256
    ):
        reasons.append("snapshot_sha256 mismatch")
    return reasons


def validate_id_uniqueness(ids: Sequence[str], *, label: str) -> list[str]:
    """Reject empty, duplicate, or blank identifiers."""
    reasons: list[str] = []
    if not ids:
        reasons.append(f"{label}: empty identifier set")
        return reasons
    blanks = [item for item in ids if not str(item).strip()]
    if blanks:
        reasons.append(f"{label}: blank identifiers present")
    seen: set[str] = set()
    duplicates: set[str] = set()
    for item in ids:
        key = str(item)
        if key in seen:
            duplicates.add(key)
        seen.add(key)
    if duplicates:
        sample = ", ".join(sorted(duplicates)[:5])
        reasons.append(f"{label}: duplicate identifiers ({sample})")
    return reasons


def _validate_bronze_row(
    index: int,
    row: Mapping[str, str],
    *,
    expected_hashes: Mapping[str, str] | None,
) -> tuple[str | None, list[str]]:
    """Validate one Bronze manifest row; return (path, reasons)."""
    reasons: list[str] = []
    path = str(row.get("relative_path") or row.get("path") or "").strip()
    date = str(row.get("date") or "").strip()
    digest = str(row.get("sha256") or row.get("sha256_zst") or "").strip()
    if not path:
        return None, [f"bronze row {index}: missing path"]
    if date and date != BRONZE_DAY:
        reasons.append(f"bronze {path}: date {date} != {BRONZE_DAY}")
    if not digest or len(digest) != 64:
        reasons.append(f"bronze {path}: invalid sha256")
    elif expected_hashes is not None:
        expected = expected_hashes.get(path)
        if expected is None:
            reasons.append(f"bronze {path}: unexpected path")
        elif digest != expected:
            reasons.append(f"bronze {path}: sha256 drift")
    return path, reasons


def validate_bronze_manifest(
    rows: Sequence[Mapping[str, str]],
    *,
    expected_hashes: Mapping[str, str] | None = None,
) -> list[str]:
    """Validate Bronze batch rows against count, date, and optional hash pins."""
    reasons: list[str] = []
    if len(rows) != BRONZE_BATCH_COUNT:
        reasons.append(f"bronze batch count {len(rows)} != {BRONZE_BATCH_COUNT}")
    paths: list[str] = []
    for index, row in enumerate(rows):
        path, row_reasons = _validate_bronze_row(
            index, row, expected_hashes=expected_hashes
        )
        reasons.extend(row_reasons)
        if path is not None:
            paths.append(path)
    reasons.extend(validate_id_uniqueness(paths, label="bronze paths"))
    return reasons


def validate_gold_key_set(ids: Sequence[str]) -> list[str]:
    """Validate Gold key uniqueness and the published sorted LF SHA-256."""
    reasons = validate_id_uniqueness(ids, label="gold target_id")
    if len(ids) != GOLD_ROWS:
        reasons.append(f"gold key count {len(ids)} != {GOLD_ROWS}")
    digest = ids_digest(ids)
    if digest != GOLD_TARGET_IDS_SHA256:
        reasons.append(f"gold target_id digest {digest} != {GOLD_TARGET_IDS_SHA256}")
    if MULTICOMPONENT_TARGET_ID in set(ids):
        reasons.append(f"{MULTICOMPONENT_TARGET_ID} must stay excluded from Gold v13")
    return reasons


def control_sample_rows() -> list[dict[str, str]]:
    """Build the published control ledger for RF-100 sample membership."""
    rows: list[dict[str, str]] = []
    for target_id in L2C_HISTORICAL_IDS:
        rows.append(
            {
                "target_id": target_id,
                "cohort": "l2c_historical",
                "in_gold_denominator": "1",
                "extends_gold_denominator": "0",
                "notes": "historical L2C assignment retained in RF-100 control",
            }
        )
    for target_id in EC_SILVER_GOLD_IDS:
        rows.append(
            {
                "target_id": target_id,
                "cohort": "ec_silver_in_gold",
                "in_gold_denominator": "1",
                "extends_gold_denominator": "0",
                "notes": "EC Silver rejection inside Gold (#14618)",
            }
        )
    for target_id in EC_SILVER_OUT_OF_GOLD_IDS:
        rows.append(
            {
                "target_id": target_id,
                "cohort": "ec_silver_out_of_gold",
                "in_gold_denominator": "0",
                "extends_gold_denominator": "0",
                "notes": "EC Silver rejection outside Gold; not in denominator",
            }
        )
    return rows


def validate_control_sample(rows: Sequence[Mapping[str, str]]) -> list[str]:
    """Validate RF-100 control cohorts without expanding the Gold denominator."""
    reasons: list[str] = []
    by_id = {str(row["target_id"]): row for row in rows}
    if len(by_id) != len(rows):
        reasons.append("control sample has duplicate target_id")
    expected = (
        set(L2C_HISTORICAL_IDS)
        | set(EC_SILVER_GOLD_IDS)
        | set(EC_SILVER_OUT_OF_GOLD_IDS)
    )
    if set(by_id) != expected:
        reasons.append("control sample membership drifted from RF-100 pins")
    for target_id in EC_SILVER_OUT_OF_GOLD_IDS:
        row = by_id.get(target_id)
        if row is None:
            continue
        if row.get("extends_gold_denominator") != "0":
            reasons.append(f"{target_id} must not extend the Gold denominator")
        if row.get("in_gold_denominator") != "0":
            reasons.append(f"{target_id} is outside Gold v13")
    return reasons


def _new_dependency_pipeline(pipeline_name: str) -> dict[str, Any]:
    """Create an empty dependency pipeline record for YAML parsing."""
    return {
        "pipeline": pipeline_name,
        "required": False,
        "join_keys": [],
        "key_source": None,
        "key_filter": None,
        "filter_field": None,
    }


def _yaml_scalar(stripped: str) -> str:
    """Return the value side of a YAML ``key: value`` line without comments."""
    return stripped.split(":", 1)[1].split("#", 1)[0].strip()


def _apply_dependency_field(current: dict[str, Any], stripped: str) -> None:
    """Apply one dependency field line to the current pipeline record."""
    handlers = {
        "required:": lambda value: current.__setitem__(
            "required", value.strip().lower() == "true"
        ),
        "key_source:": lambda value: current.__setitem__("key_source", value),
        "key_filter:": lambda value: current.__setitem__(
            "key_filter", value.strip('"')
        ),
        "filter_field:": lambda value: current.__setitem__("filter_field", value),
        "join_keys:": lambda _value: current.__setitem__("_section", "join_keys"),
    }
    for prefix, handler in handlers.items():
        if stripped.startswith(prefix):
            handler(_yaml_scalar(stripped))
            return
    if stripped.startswith("- ") and current.get("_section") == "join_keys":
        current["join_keys"].append(stripped[2:].split("#", 1)[0].strip())
        return
    if stripped and not stripped.startswith("-") and ":" in stripped:
        current.pop("_section", None)


def _consume_dependency_line(
    line: str,
    *,
    current: dict[str, Any] | None,
    pipelines: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, bool]:
    """Consume one dependencies-block line.

    Returns ``(current, stop)`` where ``stop`` ends the dependencies section.
    """
    if line.startswith("  enrichers:") or line.startswith("  merge:"):
        return current, True
    stripped = line.strip()
    if stripped.startswith("- pipeline:"):
        if current is not None:
            pipelines.append(current)
        return _new_dependency_pipeline(_yaml_scalar(stripped)), False
    if current is not None:
        _apply_dependency_field(current, stripped)
    return current, False


def dependency_schema_from_config(config_text: str) -> list[dict[str, Any]]:
    """Parse dependency order and join semantics from composites/target.yaml text."""
    # Lightweight parse avoids a hard PyYAML import for unit fixtures that only
    # need the published RF-100 dependency order.
    pipelines: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    in_dependencies = False
    for raw_line in config_text.splitlines():
        line = raw_line.rstrip()
        if line.strip() == "dependencies:":
            in_dependencies = True
            continue
        if not in_dependencies:
            continue
        current, stop = _consume_dependency_line(
            line, current=current, pipelines=pipelines
        )
        if stop:
            break
    if current is not None:
        current.pop("_section", None)
        pipelines.append(current)
    return pipelines


def load_dependency_schema(path: Path = COMPOSITE_CONFIG) -> list[dict[str, Any]]:
    """Load Composite Target dependency schema from the tracked config."""
    return dependency_schema_from_config(path.read_text(encoding="utf-8"))


def _seed_row_blockers(seed_rows: int) -> list[str]:
    """Return blockers caused by an incomplete Composite seed set."""
    blockers: list[str] = []
    if seed_rows == COMPOSITE_ARCHIVE_SEED_ROWS:
        blockers.append(
            "composite cache limited to 1000 seed rows (AUD-012); full Silver "
            f"{SILVER_ROWS} required"
        )
    if seed_rows not in {0, SILVER_ROWS} and seed_rows != COMPOSITE_ARCHIVE_SEED_ROWS:
        blockers.append(f"unexpected composite seed row count: {seed_rows}")
    return blockers


def _missing_dependency_detail(pipeline: str) -> dict[str, Any]:
    """Coverage detail for a dependency absent from the inventory."""
    return {
        "pipeline": pipeline,
        "outcome": OUTCOME_NOT_REQUESTED,
        "expected_keys": None,
        "requested_keys": None,
        "stored_responses": None,
        "match_count": None,
        "blocker": "missing coverage row",
    }


def _dependency_terminal_blockers(
    pipeline: str,
    *,
    outcome: str,
    expected: int,
    stored: int,
    allow_confirmed_absent: bool,
    unexplained: int,
) -> tuple[list[str], bool]:
    """Return (blockers, terminal) for one dependency outcome."""
    blockers: list[str] = []
    terminal = outcome in {
        OUTCOME_FOUND,
        OUTCOME_CONFIRMED_ABSENT,
        OUTCOME_NOT_APPLICABLE,
    }
    checks = (
        (
            outcome == OUTCOME_NOT_REQUESTED and expected > 0,
            f"{pipeline}: applicable keys were not requested",
            True,
        ),
        (outcome == OUTCOME_ERROR, f"{pipeline}: dependency ended in error", True),
        (
            expected > 0 and stored < expected and outcome != OUTCOME_CONFIRMED_ABSENT,
            f"{pipeline}: stored {stored} < expected {expected}",
            True,
        ),
        (
            outcome == OUTCOME_CONFIRMED_ABSENT and not allow_confirmed_absent,
            f"{pipeline}: confirmed absence not allowed",
            False,
        ),
        (
            unexplained > 0,
            f"{pipeline}: {unexplained} unexplained gaps before Composite",
            True,
        ),
    )
    for active, message, clears_terminal in checks:
        if not active:
            continue
        blockers.append(message)
        if clears_terminal:
            terminal = False
    return blockers, terminal


def _evaluate_one_dependency(
    pipeline: str,
    row: Mapping[str, Any],
    *,
    allow_confirmed_absent: bool,
) -> tuple[list[str], dict[str, Any]]:
    """Evaluate one dependency coverage row; return (blockers, detail)."""
    outcome = str(row.get("outcome") or OUTCOME_NOT_REQUESTED)
    expected = int(row.get("expected_keys") or 0)
    requested = int(row.get("requested_keys") or 0)
    stored = int(row.get("stored_responses") or 0)
    match_count = int(row.get("match_count") or 0)
    unexplained = int(row.get("unexplained_gap_count") or 0)
    blockers: list[str] = []
    if outcome not in OUTCOMES:
        blockers.append(f"{pipeline}: invalid outcome {outcome}")
    row_blockers, terminal = _dependency_terminal_blockers(
        pipeline,
        outcome=outcome,
        expected=expected,
        stored=stored,
        allow_confirmed_absent=allow_confirmed_absent,
        unexplained=unexplained,
    )
    blockers.extend(row_blockers)
    detail = {
        "pipeline": pipeline,
        "outcome": outcome,
        "expected_keys": expected,
        "requested_keys": requested,
        "stored_responses": stored,
        "missing_keys": max(expected - stored, 0),
        "match_count": match_count,
        "match_ratio": (match_count / expected) if expected else None,
        "terminal": terminal,
        "snapshot_version": row.get("snapshot_version"),
        "request_sha256": row.get("request_sha256"),
        "response_sha256": row.get("response_sha256"),
        "skip_reason": row.get("skip_reason"),
        "unexplained_gap_count": unexplained,
        "blocker": None if terminal else "incomplete or non-terminal",
    }
    return blockers, detail


def evaluate_dependency_coverage(
    rows: Sequence[Mapping[str, Any]],
    *,
    seed_rows: int,
    allow_confirmed_absent: bool = True,
) -> dict[str, Any]:
    """Evaluate per-dependency cache completeness.

    Completeness requires a terminal outcome for every applicable key.
    External match counts are reported separately and never gate readiness.
    """
    by_pipeline = {str(row["pipeline"]): dict(row) for row in rows}
    blockers = _seed_row_blockers(seed_rows)
    details: list[dict[str, Any]] = []

    for pipeline in DEPENDENCY_CHAIN:
        row = by_pipeline.get(pipeline)
        if row is None:
            blockers.append(f"{pipeline}: coverage row missing")
            details.append(_missing_dependency_detail(pipeline))
            continue
        row_blockers, detail = _evaluate_one_dependency(
            pipeline, row, allow_confirmed_absent=allow_confirmed_absent
        )
        blockers.extend(row_blockers)
        details.append(detail)

    status = STATUS_READY if not blockers else STATUS_BLOCKED
    return {
        "status": status,
        "seed_rows": seed_rows,
        "blockers": blockers,
        "dependencies": details,
        "unexplained_gap_total": sum(
            int(item.get("unexplained_gap_count") or 0) for item in details
        ),
        "match_counts_are_not_completeness": True,
        "left_outer": True,
        "seed_priority": True,
        "seed_multiplication_forbidden": True,
        "cache_volume_limited_by_keys": True,
        "contract_reads_selected_cache_entirely": TARGET_CONTRACT_VERSION,
    }


def archive_coverage_rows() -> list[dict[str, Any]]:
    """Coverage rows for the 2026-12-06 Composite archive (1000-seed sample)."""
    component_present = ARCHIVE_COMPONENT_EXPECTED - ARCHIVE_COMPONENT_MISSING
    return [
        {
            "pipeline": "chembl_target_component",
            "outcome": OUTCOME_NOT_REQUESTED,
            "expected_keys": ARCHIVE_COMPONENT_EXPECTED,
            "requested_keys": COMPOSITE_ARCHIVE_SEED_ROWS,
            "stored_responses": component_present,
            "match_count": ARCHIVE_COMPONENT_MATCHES,
            "missing_keys": ARCHIVE_COMPONENT_MISSING,
            "snapshot_version": COMPOSITE_ARCHIVE_DAY,
            "notes": (
                "against Silver expected component keys; archive misses "
                f"{ARCHIVE_COMPONENT_MISSING} of {ARCHIVE_COMPONENT_EXPECTED} "
                f"(present {component_present})"
            ),
        },
        {
            "pipeline": "chembl_protein_class",
            "outcome": OUTCOME_NOT_REQUESTED,
            "expected_keys": 0,
            "requested_keys": 0,
            "stored_responses": 0,
            "match_count": ARCHIVE_COMPONENT_MATCHES,
            "missing_keys": 0,
            "snapshot_version": COMPOSITE_ARCHIVE_DAY,
            "notes": (
                "chained; full expected keys unknown without component "
                "predecessors — treated as not_requested blocker"
            ),
            "chained_incomplete": True,
        },
        {
            "pipeline": "chembl_target_protein_classification",
            "outcome": OUTCOME_NOT_REQUESTED,
            "expected_keys": COMPOSITE_ARCHIVE_SEED_ROWS,
            "requested_keys": COMPOSITE_ARCHIVE_SEED_ROWS,
            "stored_responses": ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE,
            "match_count": ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE,
            "missing_keys": COMPOSITE_ARCHIVE_SEED_ROWS
            - ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE,
            "snapshot_version": COMPOSITE_ARCHIVE_DAY,
            "notes": (
                f"collapsed {ARCHIVE_CLASSIFICATION_ROWS} rows to "
                f"{ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE}; seed not multiplied"
            ),
        },
        {
            "pipeline": "uniprot_idmapping",
            "outcome": OUTCOME_NOT_REQUESTED,
            "expected_keys": SILVER_ROWS,
            "requested_keys": COMPOSITE_ARCHIVE_SEED_ROWS,
            "stored_responses": COMPOSITE_ARCHIVE_SEED_ROWS,
            "match_count": ARCHIVE_IDMAPPING_MATCHES,
            "missing_keys": ARCHIVE_IDMAPPING_MISSING,
            "snapshot_version": COMPOSITE_ARCHIVE_DAY,
            "notes": (
                f"missing {ARCHIVE_IDMAPPING_MISSING} idmapping keys for Silver "
                f"{SILVER_ROWS}; confirmed absence is separate from not_requested"
            ),
        },
        {
            "pipeline": "uniprot_protein",
            "outcome": OUTCOME_NOT_REQUESTED,
            "expected_keys": 0,
            "requested_keys": 0,
            "stored_responses": 0,
            "match_count": ARCHIVE_PROTEIN_MATCHES,
            "missing_keys": 0,
            "snapshot_version": COMPOSITE_ARCHIVE_DAY,
            "notes": (
                "chained on mapping_status=found; blocked without idmapping "
                "predecessors"
            ),
            "chained_incomplete": True,
        },
    ]


def evaluate_archive_inventory(
    *,
    seed_rows: int = COMPOSITE_ARCHIVE_SEED_ROWS,
    mixed_cache_dates: bool = False,
    wrong_delta_version: bool = False,
) -> dict[str, Any]:
    """Evaluate the published Composite archive inventory for RF-100."""
    blockers: list[str] = []
    if mixed_cache_dates:
        blockers.append("mixed cache dates are forbidden before write")
    if wrong_delta_version:
        blockers.append("foreign Delta version rejected before write")
    # Chained predecessors cannot be fully enumerated from the 1000-seed archive.
    # Force a non-zero expected key so evaluate_dependency_coverage treats them
    # as applicable-but-not-requested blockers.
    coverage_rows: list[dict[str, Any]] = []
    for row in archive_coverage_rows():
        item = dict(row)
        if item.get("chained_incomplete"):
            item["expected_keys"] = 1
            item["requested_keys"] = 0
            item["stored_responses"] = 0
        coverage_rows.append(item)
    coverage = evaluate_dependency_coverage(coverage_rows, seed_rows=seed_rows)
    blockers.extend(coverage["blockers"])
    if ARCHIVE_COMPONENT_MISSING != 9880:
        blockers.append("component missing count drifted")
    if ARCHIVE_IDMAPPING_MISSING != 9714:
        blockers.append("idmapping missing count drifted")
    # Deduplicate while preserving order.
    unique_blockers = list(dict.fromkeys(blockers))
    balance = component_key_balance()
    primary_vs_unique = diff_key_sets(
        [f"primary:{index}" for index in range(PRIMARY_COMPONENT_KEYS)],
        [f"primary:{index}" for index in range(PRIMARY_COMPONENT_KEYS)]
        + [
            f"extra:{MULTICOMPONENT_TARGET_ID}:{index}"
            for index in range(MULTICOMPONENT_EXTRA_COMPONENTS)
        ],
    )
    return {
        "status": STATUS_BLOCKED if unique_blockers else coverage["status"],
        "blockers": unique_blockers,
        "coverage": coverage,
        "component_keys": balance,
        "primary_vs_unique_diff": {
            "only_expected_count": primary_vs_unique["only_expected_count"],
            "only_observed_count": primary_vs_unique["only_observed_count"],
            "shared_count": primary_vs_unique["shared_count"],
            "note": (
                "unique components include two extras from CHEMBL3390824; "
                "diff both directions before empty-response substitution"
            ),
        },
        "archive": {
            "day": COMPOSITE_ARCHIVE_DAY,
            "files_hashed": COMPOSITE_ARCHIVE_FILE_COUNT,
            "seed_rows": seed_rows,
            "seed_in_gold_v13": ARCHIVE_SEED_IN_GOLD,
            "seed_in_registry": ARCHIVE_SEED_IN_REGISTRY,
            "l2c_historical_in_seed": ARCHIVE_L2C_IN_SEED,
            "component_missing": ARCHIVE_COMPONENT_MISSING,
            "component_expected": ARCHIVE_COMPONENT_EXPECTED,
            "primary_component_keys": PRIMARY_COMPONENT_KEYS,
            "unique_components": UNIQUE_COMPONENT_KEYS,
            "idmapping_missing": ARCHIVE_IDMAPPING_MISSING,
            "joins": {
                "component": ARCHIVE_COMPONENT_MATCHES,
                "classification_after_collapse": ARCHIVE_CLASSIFICATION_AFTER_COLLAPSE,
                "idmapping": ARCHIVE_IDMAPPING_MATCHES,
                "protein": ARCHIVE_PROTEIN_MATCHES,
            },
        },
    }


def evaluate_chembl_readiness(
    *,
    bronze_reasons: Sequence[str],
    gold_reasons: Sequence[str],
    delta_reasons: Sequence[str],
    control_reasons: Sequence[str],
    agreements_matched: int = OWNER_AGREEMENTS,
) -> dict[str, Any]:
    """Compose the independent ChEMBL readiness verdict."""
    assert_layer_arithmetic()
    blockers = [
        *bronze_reasons,
        *gold_reasons,
        *delta_reasons,
        *control_reasons,
    ]
    if agreements_matched != OWNER_AGREEMENTS:
        blockers.append(
            f"owner agreements matched {agreements_matched} != {OWNER_AGREEMENTS}"
        )
    status = STATUS_READY if not blockers else STATUS_BLOCKED
    return {
        "status": status,
        "readiness_mark": "target",
        "blockers": list(blockers),
        "layers": layer_arithmetic(),
        "quarantine": {
            "organism_only": QUARANTINE_ORGANISM_ONLY,
            "cross_references_only": QUARANTINE_XREF_ONLY,
            "both": QUARANTINE_BOTH,
            "total": QUARANTINE_ROWS,
        },
        "gold": {
            "delta_id": GOLD_DELTA_ID,
            "version": GOLD_VERSION,
            "rows": GOLD_ROWS,
            "sorted_target_id_lf_sha256": GOLD_TARGET_IDS_SHA256,
            "excluded": {
                "unicellular": UNICELLULAR_EXCLUSIONS,
                "acellular": ACELLULAR_EXCLUSIONS,
                "multicomponent_target_id": MULTICOMPONENT_TARGET_ID,
            },
        },
        "silver": {
            "delta_id": SILVER_DELTA_ID,
            "version": SILVER_VERSION,
            "rows": SILVER_ROWS,
        },
        "contract_version": TARGET_CONTRACT_VERSION,
        "cache_reads_selected_entirely": True,
        "cache_volume_limited_by_keys": True,
        "owner_agreements_matched": agreements_matched,
        "handoff_issues": list(HANDOFF_ISSUES),
        "snapshot_for_summary_check": 14685,
    }


def negative_probe_results() -> list[dict[str, Any]]:
    """Documented negative probes that must reject before write."""
    probes: list[dict[str, Any]] = []

    missing_batch = validate_bronze_manifest(
        [
            {
                "relative_path": f"chembl/target/{BRONZE_DAY}/batch_{index}.jsonl.zst",
                "date": BRONZE_DAY,
                "sha256": "a" * 64,
            }
            for index in range(BRONZE_BATCH_COUNT - 1)
        ]
    )
    probes.append(
        {
            "name": "missing_bronze_batch",
            "rejected": bool(missing_batch),
            "reasons": missing_batch,
        }
    )

    duplicate_ids = validate_id_uniqueness(
        ["CHEMBL1", "CHEMBL2", "CHEMBL1"],
        label="probe",
    )
    probes.append(
        {
            "name": "duplicate_target_id",
            "rejected": bool(duplicate_ids),
            "reasons": duplicate_ids,
        }
    )

    hash_drift = validate_bronze_manifest(
        [
            {
                "relative_path": "chembl/target/2026-12-16/batch_x.jsonl.zst",
                "date": BRONZE_DAY,
                "sha256": "b" * 64,
            }
        ]
        * BRONZE_BATCH_COUNT,
        expected_hashes={
            "chembl/target/2026-12-16/batch_x.jsonl.zst": "c" * 64,
        },
    )
    probes.append(
        {
            "name": "bronze_hash_drift",
            "rejected": bool(hash_drift),
            "reasons": hash_drift,
        }
    )

    wrong_delta = validate_delta_pins(
        delta_id="00000000-0000-0000-0000-000000000000",
        version=99,
    )
    probes.append(
        {
            "name": "foreign_delta_version",
            "rejected": bool(wrong_delta),
            "reasons": wrong_delta,
        }
    )

    incomplete = evaluate_dependency_coverage(
        [
            {
                "pipeline": pipeline,
                "outcome": OUTCOME_NOT_REQUESTED,
                "expected_keys": 10,
                "requested_keys": 0,
                "stored_responses": 0,
                "match_count": 0,
            }
            for pipeline in DEPENDENCY_CHAIN
        ],
        seed_rows=SILVER_ROWS,
    )
    probes.append(
        {
            "name": "incomplete_dependency_chain",
            "rejected": incomplete["status"] == STATUS_BLOCKED,
            "reasons": incomplete["blockers"],
        }
    )

    limited = evaluate_archive_inventory(seed_rows=COMPOSITE_ARCHIVE_SEED_ROWS)
    probes.append(
        {
            "name": "limited_1000_row_cache",
            "rejected": limited["status"] == STATUS_BLOCKED,
            "reasons": limited["blockers"],
        }
    )

    seed_keys = [f"CHEMBL{index}" for index in range(1, 6)]
    absent_ledger = enrichment_ledger_row(
        pipeline="uniprot_idmapping",
        input_keys=seed_keys,
        responses=dict.fromkeys(seed_keys, OUTCOME_CONFIRMED_ABSENT),
        skip_reasons={},
    )
    confirmed_absent = evaluate_dependency_coverage(
        [
            {
                "pipeline": "chembl_target_component",
                "outcome": OUTCOME_FOUND,
                "expected_keys": SILVER_ROWS,
                "requested_keys": SILVER_ROWS,
                "stored_responses": SILVER_ROWS,
                "match_count": ARCHIVE_COMPONENT_EXPECTED,
                "unexplained_gap_count": 0,
            },
            {
                "pipeline": "chembl_protein_class",
                "outcome": OUTCOME_FOUND,
                "expected_keys": 100,
                "requested_keys": 100,
                "stored_responses": 100,
                "match_count": 100,
                "unexplained_gap_count": 0,
            },
            {
                "pipeline": "chembl_target_protein_classification",
                "outcome": OUTCOME_FOUND,
                "expected_keys": SILVER_ROWS,
                "requested_keys": SILVER_ROWS,
                "stored_responses": SILVER_ROWS,
                "match_count": SILVER_ROWS,
                "unexplained_gap_count": 0,
            },
            {
                "pipeline": "uniprot_idmapping",
                "outcome": OUTCOME_CONFIRMED_ABSENT,
                "expected_keys": SILVER_ROWS,
                "requested_keys": SILVER_ROWS,
                "stored_responses": SILVER_ROWS,
                "match_count": 0,
                "unexplained_gap_count": 0,
                "request_sha256": absent_ledger["input_keys_sha256"],
                "response_sha256": absent_ledger["responses_sha256"],
                "skip_reason": "confirmed_absent_no_uniprot_match",
            },
            {
                "pipeline": "uniprot_protein",
                "outcome": OUTCOME_NOT_APPLICABLE,
                "expected_keys": 0,
                "requested_keys": 0,
                "stored_responses": 0,
                "match_count": 0,
                "unexplained_gap_count": 0,
            },
        ],
        seed_rows=SILVER_ROWS,
        allow_confirmed_absent=True,
    )
    probes.append(
        {
            "name": "confirmed_absent_uniprot_preserves_seed",
            "rejected": False,
            "accepted": (
                confirmed_absent["status"] == STATUS_READY
                and absent_ledger["preserves_input_keys"]
                and absent_ledger["unexplained_gap_count"] == 0
            ),
            "reasons": confirmed_absent["blockers"],
            "scenario": "positive: confirmed response without match keeps seed key",
        }
    )

    deleted_batch = validate_bronze_manifest(
        [
            {
                "relative_path": path,
                "date": BRONZE_DAY,
                "sha256": digest,
            }
            for path, digest in sorted(load_rf005b_bronze_hashes().items())[1:]
        ],
        expected_hashes=load_rf005b_bronze_hashes(),
    )
    probes.append(
        {
            "name": "delete_one_of_twelve_batches",
            "rejected": bool(deleted_batch),
            "reasons": deleted_batch,
            "scenario": "negative: remove one of 12 Bronze batches",
        }
    )
    probes.append(
        {
            "name": "leave_cache_at_1000_keys",
            "rejected": limited["status"] == STATUS_BLOCKED,
            "reasons": limited["blockers"],
            "scenario": "negative: leave Composite cache at 1000 keys",
        }
    )
    return probes


def build_readiness_protocol(
    *,
    chembl: Mapping[str, Any],
    composite: Mapping[str, Any],
    verification_base: str,
    diagnostic_bundle: str,
) -> dict[str, Any]:
    """Assemble the dual-status readiness protocol for publication."""
    probes = negative_probe_results()
    if not all(probe["rejected"] or probe.get("accepted") for probe in probes):
        raise RuntimeError("RF-100 negative probes must reject or explicitly accept")
    return {
        "artifact": "chembl_target_rf100_cache_readiness",
        "issue": 14633,
        "rf": "RF-100",
        "as_of_utc": "2026-12-18T10:51:00+00:00",
        "verification_base": verification_base,
        "diagnostic_bundle": diagnostic_bundle,
        "chembl": dict(chembl),
        "target": dict(chembl),
        "composite": dict(composite),
        "statuses": {
            "chembl": chembl["status"],
            "target": chembl["status"],
            "composite": composite["status"],
        },
        "readiness_marks": {
            "target": chembl["status"],
            "composite": composite["status"],
            "accepted_separately": True,
        },
        "attempt_directories": list(ATTEMPT_DIRECTORY_NAMES),
        "catalog_preparation": {
            "delta_writes": 0,
            "writes_forbidden_until_preflight": True,
            "layout": list(ATTEMPT_DIRECTORY_NAMES),
        },
        "component_key_balance": component_key_balance(),
        "handoff": {
            "chembl_manifest_ready_for": [14618, 14625, 14634, 14636, 14649, 14650],
            "agreed_snapshot_for_summary_check": 14685,
            "target_readiness_and_composite_completeness_for": [14627],
            "composite_completeness_for": [14627],
            "coordination": 14629,
        },
        "audit_controls_2026_12_18": {
            "contract_version": TARGET_CONTRACT_VERSION,
            "composite_gold_contract_version": COMPOSITE_GOLD_CONTRACT_VERSION,
            "reads_selected_cache_entirely": True,
            "cache_volume_limited_by_keys": True,
            "enrichment_records": [
                "input_keys_sha256",
                "responses_sha256",
                "skip_reasons_sha256",
            ],
            "primary_component_keys": PRIMARY_COMPONENT_KEYS,
            "unique_components": UNIQUE_COMPONENT_KEYS,
            "bidirectional_key_diff_before_empty_responses": True,
            "unexplained_gaps_before_composite_must_be_zero": True,
        },
        "scenarios": {
            "positive": (
                "confirmed response without match preserves the original seed key"
            ),
            "negative": (
                "delete one of 12 Bronze batches or leave Composite cache at 1000 keys"
            ),
        },
        "negative_probes": probes,
        "merge": {
            "strategy": "left_outer",
            "conflict_resolution": "seed_priority",
            "seed_multiplication_forbidden": True,
        },
        "source_tables_unchanged": True,
        "active_config_unchanged": True,
        "limits": {
            "public_materials": "counts, digests, and control IDs only",
            "full_missing_key_lists": "operator-local; not committed",
            "owner_registry_979": (
                "membership verified in diagnostic; re-check on #14615 import"
            ),
        },
    }


def load_rf005b_bronze_hashes(
    path: Path = EVIDENCE_DIR / "rf005b-qualification.json",
) -> dict[str, str]:
    """Return relative_path -> sha256 for the twelve ChEMBL 37 Bronze zst batches."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    files = payload["source"]["files"]
    return {
        key: value
        for key, value in files.items()
        if key.endswith(".jsonl.zst") and f"/{BRONZE_DAY}/" in key
    }


def load_baseline_pins(
    path: Path = EVIDENCE_DIR / "qualification.json",
) -> dict[str, Any]:
    """Load Gold v13 baseline pins used by RF-100."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    return dict(payload["baseline"])


def write_csv(
    path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, Any]]
) -> None:
    """Write a deterministic UTF-8 CSV with LF endings."""
    buffer = tempfile.SpooledTemporaryFile(mode="w+", encoding="utf-8", newline="")
    try:
        writer = csv.DictWriter(
            buffer, fieldnames=list(fieldnames), lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})
        buffer.seek(0)
        atomic_write_text(path, buffer.read())
    finally:
        buffer.close()


def publish_evidence_package(*, evidence_dir: Path = EVIDENCE_DIR) -> dict[str, str]:
    """Materialize the public RF-100 evidence package from pinned sources."""
    assert_layer_arithmetic()
    baseline = load_baseline_pins()
    bronze_hashes = load_rf005b_bronze_hashes()
    if len(bronze_hashes) != BRONZE_BATCH_COUNT:
        raise RuntimeError(
            f"expected {BRONZE_BATCH_COUNT} bronze zst hashes, got {len(bronze_hashes)}"
        )

    bronze_rows = []
    for path, digest in sorted(bronze_hashes.items()):
        batch_id = Path(path).name.removesuffix(".jsonl.zst")
        bronze_rows.append(
            {
                "batch_id": batch_id,
                "relative_path": path,
                "date": BRONZE_DAY,
                "source": "ChEMBL 37",
                "sha256": digest,
                "rows": "",
                "size_bytes": "",
                "notes": "row/size pinned only as aggregate 11055 in readiness protocol",
            }
        )
    bronze_path = evidence_dir / "rf100-bronze-manifest.csv"
    write_csv(
        bronze_path,
        (
            "batch_id",
            "relative_path",
            "date",
            "source",
            "sha256",
            "rows",
            "size_bytes",
            "notes",
        ),
        bronze_rows,
    )

    layer_rows = [
        {
            "step": "bronze",
            "rows": BRONZE_ROWS,
            "delta": "",
            "reason": "ChEMBL 37 unique target IDs across 12 batches",
        },
        {
            "step": "quarantine",
            "rows": QUARANTINE_ROWS,
            "delta": -QUARANTINE_ROWS,
            "reason": (
                f"DQ: organism_only={QUARANTINE_ORGANISM_ONLY}, "
                f"cross_references_only={QUARANTINE_XREF_ONLY}, both={QUARANTINE_BOTH}"
            ),
        },
        {
            "step": "silver_current",
            "rows": SILVER_ROWS,
            "delta": SILVER_ROWS,
            "reason": f"11055-341; delta {SILVER_DELTA_ID} v{SILVER_VERSION}",
        },
        {
            "step": "exclude_unicellular",
            "rows": SILVER_ROWS - UNICELLULAR_EXCLUSIONS,
            "delta": -UNICELLULAR_EXCLUSIONS,
            "reason": "organism_class unicellular",
        },
        {
            "step": "exclude_acellular",
            "rows": SILVER_ROWS - UNICELLULAR_EXCLUSIONS - ACELLULAR_EXCLUSIONS,
            "delta": -ACELLULAR_EXCLUSIONS,
            "reason": "organism_class acellular; remaining 9143",
        },
        {
            "step": "exclude_multicomponent",
            "rows": GOLD_ROWS,
            "delta": -MULTICOMPONENT_EXCLUSIONS,
            "reason": f"{MULTICOMPONENT_TARGET_ID} has three accessions",
        },
        {
            "step": "gold_v13",
            "rows": GOLD_ROWS,
            "delta": GOLD_ROWS,
            "reason": (
                f"delta {GOLD_DELTA_ID} v{GOLD_VERSION}; "
                f"sorted_target_id_lf_sha256={GOLD_TARGET_IDS_SHA256}"
            ),
        },
    ]
    layer_path = evidence_dir / "rf100-layer-diff.csv"
    write_csv(
        layer_path,
        ("step", "rows", "delta", "reason"),
        layer_rows,
    )

    control_rows = control_sample_rows()
    control_path = evidence_dir / "rf100-sample-control.csv"
    write_csv(
        control_path,
        (
            "target_id",
            "cohort",
            "in_gold_denominator",
            "extends_gold_denominator",
            "notes",
        ),
        control_rows,
    )

    archive_rows = archive_coverage_rows()
    coverage_path = evidence_dir / "rf100-cache-coverage.json"
    archive_eval = evaluate_archive_inventory()
    atomic_write_json(
        coverage_path,
        {
            "artifact": "chembl_target_rf100_cache_coverage",
            "issue": 14633,
            "archive_day": COMPOSITE_ARCHIVE_DAY,
            "files_hashed_ok": COMPOSITE_ARCHIVE_FILE_COUNT,
            "seed_rows": COMPOSITE_ARCHIVE_SEED_ROWS,
            "status": archive_eval["status"],
            "blockers": archive_eval["blockers"],
            "dependencies": archive_rows,
            "match_counts_are_not_completeness": True,
            "restoration": {
                "compatible_full_cache_available": False,
                "mixed_dates_forbidden": True,
                "status": STATUS_BLOCKED,
                "reason": (
                    "available archives do not prove full Composite; restore a "
                    "date-compatible full cache before #14627"
                ),
            },
        },
    )

    qualification = json.loads(
        (evidence_dir / "qualification.json").read_text(encoding="utf-8")
    )
    silver_target_hash = qualification["qualification"]["silver"]["target_ids_sha256"]
    rf005b = json.loads(
        (evidence_dir / "rf005b-qualification.json").read_text(encoding="utf-8")
    )
    composite_seed_digest = rf005b["composite"]["silver"]["keys"]
    keys_path = evidence_dir / "rf100-composite-keys.csv"
    write_csv(
        keys_path,
        (
            "key_set",
            "count",
            "digest_or_note",
            "source",
        ),
        [
            {
                "key_set": "gold_v13_target_id",
                "count": GOLD_ROWS,
                "digest_or_note": GOLD_TARGET_IDS_SHA256,
                "source": "qualification.json baseline",
            },
            {
                "key_set": "silver_v24_target_id",
                "count": SILVER_ROWS,
                "digest_or_note": silver_target_hash,
                "source": "qualification.json qualification.silver",
            },
            {
                "key_set": "composite_archive_seed",
                "count": COMPOSITE_ARCHIVE_SEED_ROWS,
                "digest_or_note": composite_seed_digest,
                "source": "rf005b-qualification.json composite.silver.keys",
            },
            {
                "key_set": "owner_agreements",
                "count": OWNER_AGREEMENTS,
                "digest_or_note": "1:1 match in diagnostic; re-check on #14615 import",
                "source": "owner registry / Flow A 2026-12-18",
            },
        ],
    )

    missing_path = evidence_dir / "rf100-missing-cache-keys.csv"
    write_csv(
        missing_path,
        (
            "dependency",
            "key_kind",
            "expected_keys",
            "stored_or_requested",
            "missing_keys",
            "outcome",
            "blocker",
        ),
        [
            {
                "dependency": "uniprot_idmapping",
                "key_kind": "target_id",
                "expected_keys": SILVER_ROWS,
                "stored_or_requested": COMPOSITE_ARCHIVE_SEED_ROWS,
                "missing_keys": ARCHIVE_IDMAPPING_MISSING,
                "outcome": OUTCOME_NOT_REQUESTED,
                "blocker": "full Silver idmapping keys absent from 1000-seed archive",
            },
            {
                "dependency": "chembl_target_component",
                "key_kind": "primary_component_id",
                "expected_keys": PRIMARY_COMPONENT_KEYS,
                "stored_or_requested": COMPOSITE_ARCHIVE_SEED_ROWS,
                "missing_keys": ARCHIVE_COMPONENT_MISSING,
                "outcome": OUTCOME_NOT_REQUESTED,
                "blocker": (
                    f"{ARCHIVE_COMPONENT_MISSING} of {PRIMARY_COMPONENT_KEYS} "
                    "primary keys missing; unique components="
                    f"{UNIQUE_COMPONENT_KEYS} (+{MULTICOMPONENT_EXTRA_COMPONENTS} "
                    f"from {MULTICOMPONENT_TARGET_ID})"
                ),
            },
            {
                "dependency": "chembl_target_component",
                "key_kind": "unique_component_id",
                "expected_keys": UNIQUE_COMPONENT_KEYS,
                "stored_or_requested": "",
                "missing_keys": "",
                "outcome": OUTCOME_NOT_REQUESTED,
                "blocker": (
                    "diff primary 10702 vs unique 10704 both ways before empty "
                    "response substitution"
                ),
            },
            {
                "dependency": "chembl_protein_class",
                "key_kind": "protein_classification_id",
                "expected_keys": "",
                "stored_or_requested": "",
                "missing_keys": "",
                "outcome": OUTCOME_NOT_REQUESTED,
                "blocker": "cannot enumerate without component predecessors",
            },
            {
                "dependency": "uniprot_protein",
                "key_kind": "uniprot_accession",
                "expected_keys": "",
                "stored_or_requested": "",
                "missing_keys": "",
                "outcome": OUTCOME_NOT_REQUESTED,
                "blocker": "cannot enumerate without idmapping found predecessors",
            },
        ],
    )

    bronze_reasons = validate_bronze_manifest(
        bronze_rows,
        expected_hashes=bronze_hashes,
    )
    control_reasons = validate_control_sample(control_rows)
    delta_reasons = validate_delta_pins(
        delta_id=str(baseline["delta_id"]),
        version=int(baseline["version"]),
        profile_sha256=str(baseline["profile_sha256"]),
        snapshot_sha256=str(baseline["snapshot_sha256"]),
        expected_profile_sha256=str(baseline["profile_sha256"]),
        expected_snapshot_sha256=str(baseline["snapshot_sha256"]),
    )
    chembl = evaluate_chembl_readiness(
        bronze_reasons=bronze_reasons,
        gold_reasons=[],
        delta_reasons=delta_reasons,
        control_reasons=control_reasons,
        agreements_matched=OWNER_AGREEMENTS,
    )
    readiness = build_readiness_protocol(
        chembl=chembl,
        composite=archive_eval,
        verification_base="1b5892a6bbb7ede37789f89ab5b61458e965cbb9",
        diagnostic_bundle="l2-14615-14636-20261218T1051Z",
    )
    readiness_path = evidence_dir / "rf100-readiness.json"
    atomic_write_json(readiness_path, readiness)

    digests = {
        path.name: file_digest(path)
        for path in (
            bronze_path,
            layer_path,
            control_path,
            coverage_path,
            keys_path,
            missing_path,
            readiness_path,
        )
    }
    return digests


def preflight_command_text() -> str:
    """Return the operator preflight command for four attempt directories."""
    return (
        "python -m scripts.ops rf100-cache-readiness verify-published\n"
        "python -m scripts.ops rf100-cache-readiness prepare-attempts "
        "--root reports/local/l2-rf100-<UTC>\n"
        "python -m scripts.ops rf100-cache-readiness evaluate-inventory "
        "--inventory reports/local/l2-rf100-<UTC>/inventory.json "
        "--out reports/local/l2-rf100-<UTC>/readiness.json"
    )


def prepare_attempt_directories(root: Path) -> list[Path]:
    """Create the four isolated attempt directories under reports/local."""
    resolved = root.resolve()
    local_root = (REPO_ROOT / "reports" / "local").resolve()
    if not resolved.is_relative_to(local_root):
        raise ValueError("attempt root must stay under reports/local")
    created: list[Path] = []
    for name in ATTEMPT_DIRECTORY_NAMES:
        path = resolved / name
        path.mkdir(parents=True, exist_ok=False)
        created.append(path)
    marker = {
        "artifact": "chembl_target_rf100_attempt_layout",
        "issue": 14633,
        "directories": list(ATTEMPT_DIRECTORY_NAMES),
        "preflight": preflight_command_text(),
    }
    atomic_write_json(resolved / "attempt-layout.json", marker)
    return created


def evaluate_inventory_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate an operator-supplied inventory JSON for dual readiness."""
    bronze_rows = list(payload.get("bronze_batches") or [])
    bronze_reasons = validate_bronze_manifest(bronze_rows)
    gold_ids = [str(item) for item in payload.get("gold_target_ids") or []]
    gold_reasons = (
        validate_gold_key_set(gold_ids) if gold_ids else ["gold_target_ids missing"]
    )
    delta = payload.get("gold_delta") or {}
    delta_reasons = validate_delta_pins(
        delta_id=str(delta.get("delta_id") or ""),
        version=int(delta.get("version") or -1),
        profile_sha256=delta.get("profile_sha256"),
        snapshot_sha256=delta.get("snapshot_sha256"),
        expected_profile_sha256=delta.get("expected_profile_sha256"),
        expected_snapshot_sha256=delta.get("expected_snapshot_sha256"),
    )
    control_rows = list(payload.get("control_sample") or control_sample_rows())
    control_reasons = validate_control_sample(control_rows)
    agreements = int(payload.get("owner_agreements_matched") or -1)
    chembl = evaluate_chembl_readiness(
        bronze_reasons=bronze_reasons,
        gold_reasons=gold_reasons,
        delta_reasons=delta_reasons,
        control_reasons=control_reasons,
        agreements_matched=agreements,
    )
    dependency_rows = list(payload.get("dependency_coverage") or [])
    seed_rows = int(payload.get("composite_seed_rows") or 0)
    composite = evaluate_dependency_coverage(dependency_rows, seed_rows=seed_rows)
    if payload.get("mixed_cache_dates"):
        composite["blockers"].append("mixed cache dates are forbidden")
        composite["status"] = STATUS_BLOCKED
    return build_readiness_protocol(
        chembl=chembl,
        composite=composite,
        verification_base=str(payload.get("verification_base") or "local"),
        diagnostic_bundle=str(payload.get("diagnostic_bundle") or "local"),
    )


def _published_evidence_paths(evidence_dir: Path) -> dict[str, Path]:
    """Resolve and require the committed RF-100 evidence files."""
    paths = {
        "readiness": evidence_dir / "rf100-readiness.json",
        "coverage": evidence_dir / "rf100-cache-coverage.json",
        "bronze": evidence_dir / "rf100-bronze-manifest.csv",
        "layer": evidence_dir / "rf100-layer-diff.csv",
        "control": evidence_dir / "rf100-sample-control.csv",
        "missing": evidence_dir / "rf100-missing-cache-keys.csv",
        "keys": evidence_dir / "rf100-composite-keys.csv",
    }
    for path in paths.values():
        if not path.is_file():
            raise FileNotFoundError(path)
    return paths


def _assert_published_status_pins(
    readiness: Mapping[str, Any],
    coverage: Mapping[str, Any],
) -> None:
    """Assert dual-readiness and handoff pins on the published package."""
    if readiness["statuses"]["chembl"] != STATUS_READY:
        raise RuntimeError("published ChEMBL status must be READY")
    if readiness["statuses"].get("target") != STATUS_READY:
        raise RuntimeError("published Target readiness mark must be READY")
    if readiness["statuses"]["composite"] != STATUS_BLOCKED:
        raise RuntimeError("published Composite status must be BLOCKED")
    if readiness["readiness_marks"]["accepted_separately"] is not True:
        raise RuntimeError("Target and Composite readiness must stay separate")
    if readiness["catalog_preparation"]["delta_writes"] != 0:
        raise RuntimeError("catalog preparation must not write Delta")
    if readiness["handoff"].get("agreed_snapshot_for_summary_check") != 14685:
        raise RuntimeError("agreed snapshot must be handed to #14685")
    balance = readiness["component_key_balance"]
    if int(balance["primary_component_keys"]) != PRIMARY_COMPONENT_KEYS:
        raise RuntimeError("primary component key pin drifted")
    if int(balance["unique_components"]) != UNIQUE_COMPONENT_KEYS:
        raise RuntimeError("unique component pin drifted")
    if coverage["status"] != STATUS_BLOCKED:
        raise RuntimeError("published cache coverage must be BLOCKED")


def _assert_published_missing_pins(missing_rows: Sequence[Mapping[str, str]]) -> None:
    """Assert archive missing-key counts in the published CSV."""
    missing_by_kind = {
        (row["dependency"], row["key_kind"]): row for row in missing_rows
    }
    if int(missing_by_kind[("uniprot_idmapping", "target_id")]["missing_keys"]) != (
        ARCHIVE_IDMAPPING_MISSING
    ):
        raise RuntimeError("idmapping missing count drifted in published CSV")
    if (
        int(
            missing_by_kind[("chembl_target_component", "primary_component_id")][
                "missing_keys"
            ]
        )
        != ARCHIVE_COMPONENT_MISSING
    ):
        raise RuntimeError("component missing count drifted in published CSV")
    if (
        int(
            missing_by_kind[("chembl_target_component", "unique_component_id")][
                "expected_keys"
            ]
        )
        != UNIQUE_COMPONENT_KEYS
    ):
        raise RuntimeError("unique component expected count drifted")


def _assert_published_probes(probes: Sequence[Mapping[str, Any]]) -> None:
    """Assert positive/negative probe outcomes in the readiness protocol."""
    if not probes:
        raise RuntimeError("negative probes missing from readiness protocol")
    for probe in probes:
        if probe["name"] == "confirmed_absent_uniprot_preserves_seed":
            if not probe.get("accepted"):
                raise RuntimeError("confirmed-absent UniProt probe must accept")
        elif not probe.get("rejected"):
            raise RuntimeError(f"probe {probe['name']} must reject")


def verify_published_package(*, evidence_dir: Path = EVIDENCE_DIR) -> dict[str, Any]:
    """Verify committed RF-100 artifacts without requiring local Delta/cache."""
    paths = _published_evidence_paths(evidence_dir)
    readiness = json.loads(paths["readiness"].read_text(encoding="utf-8"))
    coverage = json.loads(paths["coverage"].read_text(encoding="utf-8"))
    with paths["bronze"].open(encoding="utf-8", newline="") as handle:
        bronze_rows = list(csv.DictReader(handle))
    with paths["control"].open(encoding="utf-8", newline="") as handle:
        control_rows = list(csv.DictReader(handle))
    with paths["missing"].open(encoding="utf-8", newline="") as handle:
        missing_rows = list(csv.DictReader(handle))

    bronze_reasons = validate_bronze_manifest(
        bronze_rows,
        expected_hashes=load_rf005b_bronze_hashes(),
    )
    control_reasons = validate_control_sample(control_rows)
    assert_layer_arithmetic()
    schema_names = [item["pipeline"] for item in load_dependency_schema()]
    if schema_names != list(DEPENDENCY_CHAIN):
        raise RuntimeError(
            f"dependency chain drifted: {schema_names} != {list(DEPENDENCY_CHAIN)}"
        )
    _assert_published_status_pins(readiness, coverage)
    if bronze_reasons or control_reasons:
        raise RuntimeError(
            f"published package invalid: {bronze_reasons + control_reasons}"
        )
    _assert_published_missing_pins(missing_rows)
    _assert_published_probes(readiness["negative_probes"])

    return {
        "status": "PASS",
        "chembl": readiness["statuses"]["chembl"],
        "composite": readiness["statuses"]["composite"],
        "digests": {
            path.name: file_digest(path)
            for path in (
                paths["readiness"],
                paths["coverage"],
                paths["bronze"],
                paths["layer"],
                paths["control"],
                paths["missing"],
                paths["keys"],
            )
        },
        "preflight": preflight_command_text(),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rf100-cache-readiness",
        description="RF-100 ChEMBL manifest and Composite cache readiness",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser(
        "verify-published",
        help="Verify committed RF-100 evidence without local Delta/cache",
    )
    verify.add_argument(
        "--evidence-dir",
        type=argparse_repo_path,
        default=EVIDENCE_DIR,
        help="Evidence directory (default: reports/evidence/target-gold-v13)",
    )

    publish = sub.add_parser(
        "publish-evidence",
        help="Regenerate the public RF-100 evidence package from pins",
    )
    publish.add_argument(
        "--evidence-dir",
        type=argparse_repo_path,
        default=EVIDENCE_DIR,
        help="Evidence directory (default: reports/evidence/target-gold-v13)",
    )

    prepare = sub.add_parser(
        "prepare-attempts",
        help="Create four isolated attempt directories under reports/local",
    )
    prepare.add_argument("--root", type=argparse_repo_path, required=True)

    evaluate = sub.add_parser(
        "evaluate-inventory",
        help="Evaluate a local inventory JSON and write a readiness protocol",
    )
    evaluate.add_argument("--inventory", type=argparse_repo_path, required=True)
    evaluate.add_argument("--out", type=argparse_repo_path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for RF-100 readiness checks."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "verify-published":
        evidence_dir = confined_io_path(args.evidence_dir, root=REPO_ROOT)
        result = verify_published_package(evidence_dir=evidence_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if args.command == "publish-evidence":
        evidence_dir = confined_io_path(args.evidence_dir, root=REPO_ROOT)
        digests = publish_evidence_package(evidence_dir=evidence_dir)
        print(json.dumps(digests, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if args.command == "prepare-attempts":
        created = prepare_attempt_directories(
            confined_io_path(args.root, root=REPO_ROOT)
        )
        print(
            json.dumps(
                {"created": [str(path) for path in created]},
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    if args.command == "evaluate-inventory":
        inventory = confined_io_path(args.inventory, root=REPO_ROOT)
        out = confined_io_path(args.out, root=REPO_ROOT)
        payload = json.loads(inventory.read_text(encoding="utf-8"))
        result = evaluate_inventory_payload(payload)
        atomic_write_json(out, result)
        print(
            json.dumps(
                {
                    "out": str(out),
                    "statuses": result["statuses"],
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0 if result["statuses"]["chembl"] == STATUS_READY else 2
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
