"""Canonical composition-side builders for explicit transformer dependencies."""

from __future__ import annotations

from collections.abc import Collection
from typing import cast

from bioetl.application.core.wiring.registry import (
    TargetClassifiedTransformer,
    TargetTransformer,
)
from bioetl.application.core.wiring.transformer import (
    BaseTransformer,
    DefaultContractPolicy,
    NoOpStructuralPolicy,
    StructuralPolicyProtocol,
    TransformerDependencyContext,
)
from bioetl.application.ports.pipeline import ContractPolicyLoaderProtocol
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    build_target_classification_session,
)
from bioetl.composition.observability_resolution import (
    resolve_metrics_port,
    resolve_tracing_port,
)
from bioetl.composition.runtime_builders.config_access import (
    get_settings,
    load_settings,
)
from bioetl.domain.behavior.data_normalization_service import DefaultDataNormalizer
from bioetl.domain.behavior.identity_service import EntityIdentityGenerator
from bioetl.domain.ports import (
    ContractPolicyProtocol,
    DataNormalizationPort,
    MetricsPort,
    PiiHasherPort,
    TracingPort,
)
from bioetl.domain.ports.noop import NoOpPiiHasher
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.target_classification_profile import (
    TargetClassificationSchemaProfile,
    resolve_target_classification_profile,
    select_target_classification_versions,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.pipeline_contract_policy import (
    PipelineContractPolicy,
)
from bioetl.infrastructure.security.pii_hasher import Sha256PiiHasher

__all__ = [
    "build_transformer_dependencies",
    "configure_target_transformer",
    "select_target_transformer",
]


def _default_pii_hasher() -> PiiHasherPort:
    """Return the configured PII hasher, with a salt-free safe fallback."""
    settings = load_settings()
    if settings.pii_salt_current is None:
        return NoOpPiiHasher()
    return Sha256PiiHasher.from_settings(settings)


def build_transformer_dependencies(
    *,
    provider: str,
    entity_type: str | None,
    tracer: TracingPort | None = None,
    metrics: MetricsPort | None = None,
    identity_service: EntityIdentityGenerator | None = None,
    pii_hasher: PiiHasherPort | None = None,
    data_normalizer: DataNormalizationPort | None = None,
    contract_policy: ContractPolicyProtocol | None = None,
    content_hash_include_fields: Collection[str] | None = None,
    content_hash_exclude_fields: Collection[str] | None = None,
    contract_policy_loader: ContractPolicyLoaderProtocol | None = None,
    structural_policy: StructuralPolicyProtocol | None = None,
) -> TransformerDependencyContext:
    """Build explicit collaborator bundle for transformer construction in composition."""

    resolved_contract_policy = contract_policy
    if resolved_contract_policy is None:
        resolved_contract_policy = _load_contract_policy(
            provider=provider,
            entity_type=entity_type,
            contract_policy_loader=contract_policy_loader,
        )

    resolved_identity_service = identity_service
    if resolved_identity_service is None:
        resolved_identity_service = EntityIdentityGenerator(
            content_hash_include_fields=(
                set(content_hash_include_fields)
                if content_hash_include_fields
                else None
            ),
            content_hash_exclude_fields=set(content_hash_exclude_fields or ()),
        )

    return TransformerDependencyContext(
        tracer=resolve_tracing_port(tracer=tracer),
        metrics=resolve_metrics_port(metrics=metrics),
        identity_service=resolved_identity_service,
        pii_hasher=pii_hasher if pii_hasher is not None else _default_pii_hasher(),
        data_normalizer=(
            data_normalizer if data_normalizer is not None else DefaultDataNormalizer()
        ),
        contract_policy=resolved_contract_policy,
        structural_policy=(
            structural_policy
            if structural_policy is not None
            else NoOpStructuralPolicy()
        ),
    )


def _load_contract_policy(
    *,
    provider: str,
    entity_type: str | None,
    contract_policy_loader: ContractPolicyLoaderProtocol | None,
) -> ContractPolicyProtocol:
    """Load configured contract policy or degrade to the canonical fallback."""

    if entity_type is None or contract_policy_loader is None:
        return DefaultContractPolicy()
    try:
        return cast(
            "ContractPolicyProtocol", contract_policy_loader(provider, entity_type)
        )
    except ValueError:
        return DefaultContractPolicy()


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
