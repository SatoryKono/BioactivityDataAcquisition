"""Plant the archived EX-013 seal generation into an isolated test workspace."""

from __future__ import annotations

from pathlib import Path
from shutil import copytree

from bioetl.infrastructure.storage.target_migration_ex013_seal import (
    EX013_SEAL_ACCEPTANCE_SHA256,
    EX013_SEAL_META_SHA256,
    EX013_SEAL_PROFILE_SHA256,
    EX013_SEAL_RELATIVE,
    EX013_SEAL_SCOPE_ID,
    load_ex013_seal_binding,
)

_REPO = Path(__file__).resolve().parents[2]


def plant_ex013_seal(workspace: Path) -> dict[str, str]:
    """Copy the pinned seal generation and return TargetDeploymentBinding fields."""
    destination = workspace / EX013_SEAL_RELATIVE
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        copytree(_REPO / EX013_SEAL_RELATIVE, destination)
    return load_ex013_seal_binding(workspace).binding_fields()


def ex013_seal_binding_fields() -> dict[str, str]:
    """Constant seal pins for fixtures that mock the trusted binder."""
    return {
        "sealed_profile_path": f"{EX013_SEAL_RELATIVE}/profile.json",
        "sealed_profile_sha256": EX013_SEAL_PROFILE_SHA256,
        "sealed_acceptance_sha256": EX013_SEAL_ACCEPTANCE_SHA256,
        "sealed_meta_sha256": EX013_SEAL_META_SHA256,
        "sealed_scope_id": EX013_SEAL_SCOPE_ID,
        "sealed_biological_accuracy_accepted": "false",
        "sealed_live_admitted": "false",
    }
