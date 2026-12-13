"""Transformer-construction helpers for pipeline factory wiring."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.application.core.parent_structure import (
    ParentRecordMixin,
    ParentService,
)
from bioetl.application.core.stereochemistry import StereochemistryRecordMixin
from bioetl.application.core.wiring.transformer import build_structural_policy
from bioetl.composition.factories.pipeline.target_transformer_selection import (
    configure_target_transformer,
    select_target_transformer,
)
from bioetl.composition.factories.transformer_dependencies import (
    build_parent_service,
    build_stereochemistry_service,
    build_transformer_dependencies,
    publication_vocabulary_kwargs,
)
from bioetl.domain.behavior.identity_service import EntityIdentityGenerator
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
)
from bioetl.domain.normalization.parent_structure_columns import (
    PARENT_STRUCTURE_COLUMNS,
)
from bioetl.infrastructure.config.contract_policy_loader import (
    load_pipeline_contract_policy,
)

if TYPE_CHECKING:
    from bioetl.application.core.wiring.transformer import BaseTransformer
    from bioetl.domain.config import PipelineConfig
    from bioetl.domain.config.parent_execution import ParentExecutionConfig
    from bioetl.domain.config.runtime import StereoExecutionConfig
    from bioetl.domain.ports import ContractPolicyProtocol, MetricsPort, TracingPort
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig

__all__ = [
    "TransformerBuilder",
    "configure_target_transformer",
    "select_target_transformer",
]


@dataclass(frozen=True, slots=True)
class TransformerBuilder:
    provider: str
    pipeline_name: str
    entity_type_extractor: Callable[[str], str | None]
    contract_policy_loader: Callable[
        [str, str],
        ContractPolicyProtocol,
    ] = load_pipeline_contract_policy
    stereochemistry: StereoExecutionConfig | None = None
    parent_execution: ParentExecutionConfig | None = None

    def _build_parent_service(
        self, metrics: MetricsPort | None
    ) -> ParentService | None:
        """Build the parent service for an opted-in compound pipeline."""
        execution = self.parent_execution
        return build_parent_service(
            provider=self.provider,
            pipeline_name=self.pipeline_name,
            policy=execution.policy if execution is not None else None,
            catalog=execution.catalog if execution is not None else None,
            metrics=metrics,
        )

    def _build_identity_service(
        self,
        yaml_config: PipelineYamlConfig,
        *,
        stereochemistry_enabled: bool,
    ) -> EntityIdentityGenerator:
        """Build identity hashing with parent columns always excluded."""
        authoritative_hash_policy = yaml_config.content_hash_policy
        hash_include = (
            set(authoritative_hash_policy.include_fields)
            if authoritative_hash_policy is not None
            else (set(yaml_config.content_hash.include) or None)
        )
        if stereochemistry_enabled and hash_include is not None:
            hash_include.update(STEREOCHEMISTRY_COLUMNS)
        # Parent columns stay out of content hashes and entity identity until a
        # separate signed decision promotes the parent key (PARENT-06).
        hash_exclude = (
            set(authoritative_hash_policy.exclude_fields)
            if authoritative_hash_policy is not None
            else set(yaml_config.content_hash.exclude)
        )
        hash_exclude.update(PARENT_STRUCTURE_COLUMNS)
        return EntityIdentityGenerator(
            content_hash_include_fields=hash_include,
            content_hash_exclude_fields=hash_exclude,
        )

    def build(
        self,
        *,
        transformer_class: type[BaseTransformer] | None,
        yaml_config: PipelineYamlConfig,
        domain_config: PipelineConfig,
        pandera_silver_schema: object | None,
        tracer: TracingPort | None,
        metrics: MetricsPort | None,
        runtime_metrics: MetricsPort | None = None,
        settings: Settings | None = None,
    ) -> BaseTransformer | None:
        """Build transformer instance or return ``None`` when class is absent."""
        if transformer_class is None:
            return None

        entity_type = self.entity_type_extractor(self.pipeline_name)
        contract_policy = self._load_contract_policy(entity_type)
        (
            transformer_class,
            yaml_config,
            contract_policy,
            pandera_silver_schema,
            target_profile,
        ) = select_target_transformer(
            self.pipeline_name,
            transformer_class,
            yaml_config,
            contract_policy,
            pandera_silver_schema,
        )

        resolved_metrics = metrics if metrics is not None else runtime_metrics
        calculation = build_stereochemistry_service(
            provider=self.provider,
            pipeline_name=self.pipeline_name,
            execution=self.stereochemistry,
            metrics=resolved_metrics,
        )
        parent = self._build_parent_service(resolved_metrics)
        identity_service = self._build_identity_service(
            yaml_config,
            stereochemistry_enabled=calculation is not None,
        )
        structural_policy = build_structural_policy(
            domain_config=domain_config,
            pandera_silver_schema=pandera_silver_schema,
        )
        dependencies = build_transformer_dependencies(
            tracer=tracer,
            metrics=metrics,
            identity_service=identity_service,
            contract_policy=contract_policy,
            structural_policy=structural_policy,
        )
        transformer = transformer_class(
            provider=self.provider,
            entity_type=entity_type,
            silver_filters=domain_config.silver_filters,
            gold_filters=domain_config.gold_filters,
            dependencies=dependencies,
            **publication_vocabulary_kwargs(transformer_class),
        )
        if calculation is not None:
            if not isinstance(transformer, StereochemistryRecordMixin):
                raise TypeError(
                    "Enabled compound stereochemistry requires its transformer mixin"
                )
            transformer.configure_stereochemistry(calculation)
        if parent is not None:
            if not isinstance(transformer, ParentRecordMixin):
                raise TypeError(
                    "Enabled parent-structure extraction requires its transformer mixin"
                )
            transformer.configure_parent(parent)
        configure_target_transformer(transformer, yaml_config, target_profile, settings)
        return transformer

    def _load_contract_policy(
        self, entity_type: str | None
    ) -> ContractPolicyProtocol | None:
        """Load policy for provider/entity and degrade gracefully when missing."""
        if entity_type is None:
            return None
        try:
            return self.contract_policy_loader(self.provider, entity_type)
        except ValueError:
            return None
