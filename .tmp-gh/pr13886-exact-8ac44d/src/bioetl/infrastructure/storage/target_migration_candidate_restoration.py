"""Read the frozen FK-restoration cohort for target candidates."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_migration_row_ops import by_id as _by_id
from iuphar_target_class.stage0.io import sha256_file


def _frozen_restoration(
    workspace: Path,
    checked: dict[str, Path],
    manifest: Path | None,
) -> tuple[list[dict[str, object]], dict[str, str] | None]:
    """Read a validated additive cohort without copying it into canonical Gold."""
    if manifest is None:
        return [], None
    from bioetl.infrastructure.storage.target_fk_restoration import (
        load_published_restoration,
    )

    published = load_published_restoration(
        manifest,
        workspace=workspace,
        silver=checked["silver"],
        gold=checked["gold"],
        assay=checked["assay"],
        config=checked["config"],
    )
    relative = manifest.resolve().relative_to(workspace.resolve()).as_posix()
    return list(published.additions["gold"]), {
        "manifest": relative,
        "sha256": sha256_file(manifest),
    }


def _append_frozen_restoration(
    paths: TargetMigrationPaths,
    frozen: Mapping[str, object],
    silver: list[dict[str, object]],
    gold: list[dict[str, object]],
) -> tuple[Path | None, list[dict[str, object]], list[dict[str, object]]]:
    """Add the frozen restored rows after the original cohort identity check."""
    if frozen["cohorts"] != _cohort_keys(silver, gold):
        raise ValueError("target frozen cohort identity differs")
    record = frozen.get("fk_restoration")
    if not isinstance(record, dict):
        return None, silver, gold
    workspace = Path(paths.workspace)
    manifest = workspace / str(record["manifest"])
    if sha256_file(manifest) != record["sha256"]:
        raise ValueError("target FK restoration digest mismatch")
    from bioetl.infrastructure.storage.target_fk_restoration import (
        load_published_restoration,
    )

    published = load_published_restoration(
        manifest,
        workspace=workspace,
        silver=Path(paths.silver),
        gold=Path(paths.gold),
        assay=Path(paths.assay),
        config=Path(paths.config),
    )
    return (
        manifest,
        [*silver, *published.additions["silver"]],
        [*gold, *published.additions["gold"]],
    )


def _cohort_keys(
    silver: list[dict[str, object]], gold: list[dict[str, object]]
) -> dict[str, list[list[object]]]:
    """Retain per-layer versions in the JSON representation used by the freeze."""
    return {
        name: [list(key) for key in sorted(_by_id(rows))]
        for name, rows in (("silver", silver), ("gold", gold))
    }
