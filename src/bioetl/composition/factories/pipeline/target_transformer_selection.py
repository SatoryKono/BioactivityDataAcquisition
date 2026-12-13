"""Select and configure the optional ChEMBL target classification transformer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.core.wiring.registry import (
    TargetClassifiedTransformer,
    TargetTransformer,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    build_target_classification_session,
)
from bioetl.composition.runtime_builders.config_access import get_settings
from bioetl.infrastructure.config.target_classification_profile import (
    TargetClassificationSchemaProfile,
    resolve_target_classification_profile,
    select_target_classification_versions,
)
from bioetl.infrastructure.schemas.pipeline_contract_policy import (
    PipelineContractPolicy,
)

if TYPE_CHECKING:
    from bioetl.application.core.wiring.transformer import BaseTransformer
    from bioetl.domain.ports import ContractPolicyProtocol
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig

__all__ = ["configure_target_transformer", "select_target_transformer"]


def select_target_transformer(
    pipeline_name: str,
    transformer_class: type[BaseTransformer],
    yaml_config: PipelineYamlConfig,
    contract_policy: ContractPolicyProtocol | None,
    pandera_silver_schema: object | None,
) -> tuple[
    type[BaseTransformer],
    PipelineYamlConfig,
    ContractPolicyProtocol | None,
    object | None,
    TargetClassificationSchemaProfile | None,
]:
    """Select the configured ChEMBL target variant and leave other pipelines intact."""
    if pipeline_name != "chembl_target":
        return (
            transformer_class,
            yaml_config,
            contract_policy,
            pandera_silver_schema,
            None,
        )
    target_profile = resolve_target_classification_profile(
        yaml_config,
        contract_policy
        if isinstance(contract_policy, PipelineContractPolicy)
        else None,
    )
    # Physical projector selection is config-owned; computational pins are
    # rechecked when the session loads the immutable profile.
    versions = select_target_classification_versions(
        target_profile.resolved_yaml_config, None
    )
    selected = transformer_class
    if target_profile.config.enabled and (
        target_profile.config.mode == "enrich"
        or versions.standalone_physical
        in {"3.2.0", "3.3.0", "3.4.0", "3.5.0", "3.6.0", "3.7.0", "4.0.0"}
    ):
        selected = TargetClassifiedTransformer.for_physical_contract(
            versions.standalone_physical
        )
    return (
        selected,
        target_profile.resolved_yaml_config,
        target_profile.contract_policy,
        target_profile.pandera_silver_schema,
        target_profile,
    )


def configure_target_transformer(
    transformer: BaseTransformer,
    yaml_config: PipelineYamlConfig,
    target_profile: TargetClassificationSchemaProfile | None,
    settings: Settings | None,
) -> None:
    """Bind the optional classification session after generic collaborators exist."""
    if target_profile is not None and target_profile.config.enabled:
        if not isinstance(transformer, TargetTransformer):
            raise TypeError("target classification requires a TargetTransformer")
        session = build_target_classification_session(
            yaml_config, settings or get_settings()
        )
        if session is not None:
            transformer.configure_target_classification(session)
