"""Read and match the deployment-owned IUPHAR operational admission record."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile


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
