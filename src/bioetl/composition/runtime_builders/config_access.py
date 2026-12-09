"""Composition-facing seam for runtime configuration access helpers."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from pathlib import Path

from bioetl.application.composite.merge_service import MergeService
from bioetl.domain.composite import CompositeConfig
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile, decode_json
from bioetl.infrastructure.config.config_root import get_default_repo_root
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_source_root,
)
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


def validate_target_write_admission(
    config: PipelineYamlConfig,
    profile: LoadedIupharProfile | None,
    *,
    composite: CompositeConfig | None = None,
) -> None:
    """Check enrich writes against the deployment-owned policy and table scope."""
    if config.target_classification.mode != "enrich":
        return
    if profile is None:
        raise ValueError("IUPHAR operational admission requires a loaded profile")
    table_contract = config.target_classification.to_domain().contract_version
    if table_contract == "3.6.0":
        # Its physical writer guard separately verifies the exact isolated pair.
        isolated_target_v36_source_root()
        return
    if composite is None:
        pipeline = "chembl_target"
        table = f"{config.provider}.{config.entity_type}"
        destinations = (config.silver_table or table, config.gold_table or table)
    else:
        pipeline = composite.name
        destinations = (
            MergeService._path_to_table_name(composite.merge.output_silver_path),
            MergeService._path_to_table_name(composite.merge.output_gold_path),
        )
    _validate_operational_admission(
        get_default_repo_root() / "configs/reference/iuphar/operational-admission.json",
        profile,
        table_contract=table_contract,
        composite_contract=composite.gold_contract_version if composite else None,
        pipeline=pipeline,
        destinations=destinations,
    )


def _validate_operational_admission(
    path: Path,
    profile: LoadedIupharProfile,
    *,
    table_contract: str,
    composite_contract: str | None,
    pipeline: str,
    destinations: tuple[str, str],
) -> None:
    """Require the one active, owner-selected rollout record for these writes."""
    try:
        admission = decode_json(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read IUPHAR operational admission") from exc
    if (
        not isinstance(admission, dict)
        or admission.get("artifact") != "bioetl_iuphar_operational_admission"
        or type(admission.get("schema_version")) is not int
        or admission["schema_version"] != 1
    ):
        raise ValueError("invalid IUPHAR operational admission schema")
    destination_scope = admission.get("destinations")
    if (admission.get("authority"), admission.get("valid_until")) not in (
        ("issue-14009", "EX-014/EX-015 activation"),
        ("EX-014/EX-015", None),
    ):
        raise ValueError("IUPHAR operational admission has no active authority")
    if (
        profile.acceptance_sha256 is None
        or admission.get("profile_sha256") != profile.profile_sha256
        or admission.get("acceptance_sha256") != profile.acceptance_sha256
        or admission.get("snapshot_manifest_sha256")
        != profile.snapshot.snapshot_manifest_sha256
        or admission.get("table_contract") != table_contract
        or not isinstance(admission.get("composite_contract"), str)
        or (
            composite_contract is not None
            and admission["composite_contract"] != composite_contract
        )
        or not isinstance(destination_scope, dict)
        or destination_scope.get(pipeline) != list(destinations)
    ):
        raise ValueError(
            "IUPHAR operational admission does not match the target writer"
        )
