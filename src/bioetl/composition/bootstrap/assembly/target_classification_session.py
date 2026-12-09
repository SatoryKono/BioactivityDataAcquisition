"""Assemble a target-classification session from a pinned runtime profile."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.composition.occurrence_identity import create_runtime_occurrence_id
from bioetl.composition.runtime_builders.config_access import (
    validate_target_write_admission,
)
from bioetl.domain.filtering.silver_config import FORBIDDEN_SILVER_SEMANTIC_FILTER_KEYS
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LoadedIupharProfile,
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.adapter import validate_adapter_compatibility
from bioetl.infrastructure.adapters.iuphar.reviewed_enzyme_sources import (
    load_reviewed_enzyme_evidence,
)
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_source_root,
)

__all__ = [
    "build_target_classification_session",
    "hydrate_target_runtime_config",
    "load_target_runtime_profile",
]


def hydrate_target_runtime_config(payload: Mapping[str, object]) -> PipelineYamlConfig:
    """Restore a validated snapshot, stripping only materialized empty legacy defaults."""
    restored = dict(payload)
    filters = restored.get("silver_filters")
    if isinstance(filters, Mapping):
        restored["silver_filters"] = {
            key: value
            for key, value in filters.items()
            if key not in FORBIDDEN_SILVER_SEMANTIC_FILTER_KEYS or value
        }
    return PipelineYamlConfig.model_validate(restored)


def load_target_runtime_profile(
    config: PipelineYamlConfig,
    *,
    require_new_admission: bool = True,
    dependency_root: Path | None = None,
) -> LoadedIupharProfile | None:
    """Read and verify the exact envelope; never substitute a latest snapshot."""
    classification = config.target_classification.to_domain()
    if not classification.enabled:
        return None
    profile = load_profile(
        resolve_repo_relative_path(
            classification.snapshot_manifest or "", dependency_root=dependency_root
        ),
        classification.snapshot_manifest_sha256 or "",
        require_acceptance=classification.mode == "enrich" and require_new_admission,
    )
    validate_adapter_compatibility(
        profile, table_contract=classification.contract_version
    )
    return profile


def build_target_classification_session(
    config: PipelineYamlConfig,
    settings: Settings,
    *,
    joined_ec_sources: bool = False,
    live_composite: tuple[str, str] | None = None,
    composite_contract: str | None = None,
    require_new_admission: bool = True,
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None,
) -> TargetClassificationRunState | None:
    profile = load_target_runtime_profile(
        config, require_new_admission=require_new_admission
    )
    if live_composite is not None:
        validate_target_write_admission(
            config,
            profile,
            composite=live_composite,
            composite_contract=composite_contract,
        )
    if profile is None:
        return None
    mode = config.target_classification.mode
    if mode not in ("shadow", "enrich"):
        raise ValueError("enabled target classification requires shadow or enrich mode")
    table_contract = config.target_classification.to_domain().contract_version
    proof = None
    if table_contract == "3.6.0":
        root = isolated_target_v36_source_root()
        proof = load_reviewed_enzyme_evidence(root, snapshot=reviewed_enzyme_sources)
    classifier = IupharTargetClassificationAdapter(
        profile,
        table_contract=table_contract,
        joined_ec_sources=joined_ec_sources,
        reviewed_enzyme_evidence=proof,
    )
    versions = {
        "normalization_version": profile.normalization_version,
        "rules_version": profile.rules_version,
        "classification_schema_version": profile.classification_schema_version,
        "matching_policy_version": profile.matching_policy_version,
    }
    store = LocalTargetClassificationEvidenceStore(
        Path(settings.data_dir) / "output/control/target_classification",
        mode=mode,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
        **versions,
    )
    return TargetClassificationRunState(
        classifier=classifier,
        evidence=store,
        mode=mode,
        occurrence_id_factory=lambda: create_runtime_occurrence_id(
            "target_classification_attempt"
        ),
        **versions,
    )
