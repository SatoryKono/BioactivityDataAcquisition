"""Stage execution helpers for CompositePipelineRunner."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.composite.runner_pkg.runner_merge_stage_mixin import (
    CompositeRunnerMergeStageMixin,
)
from bioetl.application.composite.runner_pkg.runner_stage_completion_mixin import (
    _CompositeRunnerStageCompletionMixin,
)
from bioetl.application.composite.runner_pkg.runner_stage_enrichment_mixin import (
    _CompositeRunnerStageEnrichmentMixin,
)
from bioetl.application.composite.runner_pkg.runner_stage_execution_mixin import (
    _CompositeRunnerStageExecutionMixin,
)
from bioetl.application.composite.runner_pkg.runner_stage_support_mixin import (
    _CompositeRunnerStageSupportMixin,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import polars as pl

    from bioetl.application.composite.coordinator import EnrichmentCoordinatorService
    from bioetl.application.composite.dependency_coordinator import (
        DependencyCoordinatorService,
    )
    from bioetl.application.composite.runtime_models import CompositeMergerProtocol
    from bioetl.domain.ports import ExecutionMetricsRunnerPort

__all__ = ["CompositeRunnerStageMixin"]


class CompositeRunnerStageMixin(
    _CompositeRunnerStageExecutionMixin,
    _CompositeRunnerStageCompletionMixin,
    CompositeRunnerMergeStageMixin,
    _CompositeRunnerStageEnrichmentMixin,
    _CompositeRunnerStageSupportMixin,
):
    """Stage orchestration composed with merge helpers (ARCH-REF-R2 / #7729)."""

    # Stage dependencies assigned by bind_runner_dependencies.
    _coordinator: EnrichmentCoordinatorService
    _dependency_coordinator: DependencyCoordinatorService | None
    _enricher_runner_factory: Callable[[str, pl.DataFrame], ExecutionMetricsRunnerPort]
    _dependencies_runner_factory: (
        Callable[[str, pl.DataFrame], ExecutionMetricsRunnerPort] | None
    )
    _merger: CompositeMergerProtocol
