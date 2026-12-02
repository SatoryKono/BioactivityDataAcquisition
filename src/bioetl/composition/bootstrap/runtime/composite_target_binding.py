"""Resolve the immutable target dependency once for a composite execution."""

from __future__ import annotations

from bioetl.application.services.target_runtime.scope import (
    get_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import load_target_runtime_profile
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    resolve_target_runtime_config,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config


def resolve_composite_target_binding(name: str) -> dict[str, object] | None:
    """Reuse workflow admission, or capture the standalone target configuration."""
    if name != "composite_target":
        return None
    binding = get_target_classification_dependency()
    if binding is not None:
        return binding
    config = resolve_target_runtime_config(load_pipeline_config("chembl_target"))
    profile = load_target_runtime_profile(config)
    binding = {"target_config": config.model_dump(mode="json")}
    if profile is not None:
        binding.update(
            {
                "profile_sha256": profile.profile_sha256,
                "profile_uri": profile.profile_uri,
                "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
                "snapshot_uri": profile.snapshot.immutable_uri,
                "snapshot_id": profile.snapshot.snapshot.snapshot_id,
                "acceptance_sha256": profile.acceptance_sha256,
                "acceptance_uri": profile.acceptance_uri,
                "reference_pins": dict(sorted(profile.reference_pins.items())),
                "reference_uris": dict(sorted(profile.reference_uris.items())),
                "classification_schema_version": profile.classification_schema_version,
                "table_contract": config.target_classification.to_domain().contract_version,
            }
        )
    return binding
