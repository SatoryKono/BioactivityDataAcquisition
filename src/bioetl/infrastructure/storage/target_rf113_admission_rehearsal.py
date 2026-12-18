"""RF-113 dual write-admission matrix and first-failure four-table verdict (#14628)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_models import LoadedIupharProfile
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
    validate_target_write_admission,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_baseline import (
    capture_baseline,
    readback_matches_baseline,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    FreshRootBaseline,
    ReleasePins,
)

PipelineName = Literal["chembl_target", "composite_target"]
Verdict = Literal["GO", "NO-GO"]

_CHEMBL_TARGET_TABLE = "chembl.target"
_COMPOSITE_TARGET_TABLE = "composite/target"
_COMPOSITE_DESTINATIONS = (_COMPOSITE_TARGET_TABLE, _COMPOSITE_TARGET_TABLE)
_CHEMBL_DESTINATIONS = (_CHEMBL_TARGET_TABLE, _CHEMBL_TARGET_TABLE)


@dataclass(frozen=True, slots=True)
class AdmissionProbe:
    """One independent admission probe for a Target write pipeline."""

    pipeline: PipelineName
    admitted: bool
    error: str | None


@dataclass(frozen=True, slots=True)
class DualAdmissionMatrix:
    """Independent chembl_target and composite_target admission outcomes."""

    profile_sha256: str
    acceptance_sha256: str
    snapshot_manifest_sha256: str
    release_pins: ReleasePins
    chembl_target: AdmissionProbe
    composite_target: AdmissionProbe
    laboratory_verdict: Verdict
    production_cutover: Literal["NOT_ENABLED"]


def _probe(
    *,
    pipeline: PipelineName,
    config_root: Path,
    admission_path: Path,
    profile: LoadedIupharProfile,
    composite: tuple[str, str] | None,
    composite_contract: str | None,
) -> AdmissionProbe:
    config = load_pipeline_config_uncached("chembl_target", configs_root=config_root)
    try:
        validate_target_write_admission(
            config,
            profile,
            path=admission_path,
            composite=composite,
            composite_contract=composite_contract,
        )
    except ValueError as exc:
        return AdmissionProbe(pipeline, False, str(exc))
    return AdmissionProbe(pipeline, True, None)


def _release_pins_from_profile(
    profile: LoadedIupharProfile, *, table_contract: str, composite_contract: str
) -> ReleasePins:
    acceptance = profile.acceptance_sha256
    if not isinstance(acceptance, str) or not acceptance:
        raise ValueError("RF-113 requires a verified IUPHAR profile receipt")
    registry = profile.reference_pins.get("gold_family_approvals")
    if not isinstance(registry, str) or not registry:
        raise ValueError("RF-113 requires gold_family_approvals registry pin")
    return {
        "profile_sha256": profile.profile_sha256,
        "acceptance_sha256": acceptance,
        "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
        "rules_version": profile.rules_version,
        "matching_policy_version": profile.matching_policy_version,
        "classification_schema_version": profile.classification_schema_version,
        "normalization_version": profile.normalization_version,
        "gold_family_approvals_sha256": registry,
        "table_contract": table_contract,
        "composite_contract": composite_contract,
    }


def evaluate_dual_write_admission(
    *,
    config_root: Path,
    admission_path: Path,
    profile_path: Path,
    profile_sha256: str,
) -> DualAdmissionMatrix:
    """Run require_acceptance=True and both write admissions independently."""
    profile = load_profile(profile_path, profile_sha256, require_acceptance=True)
    pins = _release_pins_from_profile(
        profile, table_contract="3.7.0", composite_contract="1.7.0"
    )
    chembl = _probe(
        pipeline="chembl_target",
        config_root=config_root,
        admission_path=admission_path,
        profile=profile,
        composite=None,
        composite_contract=None,
    )
    composite = _probe(
        pipeline="composite_target",
        config_root=config_root,
        admission_path=admission_path,
        profile=profile,
        composite=_COMPOSITE_DESTINATIONS,
        composite_contract="1.7.0",
    )
    laboratory: Verdict = "GO" if chembl.admitted and composite.admitted else "NO-GO"
    return DualAdmissionMatrix(
        profile_sha256=pins["profile_sha256"],
        acceptance_sha256=pins["acceptance_sha256"],
        snapshot_manifest_sha256=pins["snapshot_manifest_sha256"],
        release_pins=pins,
        chembl_target=chembl,
        composite_target=composite,
        laboratory_verdict=laboratory,
        production_cutover="NOT_ENABLED",
    )


def evaluate_dual_write_admission_negatives(
    *,
    config_root: Path,
    admission_path: Path,
    profile_path: Path,
    profile_sha256: str,
) -> dict[str, AdmissionProbe]:
    """Prove foreign destination or contract never admits either pipeline."""
    profile = load_profile(profile_path, profile_sha256, require_acceptance=True)
    return {
        "chembl_destinations_on_composite_call": _probe(
            pipeline="composite_target",
            config_root=config_root,
            admission_path=admission_path,
            profile=profile,
            composite=_CHEMBL_DESTINATIONS,
            composite_contract="1.7.0",
        ),
        "swapped_composite_pair": _probe(
            pipeline="composite_target",
            config_root=config_root,
            admission_path=admission_path,
            profile=profile,
            composite=(_COMPOSITE_TARGET_TABLE, _CHEMBL_TARGET_TABLE),
            composite_contract="1.7.0",
        ),
        "wrong_composite_contract": _probe(
            pipeline="composite_target",
            config_root=config_root,
            admission_path=admission_path,
            profile=profile,
            composite=_COMPOSITE_DESTINATIONS,
            composite_contract="2.0.0",
        ),
    }


def first_failure_four_table_verdict(
    *,
    silver_path: Path,
    gold_path: Path,
    chembl_pair_complete: bool,
) -> dict[str, object]:
    """Apply #14024 first-failure rule inside the RF-113 four-table check."""
    if not chembl_pair_complete:
        return {
            "rule": "issue-14024-first-failure",
            "verdict": "NO-GO",
            "reason": "four-table check requires both chembl Silver/Gold destinations",
        }
    gold_ready = gold_path.exists() and any(gold_path.iterdir())
    silver_ready = silver_path.exists() and any(silver_path.iterdir())
    if silver_ready and not gold_ready:
        return {
            "rule": "issue-14024-first-failure",
            "verdict": "NO-GO",
            "reason": (
                "no confirmed prior Silver/Gold pair; preserve the original root "
                "and retry from a new isolated root"
            ),
            "composite_silver": str(silver_path.resolve()),
            "composite_gold": str(gold_path.resolve()),
        }
    if not silver_ready:
        return {
            "rule": "issue-14024-first-failure",
            "verdict": "NO-GO",
            "reason": "Composite target Silver destination is missing; nothing to roll back",
            "composite_silver": str(silver_path.resolve()),
            "composite_gold": str(gold_path.resolve()),
        }
    return {
        "rule": "issue-14024-first-failure",
        "verdict": "GO",
        "reason": "both Composite destinations exist for pair-recovery planning",
        "composite_silver": str(silver_path.resolve()),
        "composite_gold": str(gold_path.resolve()),
    }


