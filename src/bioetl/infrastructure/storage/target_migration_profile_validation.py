"""Profile provenance validation for target migration candidates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)


def verify_candidate_profile_rows(
    rows: Sequence[Mapping[str, object]],
    profile_sha256: str,
    *,
    preserve_closed: bool,
) -> None:
    """Require the selected profile except on preserved closed history."""
    if any(
        row.get("target_class_profile_sha256") != profile_sha256
        for row in rows
        if not preserve_closed or row.get("_is_current") is not False
    ):
        raise ValueError("candidate rows belong to another IUPHAR profile")


def _frozen_v31_hash_fields(
    paths: dict[str, Path],
    legacy_include_fields: tuple[str, ...],
    contract: str = "3.1.0",
) -> tuple[str, ...]:
    """Extend the exact canonical V30 scope; candidate YAML cannot weaken it."""
    config = yaml.safe_load(paths["config"].read_text(encoding="utf-8"))
    configured = tuple(config["hash_policy"]["hash_policy"]["include_fields"])
    if not configured or configured != legacy_include_fields:
        raise ValueError(
            "migration hash scope differs from the frozen canonical V30 policy"
        )
    return tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(contract)))
    )


def _assert_v32_source(source_profile: str, migrate_v33: bool) -> None:
    if source_profile == "V32" and not migrate_v33:
        raise ValueError("V32 source requires contract 3.3.0")


def _assert_v33_unchanged(migrate_v33: bool, restoration_manifest: Path | None) -> None:
    if migrate_v33 and restoration_manifest is not None:
        raise ValueError("additive target migration requires unchanged cohorts")


def _assert_v31_refresh(
    refresh_v31: bool, contract: str, restoration_manifest: Path | None
) -> None:
    if refresh_v31 and (contract != "3.1.0" or restoration_manifest is not None):
        raise ValueError("V31 refresh requires contract 3.1.0 and unchanged cohorts")


def _candidate_source_policy(
    source_profile: str, contract: str, restoration_manifest: Path | None
) -> tuple[bool, bool]:
    if source_profile not in {"V30", "V31", "V32"}:
        raise ValueError("unsupported source profile")
    migrate_v33 = contract == "3.3.0" and source_profile in {"V31", "V32"}
    migrate_v34 = contract == "3.4.0"
    if migrate_v34 and source_profile != "V31":
        raise ValueError("V34 migration requires a V31 source")
    additive = migrate_v33 or migrate_v34
    _assert_v32_source(source_profile, migrate_v33)
    _assert_v33_unchanged(additive, restoration_manifest)
    refresh_v31 = source_profile == "V31" and not additive
    _assert_v31_refresh(refresh_v31, contract, restoration_manifest)
    return additive, refresh_v31
