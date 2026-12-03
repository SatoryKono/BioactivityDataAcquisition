"""Physical backup and journal assembly for target migration preparation."""

from __future__ import annotations

import shutil
from pathlib import Path

from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _migration_resource_names,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _active_contract_version,
    _dependency_schema_versions,
    _public_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    TargetMigrationTransition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)


def backup_originals(checked: dict[str, Path]) -> dict[str, dict[str, str]]:
    """Copy and recheck every physical resource before publishing the journal."""
    before = {
        name: _tree_hashes(checked[name]) for name in _migration_resource_names(checked)
    }
    for name in before:
        source = checked[name]
        target = checked["backup"] / ("copy-" + name)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
        if _tree_hashes(target) != before[name]:
            raise ValueError("physical migration backup hash mismatch")
    if any(_tree_hashes(checked[name]) != hashes for name, hashes in before.items()):
        raise ValueError("canonical target changed during backup; refuse promotion")
    return before


def build_prepared_state(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    before: dict[str, dict[str, str]],
    validation: dict[str, object],
    fk_restoration: dict[str, object],
    dependencies: dict[str, str],
    dependency_backups: dict[str, str],
    candidate_profiles: dict[str, str],
    legacy_include_fields: tuple[str, ...],
    deployment: TargetDeploymentBinding | None,
    transition: TargetMigrationTransition,
    pins: dict[str, dict[str, object]] | None,
) -> TargetMigrationJournal:
    """Assemble the prepared migration journal from validated inputs."""
    return {
        "artifact": "bioetl_target_migration",
        "schema_version": 2,
        "phase": "prepared",
        "paths": {k: str(v) for k, v in checked.items()},
        "original_hashes": before,
        "candidate_hashes": {
            name: _tree_hashes(checked["candidate_" + name])
            for name in _migration_resource_names(checked)
        },
        "validation": validation,
        "moved": [],
        "activated": [],
        "legacy_include_fields": list(legacy_include_fields),
        "assay_hashes": _tree_hashes(checked["assay"]),
        "deployment_binding": deployment.document() if deployment else {},
        "dependencies": dependencies,
        "dependency_backups": dependency_backups,
        "source_profile": transition.source_profile,
        "destination_profile": transition.destination_profile,
        "source_contract_version": transition.source_contract_version,
        "destination_contract_version": transition.destination_contract_version,
        "table_versions": _public_pins(pins),
        "candidate_profiles": candidate_profiles,
        "config_contract_version": _active_contract_version(checked["config"]),
        # The destination is the effective enrich contract, not this YAML version.
        "destination_config_contract_version": _active_contract_version(
            checked["candidate_config"]
        ),
        "dependency_schema_versions": _dependency_schema_versions(
            paths.workspace, dependencies
        ),
        "fk_restoration": fk_restoration,
    }
