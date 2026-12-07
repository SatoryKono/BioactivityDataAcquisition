"""Batch-executor assembly helpers for pipeline builder facade."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from bioetl.application.core.wiring.runtime import (
    BatchProcessingComponents,
    CheckpointRuntimeService,
)

from bioetl.application.services.dq.disabled_gold_filter import (
    DisabledGoldFilterService,
)

from typing import Any, TYPE_CHECKING, cast

from bioetl.application.core.batch_execution.state_service import (
    BatchExecutionStateService,
)
from bioetl.application.core.wiring.runtime import (
    BatchExecutionFSM,
    BatchExecutor,
    BatchExecutorDependencies,
    BatchExtractionLoopService,
    GoldFilterCallback,
)
from bioetl.composition.bootstrap_contexts import PipelineCallbacksContext
from bioetl.composition.factories.services.pipeline_processing import (
    build_components_and_processing_service,
)
from bioetl.composition.factories.services.pipeline_record_processor_builder import (
    build_record_processor_config_and_validator,
)
from bioetl.composition.factories.services.runtime_managers import (
    build_runtime_managers,
)
from bioetl.domain.error_classifier import ErrorClassifier
from bioetl.domain.observability_contract import normalize_observability_pipeline_label
from bioetl.infrastructure.validation import ContractAwareGoldValidator

if TYPE_CHECKING:
    import pyarrow as pa
    from bioetl.application.observability.domain_event_emitter import (
        DomainEventEmitterProtocol,
    )
    from bioetl.domain.config import MemoryConfig
    from bioetl.domain.ports import BatchIdGeneratorPort, MemoryMonitorPort, TracingPort
    from bioetl.domain.types import GoldSchemaType
    from bioetl.application.core.wiring.runtime import (
        BasePipeline,
        BatchCheckpointRecoveryService,
        BatchExecutionRunService,
        BatchMemoryManagerService,
        BatchProcessingService,
        BatchProgressService,
        ShutdownSignal,
    )


BatchProcessingComponentsFactory = Callable[..., BatchProcessingComponents]


@dataclass(frozen=True, slots=True)
class BatchExecutorBuildRequest:
    """Canonical input bundle for batch-executor construction."""

    pipeline: BasePipeline
    callbacks: PipelineCallbacksContext
    silver_schema: pa.Schema | None
    gold_schema: GoldSchemaType
    checkpoint_manager: CheckpointRuntimeService
    shutdown_signal: ShutdownSignal
    create_batch_processing_components_fn: BatchProcessingComponentsFactory
    strict_gold_validation: bool = True
    lock_validator: Callable[[], Awaitable[bool]] | None = None
    tracer: TracingPort | None = None
    memory_monitor: MemoryMonitorPort | None = None
    memory_config: MemoryConfig | None = None
    bronze_output_path: str | None = None
    silver_output_path: str | None = None
    gold_output_path: str | None = None
    flat_structure: bool = False
    batch_id_factory: BatchIdGeneratorPort | None = None
    domain_event_emitter: DomainEventEmitterProtocol | None = None


def create_batch_executor_from_pipeline(
    request: BatchExecutorBuildRequest,
) -> BatchExecutor:
    """Create BatchExecutor from pipeline using delegated component factories."""
    gold_filter = _resolve_gold_filter(
        pipeline=request.pipeline,
        callbacks=request.callbacks,
    )
    processor_config, gold_validator = build_record_processor_config_and_validator(
        pipeline=request.pipeline,
        silver_schema=request.silver_schema,
        gold_schema=request.gold_schema,
        strict_gold_validation=request.strict_gold_validation,
        bronze_output_path=request.bronze_output_path,
        silver_output_path=request.silver_output_path,
        gold_output_path=request.gold_output_path,
        flat_structure=request.flat_structure,
        gold_validator_factory=ContractAwareGoldValidator,
    )
    runtime_managers = build_runtime_managers(
        pipeline=request.pipeline,
        processor_config=processor_config,
        checkpoint_manager=request.checkpoint_manager,
        memory_monitor=request.memory_monitor,
        memory_config=request.memory_config,
        tracer=request.tracer,
        batch_id_factory=request.batch_id_factory,
    )
    (
        memory_manager,
        tracing_manager,
        effective_batch_id_factory,
        progress_service,
        checkpoint_recovery_service,
        execution_run_service,
    ) = runtime_managers
    _, batch_processing_service = build_components_and_processing_service(
        pipeline=request.pipeline,
        processor_config=processor_config,
        error_classifier=ErrorClassifier(),
        callbacks=request.callbacks,
        gold_filter=gold_filter,
        gold_validator=gold_validator,
        tracer=request.tracer,
        domain_event_emitter=request.domain_event_emitter,
        lock_validator=request.lock_validator,
        tracing_manager=tracing_manager,
        batch_id_factory=effective_batch_id_factory,
        create_batch_processing_components_fn=(
            request.create_batch_processing_components_fn
        ),
    )
    deps = _build_batch_executor_dependencies(
        pipeline=request.pipeline,
        shutdown_signal=request.shutdown_signal,
        memory_manager=memory_manager,
        progress_service=progress_service,
        checkpoint_recovery_service=checkpoint_recovery_service,
        execution_run_service=execution_run_service,
        batch_processing_service=batch_processing_service,
    )
    return BatchExecutor(
        services=request.pipeline.services,
        context=request.pipeline.context,
        config=processor_config,
        dependencies=deps,
        batch_size=request.pipeline.config.batch_size,
        checkpoint_interval=request.pipeline.config.checkpoint_interval,
    )


def _resolve_gold_filter(
    *,
    pipeline: BasePipeline,
    callbacks: PipelineCallbacksContext,
) -> GoldFilterCallback:
    """Resolve the effective gold filter based on runtime skip configuration."""
    if pipeline.runtime.skip_gold:
        _emit_gold_lifecycle_state(
            metrics=pipeline.services.metrics,
            pipeline_name=pipeline.config.pipeline_name,
            table_name=_resolve_effective_gold_table(pipeline),
            state="disabled",
        )
        return DisabledGoldFilterService()
    return callbacks.gold_filter


def _resolve_effective_gold_table(pipeline: BasePipeline) -> str:
    """Resolve Gold table name without assuming test doubles implement properties."""
    configured = getattr(pipeline.config, "effective_gold_table", None)
    if configured:
        return str(configured)
    table_config = getattr(pipeline.config, "table", None)
    gold_table = getattr(table_config, "gold_table", None)
    if gold_table:
        return str(gold_table)
    return f"{pipeline.config.provider}.{pipeline.config.entity_type}"


def _emit_gold_lifecycle_state(
    *,
    metrics: object,
    pipeline_name: str,
    table_name: str,
    state: str,
) -> None:
    """Emit bounded Gold lifecycle state through MetricsPort."""
    increment = getattr(metrics, "increment_counter", None)
    if not callable(increment):
        return
    increment(
        "bioetl_gold_lifecycle_state_total",
        1,
        labels={
            "pipeline": normalize_observability_pipeline_label(pipeline_name),
            "table": normalize_observability_pipeline_label(table_name),
            "state": state,
        },
    )


def _build_batch_executor_dependencies(
    *,
    pipeline: BasePipeline,
    shutdown_signal: ShutdownSignal,
    memory_manager: BatchMemoryManagerService,
    progress_service: BatchProgressService,
    checkpoint_recovery_service: BatchCheckpointRecoveryService,
    execution_run_service: BatchExecutionRunService,
    batch_processing_service: BatchProcessingService,
) -> BatchExecutorDependencies:
    """Create the runtime dependency bundle for BatchExecutor."""
    execution_state_service = BatchExecutionStateService()
    extraction_loop_service = BatchExtractionLoopService(
        batch_processing_service=batch_processing_service,
        shutdown_signal=shutdown_signal,
        memory_manager=memory_manager,
        progress_service=progress_service,
        checkpoint_recovery_service=checkpoint_recovery_service,
        checkpoint_interval=pipeline.config.checkpoint_interval
        or BatchExecutor.DEFAULT_CHECKPOINT_INTERVAL,
    )
    return BatchExecutorDependencies(
        memory_manager=memory_manager,
        execution_run_service=execution_run_service,
        extraction_loop_service=extraction_loop_service,
        execution_state_service=cast(
            Any, execution_state_service
        ),  # Any: builder protocol compatibility
        processing_port=batch_processing_service,
        terminal_exposure=batch_processing_service.record_terminal_exposure,
        fsm=BatchExecutionFSM(),
    )


__all__ = ["create_batch_executor_from_pipeline"]
