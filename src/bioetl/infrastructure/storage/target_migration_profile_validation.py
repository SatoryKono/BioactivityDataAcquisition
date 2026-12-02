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


def _candidate_source_policy(
    source_profile: str, contract: str, restoration_manifest: Path | None
) -> tuple[bool, bool]:
    if source_profile not in {"V30", "V31", "V32"}:
        raise ValueError("unsupported source profile")
    migrate_v33 = contract == "3.3.0" and source_profile in {"V31", "V32"}
    if source_profile == "V32" and not migrate_v33:
        raise ValueError("V32 source requires contract 3.3.0")
    if migrate_v33 and restoration_manifest is not None:
        raise ValueError("V33 source validation requires unchanged cohorts")
    refresh_v31 = source_profile == "V31" and not migrate_v33
    if refresh_v31 and (contract != "3.1.0" or restoration_manifest is not None):
        raise ValueError("V31 refresh requires contract 3.1.0 and unchanged cohorts")
    return migrate_v33, refresh_v31
