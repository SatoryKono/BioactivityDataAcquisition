"""Use-case service for building pipeline run options and execution context."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, TypeVar, cast
from uuid import UUID

from bioetl.domain.context import (
    CachedBronzeContext,
    InputFilterContext,
    PipelineRunContext,
    VacuumSettings,
)
from bioetl.domain.types import ExecutionContext, RunID, RunType

__all__ = [
    "PipelineRunContextService",
]


if TYPE_CHECKING:
    from bioetl.application.services.execution.pipeline_runner_models import RunOptions


TOptions = TypeVar("TOptions")


class PipelineRunContextService:
    """Builds effective run options and PipelineRunContext for runner assembly."""

    def merge_options(
        self,
        *,
        options: TOptions | None,
        dry_run: bool,
        default_options_factory: Callable[[bool], TOptions],
    ) -> TOptions:
        """Merge explicit options with command-level flags.

        Args:
            options: Pre-built options object to use as-is, or None to use defaults.
            dry_run: CLI-level dry_run flag passed to the default options factory
                when options is None.
            default_options_factory: Callable that produces a default options instance
                from the dry_run flag.

        Returns:
            The provided options if not None, otherwise a default options instance.
        """
        if options is not None:
            return options
        return default_options_factory(dry_run)

    def build_context(
        self,
        *,
        pipeline_name: str,
        run_id: RunID,
        options: RunOptions,
        started_at: datetime,
    ) -> PipelineRunContext:
        """Build PipelineRunContext from run options.

        Args:
            pipeline_name: Identifier string for the pipeline being executed.
            run_id: Unique run identifier for this execution.
            options: RunOptions controlling run behaviour (type, filters, vacuum, etc.).

        Returns:
            PipelineRunContext assembled from the provided options and context fields.
        """
        input_filter = self._build_input_filter(options)
        vacuum = VacuumSettings(
            enabled=options.vacuum_after_run,
            retention_days=(
                7
                if options.vacuum_retention_days is None
                else options.vacuum_retention_days
            ),
        )
        cached_bronze = self._build_cached_bronze(options)

        return PipelineRunContext.create(
            pipeline_name=pipeline_name,
            run_id=run_id,
            run_type=RunType(options.run_type),
            started_at=started_at,
            replay_of_run_id=options.replay_of_run_id,
            replay_of_manifest_id=options.replay_of_manifest_id,
            resume_run_id=options.resume_run_id,
            resume_manifest_id=options.resume_manifest_id,
            resume=options.resume,
            start_offset=options.start_offset,
            limit=options.limit,
            dry_run=options.dry_run,
            ignore_yaml_filter=options.ignore_yaml_filter,
            skip_gold=options.skip_gold,
            execution_context=ExecutionContext(options.execution_context),
            input_filter=input_filter,
            vacuum=vacuum,
            log_level=options.log_level,
            cached_bronze=cached_bronze,
            exact_replay=options.exact_replay,
            required_persistence_profile=options.required_persistence_profile,
            required_persistence_profile_opt_down=(
                str(options.required_persistence_profile or "").strip()
                == "degraded_observable"
            ),
            tracing_enabled_override=options.enable_tracing,
            stereo_overrides=options.stereo_overrides,
            debug_export_enabled=options.debug_export_enabled,
            debug_export_formats=tuple(options.debug_export_formats or ()),
            debug_export_dir=options.debug_export_dir,
            workflow_id=options.workflow_id or "standalone",
            workflow_run_id=options.workflow_run_id,
            workflow_name=options.workflow_name,
            workflow_step_id=options.workflow_step_id,
        )

    def _build_input_filter(self, options: RunOptions) -> InputFilterContext:
        """Resolve input filter mode from options."""
        if options.use_cached_bronze or options.exact_replay:
            _validate_cached_selector(options)
        if options.multi_filter_ids:
            return InputFilterContext.from_multi_ids(
                multi_filter_ids=options.multi_filter_ids
            )
        if options.input_csv:
            return InputFilterContext.from_csv(
                source_path=options.input_csv,
                column_name=options.filter_column or "",
                filter_field=options.filter_field or "",
                fallback_column=options.fallback_column,
            )
        if options.filter_ids:
            return InputFilterContext.from_ids(
                filter_ids=options.filter_ids,
                filter_field=options.filter_field or "doi",
                fallback_mapping=options.fallback_mapping,
            )
        return InputFilterContext.disabled()

    def _build_cached_bronze(self, options: RunOptions) -> CachedBronzeContext:
        """Resolve cached Bronze context from options."""
        if (
            options.exact_replay
            and not options.use_cached_bronze
            and options.replay_of_run_id is None
            and options.replay_of_manifest_id is None
        ):
            raise ValueError(
                "exact replay currently requires --use-cached-bronze or "
                "replay_of_run_id/replay_of_manifest_id with published "
                "snapshot-backed Bronze inputs"
            )
        if options.use_cached_bronze:
            return CachedBronzeContext.from_options(
                path=options.cached_bronze_path,
                date=options.cached_bronze_date,
            )
        return CachedBronzeContext.disabled()


def _validate_cached_selector(options: RunOptions) -> None:
    """Prevent empty or mixed selectors from falling through to snapshot reads."""
    if options.multi_filter_ids is not None:
        raise ValueError("Cached Bronze does not support multi-field IDs")
    if options.filter_ids is None:
        return
    if not options.filter_ids or not all(options.filter_ids):
        raise ValueError("Cached Bronze requires nonempty direct IDs")
    if options.input_csv:
        raise ValueError("Cannot combine cached direct IDs with CSV")


def resolve_effective_run_id(
    *,
    run_id: UUID | None,
    options: RunOptions,
    run_id_factory: Callable[[], RunID | UUID | str],
) -> RunID:
    if run_id is not None:
        return cast(RunID, run_id)
    if options.exact_replay:
        raise ValueError("exact replay requires explicit run_id")
    generated_run_id = run_id_factory()
    if isinstance(generated_run_id, UUID):
        return cast(RunID, generated_run_id)
    return cast(RunID, UUID(str(generated_run_id)))


def missing_run_id_factory() -> RunID:
    raise RuntimeError("pipeline run_id_factory must be supplied by composition root")
