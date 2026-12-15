"""Private support helpers for :mod:`bioetl.application.core.runner`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.application.core.data_sources.filtered import FilteredDataSource

if TYPE_CHECKING:
    from bioetl.application.core.batch_executor import BatchExecutor
    from bioetl.application.core.lifecycle.checkpoint_manager import (
        CheckpointRuntimeService,
    )
    from bioetl.application.core.lifecycle.lock_runtime_service import (
        LockRuntimeService,
    )
    from bioetl.application.core.lifecycle.shutdown import ShutdownSignal
    from bioetl.application.core.postrun.service import PostrunService
    from bioetl.application.core.preflight.service import PreflightService
    from bioetl.application.core.runner_flow import _PipelineRunnerFlowHostProtocol
    from bioetl.application.observability.observer import PipelineObserver
    from bioetl.application.services.medallion.medallion_lifecycle import (
        MedallionLifecycleService,
    )
    from bioetl.domain.types.checkpoint_metadata import CheckpointMetadata


@dataclass(frozen=True, slots=True)
class PipelineRunnerDependencies:
    """Grouped collaborators for PipelineRunner."""

    executor: BatchExecutor
    checkpoint_manager: CheckpointRuntimeService
    lock_runtime_service: LockRuntimeService
    preflight: PreflightService
    postrun: PostrunService
    lifecycle_service: MedallionLifecycleService
    observer: PipelineObserver
    shutdown_signal: ShutdownSignal

    @property
    def lock_manager(self) -> LockRuntimeService:
        """Legacy alias retained while callers migrate to runtime-service naming."""
        return self.lock_runtime_service


async def load_runner_checkpoint(
    checkpoint_manager: CheckpointRuntimeService,
) -> CheckpointMetadata | dict[str, object] | None:
    """Load checkpoint with the current execution metadata."""
    return await checkpoint_manager.load_checkpoint(
        current_metadata=checkpoint_manager.current_metadata
    )


def bind_filtered_checkpoint(
    host: _PipelineRunnerFlowHostProtocol,
    metadata: CheckpointMetadata | dict[str, object] | None,
    offset: int,
) -> None:
    """Keep a persisted filtered offset out of incompatible or unfiltered runs."""
    context = (
        metadata.get("run_context")
        if isinstance(metadata, dict)
        else getattr(metadata, "run_context", None)
    )
    saved = context.get("filtered_id_cursor") if isinstance(context, dict) else None
    source = getattr(host._services, "data_source", None)
    cursor = None
    if isinstance(source, FilteredDataSource):
        cursor = source.prepare_filter_resume(
            offset=offset,
            saved=saved,
            limit=host._runtime.limit,
            query=host._runtime.query,
        )
        host._checkpoint_manager.bind_filtered_checkpoint(
            cursor.checkpoint if cursor else None
        )
    if saved is not None and cursor is None:
        raise ValueError(
            "Filtered checkpoint cannot resume without its original ID filter"
        )


def extract_checkpoint_offset(
    checkpoint_meta: CheckpointMetadata | dict[str, object] | None,
) -> int | None:
    """Extract persisted record offset from checkpoint metadata."""
    if checkpoint_meta is None:
        return None
    if not isinstance(checkpoint_meta, dict):
        return int(checkpoint_meta.records_processed)
    raw_records = checkpoint_meta.get("records_processed")
    return raw_records if isinstance(raw_records, int) else None
