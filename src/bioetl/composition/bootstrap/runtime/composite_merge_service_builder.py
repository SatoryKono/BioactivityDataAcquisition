"""Owner-only merge-service assembly for composite support runtime."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from inspect import signature
from pathlib import Path
from typing import TYPE_CHECKING, cast

from bioetl.application.composite.runtime_wiring_api import (
    JoinHow,
    MergeCollaboratorGroup,
    MergeService,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    build_composite_target_classification_stage,
)
from bioetl.composition.bootstrap.runtime.composite_merge_dependency_builder import (
    build_merge_dependencies,
)
from bioetl.domain.composite.strategy import MergeStrategy
from bioetl.domain.normalization.join_keys import JoinKeyNormalizationPolicy
from bioetl.domain.types.merged_transaction import MergedTransactionTargets
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.dq_contract_config_loader import (
    load_dq_config_for_pipeline,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
)

if TYPE_CHECKING:
    from bioetl.application.composite.helpers.target_classification_replay import (
        CompositeTargetReplayRecorder,
    )
    from bioetl.application.composite.helpers.target_classification_stage import (
        CompositeTargetClassification,
    )
    from bioetl.application.composite.merger_orchestration import MergeExecutionRequest
    from bioetl.domain.composite.result import MergeResult

    from bioetl.application.composite.runtime_wiring_api import (
        EnrichmentCrossValidator,
    )
    from bioetl.domain.composite import CompositeConfig
    from bioetl.domain.composite.field_groups import FieldGroupRegistry
    from bioetl.domain.ports import ClockPort, DeltaReaderPort, LoggerPort
    from bioetl.infrastructure.config.settings_api import Settings

from bioetl.application.ports.storage import (
    CompositeMergeStorageProtocol as _CompositeMergeStorage,
)


SYSTEM_COLUMNS_TO_DROP = frozenset(
    {
        "_run_id",
        "_run_type",
        "_source_batch_id",
        "_ingestion_ts",
        "_dq_warn",
        "_dq_error",
        "_index",
        "_lookup_method",
        "_original_id",
        "_source",
    }
)


type CompositeGoldSchemaResolver = Callable[[str], type | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class CompositeTargetClassificationContext:
    """Classification inputs owned by the live or replay composite builder."""

    settings: Settings | None = None
    capture: CompositeTargetReplayRecorder | None = None
    dry_run: bool = False
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None


_DEFAULT_CLASSIFICATION_CONTEXT = CompositeTargetClassificationContext()


def _resolve_versioned_schema(
    resolver: CompositeGoldSchemaResolver, name: str, version: str
) -> type | None:
    """Require version support only when the caller explicitly selects a contract."""
    try:
        bound = signature(resolver).bind(name, version=version)
    except TypeError as exc:
        raise ValueError(
            "Explicit Gold version requires a version-aware resolver"
        ) from exc
    return resolver(*bound.args, **bound.kwargs)


def _resolve_join_how(strategy: MergeStrategy) -> JoinHow:
    # Unknown strategies default to a left join (fail-open by design,
    # covered by test_resolve_join_how_defaults_unknown_strategy_to_left_join).
    match cast("str", strategy):
        case MergeStrategy.LEFT_OUTER:
            return "left"
        case MergeStrategy.INNER:
            return "inner"
        case MergeStrategy.UNION:
            return "full"
        case _:
            return "left"


def build_composite_merge_service(
    *,
    config: CompositeConfig,
    storage: _CompositeMergeStorage,
    resolve_gold_schema: CompositeGoldSchemaResolver,
    delta_reader: DeltaReaderPort,
    field_group_registry: FieldGroupRegistry | None,
    cross_validator: EnrichmentCrossValidator | None,
    logger: LoggerPort,
    system_columns_to_drop: frozenset[str],
    normalization_policies: Mapping[str, JoinKeyNormalizationPolicy],
    clock: ClockPort | None = None,
    classification: CompositeTargetClassificationContext = _DEFAULT_CLASSIFICATION_CONTEXT,
    execution_hook: Callable[
        [
            MergeExecutionRequest,
            Callable[[MergeExecutionRequest], Awaitable[MergeResult]],
        ],
        Awaitable[MergeResult],
    ]
    | None = None,
) -> MergeService:
    """Build the composite merge service from explicit owner-only collaborators."""
    if config.name == "composite_target":
        version = (
            config.gold_contract_version
            if config.gold_contract_version is not None
            else "1.1.0"
        )
        gold_schema = (
            resolve_gold_schema(config.name)
            if config.gold_contract_version is None
            else _resolve_versioned_schema(resolve_gold_schema, config.name, version)
        )
        if gold_schema is None:
            raise ValueError(f"No composite target Gold schema for {version}")
        load_dq_config_for_pipeline(
            config.name, configs_root=resolve_configs_root(), contract_version=version
        )
    else:
        if getattr(config, "gold_contract_version", None) is not None:
            raise ValueError(
                "Versioned Gold schema is supported only for composite_target"
            )
        gold_schema = resolve_gold_schema(config.name)
    merge_dependencies = build_merge_dependencies(
        config=config,
        logger=logger,
        resolve_join_how=_resolve_join_how,
        normalization_policies=normalization_policies,
        system_columns_to_drop=system_columns_to_drop,
    )
    service = MergeService(
        merge_config=config.merge,
        storage=storage,
        logger=logger,
        delta_reader=delta_reader,
        silver_reader=storage,
        field_group_registry=field_group_registry,
        cross_validator=cross_validator,
        gold_schema=gold_schema,
        clock=clock,
        execution_hook=execution_hook,
        collaborators=MergeCollaboratorGroup(
            deduplicator=merge_dependencies.deduplicator,
            aggregator=merge_dependencies.aggregator,
            renamer=merge_dependencies.renamer,
            order_service=merge_dependencies.order_service,
            coalesce_policy=merge_dependencies.coalesce_policy,
            conflict_resolver=merge_dependencies.conflict_resolver,
            join_planner=merge_dependencies.join_planner,
        ),
    )
    stage = build_composite_target_classification_stage(
        config,
        settings=classification.settings,
        dry_run=classification.dry_run,
        replay_capture=classification.capture,
        reviewed_enzyme_sources=classification.reviewed_enzyme_sources,
    )
    if classification.capture is not None and stage is None:
        raise ValueError("target replay capture requires a classification stage")
    if config.name == "composite_target":
        _bind_target_destination_guard(config, storage, stage)
    service.bind_post_join_target_classification(stage)
    return service


def _bind_target_destination_guard(
    config: CompositeConfig,
    storage: _CompositeMergeStorage,
    stage: CompositeTargetClassification | None,
) -> None:
    """Check real outputs before starting and again under the merged pair lock."""
    version = config.gold_contract_version or "1.1.0"
    if stage is None and version in {"1.6.0", "1.7.0", "2.0.0"}:
        raise ValueError(f"Composite target {version} requires a classification stage")
    if not callable(getattr(storage, "merged_transaction_targets", None)):
        if stage is None:
            return
        raise ValueError(f"Composite target {version} requires a destination resolver")
    silver_table = MergeService._path_to_table_name(config.merge.output_silver_path)
    gold_table = MergeService._path_to_table_name(config.merge.output_gold_path)

    def validate(targets: MergedTransactionTargets) -> None:
        assert_composite_target_table_compatibility(
            silver_path=Path(targets.silver_uri),
            gold_path=Path(targets.gold_uri),
            gold_contract_version=version,
        )

    validate(storage.merged_transaction_targets(silver_table, gold_table))
    if stage is not None:
        stage.bind_destination_validator(validate)


__all__ = [
    "CompositeGoldSchemaResolver",
    "CompositeTargetClassificationContext",
    "build_composite_merge_service",
]