def capture_and_compare_readback(
    *,
    release_id: str,
    config_root: Path,
    data_root: Path,
    expected: FreshRootBaseline,
    candidate: bool = False,
) -> FreshRootBaseline:
    """Re-capture a baseline and require RF-113 four-table readback equality."""
    current = capture_baseline(
        release_id=release_id,
        config_root=config_root,
        data_root=data_root,
        candidate=candidate,
    )
    readback_matches_baseline(expected, current)
    return current


def matrix_document(matrix: DualAdmissionMatrix) -> dict[str, object]:
    """Serialize the dual-admission matrix for evidence packs."""
    return {
        "artifact": "bioetl_rf113_dual_admission_matrix_v1",
        "schema_version": 1,
        "profile_sha256": matrix.profile_sha256,
        "acceptance_sha256": matrix.acceptance_sha256,
        "snapshot_manifest_sha256": matrix.snapshot_manifest_sha256,
        "release_pins": dict(matrix.release_pins),
        "chembl_target": {
            "admitted": matrix.chembl_target.admitted,
            "error": matrix.chembl_target.error,
        },
        "composite_target": {
            "admitted": matrix.composite_target.admitted,
            "error": matrix.composite_target.error,
        },
        "laboratory_verdict": matrix.laboratory_verdict,
        "production_cutover": matrix.production_cutover,
    }


def load_operational_admission(path: Path) -> Mapping[str, object]:
    document: object = json.loads(path.read_bytes())
    if not isinstance(document, dict):
        raise ValueError("operational admission must be a JSON object")
    return document


__all__ = [
    "AdmissionProbe",
    "DualAdmissionMatrix",
    "capture_and_compare_readback",
    "evaluate_dual_write_admission",
    "evaluate_dual_write_admission_negatives",
    "first_failure_four_table_verdict",
    "load_operational_admission",
    "matrix_document",
]
