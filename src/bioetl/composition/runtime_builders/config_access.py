"""Composition-facing seam for runtime configuration access helpers."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.mapping.classification_data import ClassificationData
from bioetl.domain.mapping.protein_class_target_type import (
    ProteinClassTargetTypeMappingData,
)

import bioetl.infrastructure.config.publication_type_classification_loader as publication_type_classification_loader
import bioetl.infrastructure.config.protein_class_target_type_loader as protein_class_target_type_loader
from bioetl.composition.runtime_builders import _config_access_loaders
from bioetl.domain.mapping import protein_class_target_type
from bioetl.domain.mapping import publication_type_classification
import bioetl.infrastructure.config.config_root as _config_root
import bioetl.infrastructure.config.dq_contract_config_loader as _dq_config_loader
import bioetl.infrastructure.config.pipeline_config_api as _pipeline_config_api
import bioetl.infrastructure.config.settings_api as _settings_api
import bioetl.infrastructure.config.source_config_loader as _source_config_loader

from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    REVIEW_CANDIDATE_PROFILE_VERSIONS,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig

__all__ = [
    "build_target_dependency_binding",
    "create_dq_config_loader",
    "create_pipeline_config_loader",
    "create_source_config_loader",
    "get_settings",
    "load_dq_config_for_pipeline",
    "load_pipeline_config",
    "load_settings",
    "load_source_config",
    "resolve_configs_root",
    "validate_target_write_admission",
]


create_pipeline_config_loader = _config_access_loaders.create_pipeline_config_loader
create_source_config_loader = _config_access_loaders.create_source_config_loader
resolve_configs_root = _config_root.resolve_configs_root
_load_pipeline_config = _pipeline_config_api.load_pipeline_config
_load_dq_config_for_pipeline = _dq_config_loader.load_dq_config_for_pipeline


def create_dq_config_loader(configs_root: Path) -> Callable[[str], object]:
    """Bind DQ config loading through the canonical root-aware factory."""

    return _config_access_loaders.create_dq_config_loader(configs_root)


def get_settings() -> _settings_api.Settings:

    return _settings_api.get_settings()


def load_settings() -> _settings_api.Settings:
    return _settings_api.Settings()


def load_pipeline_config(
    pipeline_name: str,
) -> _pipeline_config_api.PipelineYamlConfig:
    """Load pipeline YAML through the canonical infrastructure entrypoint."""

    return _load_pipeline_config(pipeline_name)


def load_source_config(provider: str) -> object:

    return _source_config_loader.load_source_config(provider)


def load_dq_config_for_pipeline(
    pipeline_name: str,
    *,
    configs_root: Path | None = None,
) -> object:
    """Load DQ config through the canonical infrastructure entrypoint."""

    if configs_root is None:
        configs_root = resolve_configs_root(None)
    return _load_dq_config_for_pipeline(
        pipeline_name,
        configs_root=configs_root,
    )


@cache
def _load_publication_type_classification_data(
    configs_root_key: str,
) -> ClassificationData:
    """Load classification data once per configs root key."""

    return publication_type_classification_loader.PublicationTypeClassificationLoader(
        Path(configs_root_key)
    ).load()


def initialize_publication_type_classification(configs_root: Path) -> None:
    """Load publication type classification data into the domain module."""

    data = _load_publication_type_classification_data(str(configs_root))
    publication_type_classification.initialize_classification(data)


@cache
def _load_protein_class_target_type_mapping_data(
    configs_root_key: str,
) -> ProteinClassTargetTypeMappingData:
    """Load protein-class target type mapping once per configs root key."""

    return protein_class_target_type_loader.ProteinClassTargetTypeMappingLoader(
        Path(configs_root_key)
    ).load()


def initialize_protein_class_target_type_mapping(configs_root: Path) -> None:
    """Load protein-class L1 mapping and initialize the domain rule module."""

    data = _load_protein_class_target_type_mapping_data(str(configs_root))
    protein_class_target_type.initialize_protein_class_target_type_mapping(data)


def build_target_dependency_binding(
    config: PipelineYamlConfig, profile: LoadedIupharProfile | None
) -> dict[str, object]:
    """Capture the validated dependency shared by workflow and Composite launches."""
    binding: dict[str, object] = {"target_config": config.model_dump(mode="json")}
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


def target_adapter_contract(
    config: PipelineYamlConfig, profile: LoadedIupharProfile
) -> str:
    """Use the candidate projection for shadow evidence on the V30 writer."""
    classification = config.target_classification.to_domain()
    versions = (
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
    )
    if (
        classification.mode == "shadow"
        and versions in REVIEW_CANDIDATE_PROFILE_VERSIONS
    ):
        return "3.7.0"
    return classification.contract_version


def validate_target_write_admission(
    config: PipelineYamlConfig,
    profile: LoadedIupharProfile | None,
    *,
    composite: tuple[str, str] | None = None,
    composite_contract: str | None = None,
) -> None:
    """Admit target writes under the active deployment configuration root."""
    _pipeline_config_api.validate_target_write_admission(
        config,
        profile,
        path=resolve_configs_root() / "reference/iuphar/operational-admission.json",
        composite=composite,
        composite_contract=composite_contract,
    )
