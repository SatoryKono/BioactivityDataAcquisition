"""Load Target admission records and bind their source pins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.config.target_classification import TARGET_GOLD_PAIRS
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile


def load_candidate_policy(root: Path, profile: LoadedIupharProfile) -> CandidatePolicy:
    """Bind the isolated V40 qualification to its exact source receipt."""
    path = root / "candidate-v4" / "admission-v1.json"
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError("Missing target candidate admission") from exc
    policy = CandidatePolicy(data)
    if (
        policy.profile_sha256 != profile.profile_sha256
        or policy.acceptance_sha256 != profile.acceptance_sha256
        or policy.snapshot_sha256 != profile.snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("Target candidate admission differs from the source receipt")
    return policy


def validate_qualification_admission(
    profile: LoadedIupharProfile,
    *,
    root: Path,
    table_contract: str,
    composite: bool,
    composite_contract: str | None,
) -> None:
    """Require the verified receipt and the exact pair in a qualification scope."""
    if profile.acceptance_sha256 is None:
        raise ValueError(
            "Target qualification requires a verified IUPHAR profile receipt"
        )
    if composite and composite_contract != TARGET_GOLD_PAIRS[table_contract]:
        raise ValueError("Composite contract differs from the qualification contract")
    if table_contract == "4.0.0":
        load_candidate_policy(root, profile)


def _unique_admission_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate IUPHAR operational admission field")
    return fields


def _read_operational_admission(path: Path) -> dict[str, object]:
    try:
        admission: object = json.loads(
            path.read_bytes(), object_pairs_hook=_unique_admission_fields
        )
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read IUPHAR operational admission") from exc
    if (
        not isinstance(admission, dict)
        or admission.get("artifact") != "bioetl_iuphar_operational_admission"
        or type(admission.get("schema_version")) is not int
        or admission["schema_version"] != 1
    ):
        raise ValueError("invalid IUPHAR operational admission schema")
    return admission


def _require_active_admission_authority(admission: dict[str, object]) -> None:
    if (admission.get("authority"), admission.get("valid_until")) not in (
        ("issue-14009", "EX-014/EX-015 activation"),
        ("EX-014/EX-015", None),
    ):
        raise ValueError("IUPHAR operational admission has no active authority")


def _admission_writer_pins(
    profile: LoadedIupharProfile,
    *,
    table_contract: str,
    composite_contract: str | None,
) -> dict[str, object]:
    pins: dict[str, object] = {
        "profile_sha256": profile.profile_sha256,
        "acceptance_sha256": profile.acceptance_sha256,
        "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
        "table_contract": table_contract,
    }
    if composite_contract is not None:
        pins["composite_contract"] = composite_contract
    return pins


def _require_admission_writer_match(
    admission: dict[str, object],
    profile: LoadedIupharProfile,
    *,
    table_contract: str,
    composite_contract: str | None,
    pipeline: str,
    destinations: tuple[str, str],
) -> None:
    destination_scope = admission.get("destinations")
    pins = _admission_writer_pins(
        profile,
        table_contract=table_contract,
        composite_contract=composite_contract,
    )
    if (
        profile.acceptance_sha256 is None
        or any(admission.get(key) != value for key, value in pins.items())
        or not isinstance(admission.get("composite_contract"), str)
        or not isinstance(destination_scope, dict)
        or destination_scope.get(pipeline) != list(destinations)
    ):
        raise ValueError(
            "IUPHAR operational admission does not match the target writer"
        )


def validate_operational_admission(
    path: Path,
    profile: LoadedIupharProfile,
    *,
    table_contract: str,
    composite_contract: str | None,
    pipeline: str,
    destinations: tuple[str, str],
) -> None:
    """Require the one active, owner-selected rollout record for these writes."""
    admission = _read_operational_admission(path)
    _require_active_admission_authority(admission)
    _require_admission_writer_match(
        admission,
        profile,
        table_contract=table_contract,
        composite_contract=composite_contract,
        pipeline=pipeline,
        destinations=destinations,
    )
