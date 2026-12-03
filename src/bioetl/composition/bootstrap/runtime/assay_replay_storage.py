"""Create the storage bundle for a replay's recorded run."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
from bioetl.domain.ports.noop import NoOpMetrics, NoOpTracing
from bioetl.domain.types import RunID, RunType
from bioetl.domain.value_objects.run_context import RunContext

if TYPE_CHECKING:
    from bioetl.application.composite.merger_orchestration import MergeExecutionRequest
    from bioetl.composition.factories.storage import StorageBundle
    from bioetl.domain.composite import CompositeConfig
    from bioetl.domain.ports import LoggerPort
    from bioetl.infrastructure.config.settings_api import Settings


def bootstrap_replay_storage(
    config: CompositeConfig,
    request: MergeExecutionRequest,
    settings: Settings,
    logger: LoggerPort,
) -> StorageBundle:
    """Build replay writers using the original request identity and timestamp."""
    assert request.metadata_timestamp is not None
    return bootstrap_storage_adapter(
        run_context=RunContext(
            run_id=RunID(UUID(request.run_id)),
            run_type=RunType.REBUILD,
            started_at=request.metadata_timestamp,
            pipeline_name=config.name,
            provider="composite",
            entity=config.name.removeprefix("composite_"),
        ),
        logger=logger,
        metrics=NoOpMetrics(),
        tracing=NoOpTracing(),
        settings=settings,
    )
