"""Pipeline runner orchestration service."""

from __future__ import annotations

import signal
import threading
from asyncio import CancelledError
from collections.abc import Callable, Generator
from contextlib import contextmanager
from types import FrameType
from typing import TYPE_CHECKING, cast

from bioetl.application.core._runner_dependency_support import (
    PipelineRunnerDependencies,
)
from bioetl.application.core._runner_finalize import _RUN_FAILURE_EXCEPTIONS
from bioetl.application.core._runner_support import PipelineRunnerSupportMixin
from bioetl.application.core.lifecycle.shutdown import (
    PipelineShutdownError,
    ShutdownReason,
)
from bioetl.application.core.pipeline_span_lifecycle import (
    _TracingProvider,
    build_pipeline_span_attributes,
    start_current_span,
)
from bioetl.application.core.runner_flow import record_run_failed, record_run_started
from bioetl.application.services.export_lineage.debug_export_service import (
    DebugExportResult,
)
from bioetl.application.services.lineage.manifest_successor import (
    bind_manifest_successor_observer,
)
from bioetl.domain.exceptions.pipeline_shutdown import CheckpointedShutdownError
from bioetl.domain.run_reports.context import get_stage_accounting
from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from opentelemetry.trace import Span

    from bioetl.application.core.base import BasePipeline
    from bioetl.application.core.lifecycle.shutdown import ShutdownSignal
    from bioetl.application.core.pipeline_observability_service_protocols import (
        PipelineRunnerServicesProtocol,
    )
    from bioetl.application.services.control_plane.ledger.service import (
        RunLedgerService,
    )
    from bioetl.domain.config import PipelineConfig, RuntimeConfig
    from bioetl.domain.context import PipelineContext, PipelineRunContext
    from bioetl.domain.ports import (
        ContractEvidenceRecorderPort,
        LoggerPort,
        TracingPort,
    )

__all__ = ["PipelineRunner", "PipelineRunnerDependencies"]

_active_shutdown_signals: list[ShutdownSignal] = []
_previous_signal_handlers: dict[
    signal.Signals, Callable[[int, FrameType | None], object] | int | None
] = {}
_signal_received = False


def _handle_shutdown_signal(signum: int, frame: object) -> None:
    global _signal_received
    if _signal_received:
        raise KeyboardInterrupt
    _signal_received = True
    reason = (
        ShutdownReason.SIGNAL_SIGINT
        if signum == signal.SIGINT
        else ShutdownReason.SIGNAL_SIGTERM
    )
    for shutdown_signal in tuple(_active_shutdown_signals):
        shutdown_signal.request(reason=reason)


class PipelineRunner(PipelineRunnerSupportMixin):
    """Run the pipeline lifecycle while preserving stage and observer seams."""

    def __init__(
        self,
        config: PipelineConfig,
        runtime: RuntimeConfig,
        services: PipelineRunnerServicesProtocol,
        context: PipelineContext,
        dependencies: PipelineRunnerDependencies,
        *,
        pipeline: BasePipeline | None = None,
        tracer: TracingPort | None = None,
        logger: LoggerPort | None = None,
    ) -> None:
        """Initialize runner collaborators and enforce explicit tracer injection."""
        self._config = config
        self._runtime = runtime
        self._services = services
        self._context = context
        self._executor = dependencies.executor
        self._checkpoint_manager = dependencies.checkpoint_manager
        self._shutdown_signal = dependencies.shutdown_signal
        self._logger = logger or context.logger
        self._pipeline = pipeline
        if tracer is None:
            raise TypeError(
                "PipelineRunner requires explicit tracer injection. "
                "Build NoOpTracing in composition or test support when needed."
            )
        self._tracer = tracer
        self._lock_runtime_service = dependencies.lock_runtime_service
        self._preflight_service = dependencies.preflight
        self._postrun_service = dependencies.postrun
        self._lifecycle_service = dependencies.lifecycle_service
        self._observer = dependencies.observer
        self._run_ledger_service: RunLedgerService | None = None
        self._contract_evidence_recorder: ContractEvidenceRecorderPort | None = None
        self._contract_evidence_context: PipelineRunContext | None = None

    @property
    def logger(self) -> LoggerPort:
        return self._logger

    @property
    def shutdown_signal(self) -> ShutdownSignal:
        return self._shutdown_signal

    @property
    def run_id(self) -> str:
        return str(self._context.run_id)

    @property
    def manifest_id(self) -> str | None:
        if self._run_ledger_service is not None:
            return self._run_ledger_service.manifest_id
        if self._contract_evidence_context is not None:
            return self._contract_evidence_context.manifest_id
        manifest_id = getattr(self._context, "manifest_id", None)
        return None if manifest_id is None else str(manifest_id)

    @property
    def services(self) -> PipelineRunnerServicesProtocol:
        return self._services

    def attach_run_ledger_service(self, service: RunLedgerService) -> None:
        """Attach the run-ledger writer used after lock acquisition."""
        self._run_ledger_service = service
        bind_manifest_successor_observer(self, service)
        service.manifest_successor_callbacks.append(self._update_manifest_context)
        service.manifest_successor_callbacks.append(
            self._checkpoint_manager.update_manifest
        )

    def attach_contract_evidence_recorder(
        self,
        recorder: ContractEvidenceRecorderPort,
        *,
        launch_context: PipelineRunContext | None = None,
    ) -> None:
        """Attach the post-lock contract-evidence finalizer."""
        self._contract_evidence_recorder = recorder
        self._contract_evidence_context = launch_context

    @property
    def execution_metrics(self) -> dict[str, int]:
        gold_excluded = getattr(self._executor, "records_gold_excluded_by_contract", 0)
        gold_excluded = gold_excluded if isinstance(gold_excluded, int) else 0
        metrics = {
            "records_fetched": int(self._executor.records_fetched),
            "records_bronze": int(self._executor.records_bronze),
            "records_silver": int(self._executor.records_silver),
            "records_gold": int(self._executor.records_gold),
            "records_gold_excluded_by_contract": gold_excluded,
            "records_quarantined": int(self._executor.records_quarantined),
            "records_filtered_out": int(self._executor.records_filtered_out),
        }
        accounting = get_stage_accounting()
        if accounting is not None:
            metrics.update(accounting.measured_record_metrics())
        return metrics

    def _debug_export_result(self) -> DebugExportResult | None:
        result = getattr(self._executor, "debug_export_result", None)
        return result if isinstance(result, DebugExportResult) else None

    @property
    def debug_export_uri(self) -> str | None:
        result = self._debug_export_result()
        return None if result is None else result.root_path

    @property
    def debug_export_hash(self) -> str | None:
        result = self._debug_export_result()
        return None if result is None else result.debug_export_hash

    @property
    def execution_diagnostics(self) -> JsonDict:
        diagnostics = getattr(self._executor, "execution_diagnostics", {})
        return diagnostics if isinstance(diagnostics, dict) else {}

    @contextmanager
    def _pipeline_span(self) -> Generator[Span, None, None]:
        with start_current_span(
            tracing=cast(_TracingProvider, self._tracer),
            tracer_name="bioetl.runner",
            span_name="pipeline.run",
            attributes=build_pipeline_span_attributes(
                config=self._config,
                runtime=self._runtime,
                context=self._context,
            ),
        ) as span:
            yield span

    async def run(self) -> None:
        """Execute the pipeline and always finalize shutdown/telemetry cleanup."""
        with self._shutdown_handlers():
            await self._run_with_cleanup()

    @contextmanager
    def _shutdown_handlers(self) -> Generator[None, None, None]:
        """Temporarily translate process signals into a graceful stop request."""
        global _signal_received
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        first = not _active_shutdown_signals
        try:
            if first:
                _signal_received = False
                for sig in (signal.SIGINT, signal.SIGTERM):
                    _previous_signal_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_shutdown_signal)
            _active_shutdown_signals.append(self._shutdown_signal)
            yield
        finally:
            if self._shutdown_signal in _active_shutdown_signals:
                _active_shutdown_signals.remove(self._shutdown_signal)
            if not _active_shutdown_signals:
                for sig, handler in _previous_signal_handlers.items():
                    signal.signal(sig, handler)
                _previous_signal_handlers.clear()

    async def _run_with_cleanup(self) -> None:
        record_run_started(self)
        debug_export_status = "success"
        try:
            await self._run_pipeline_lifecycle()
        except (PipelineShutdownError, CancelledError) as exc:
            debug_export_status = "shutdown"
            self._record_terminal_shutdown()
            if isinstance(
                exc, CheckpointedShutdownError
            ) and self._shutdown_signal.reason not in (
                ShutdownReason.SIGNAL_SIGINT,
                ShutdownReason.SIGNAL_SIGTERM,
            ):
                raise PipelineShutdownError(str(exc), reason=exc.reason) from exc
            raise
        except _RUN_FAILURE_EXCEPTIONS as exc:
            debug_export_status = "failed"
            record_run_failed(self, exc)
            raise
        else:
            self._record_successful_completion()
        finally:
            # Guard each finalizer independently so cleanup still runs when
            # debug-export finalization fails (and vice versa).
            try:
                await self._finalize_debug_export(debug_export_status)
            except _RUN_FAILURE_EXCEPTIONS as error:
                self._logger.warning(
                    "debug_export_finalize_outer_failed",
                    error=str(error),
                    error_type=type(error).__name__,
                    run_id=str(self._context.run_id),
                )
            try:
                await self._cleanup_after_run()
            except _RUN_FAILURE_EXCEPTIONS as error:
                self._logger.warning(
                    "cleanup_after_run_failed",
                    error=str(error),
                    error_type=type(error).__name__,
                    run_id=str(self._context.run_id),
                )

    async def _run_pipeline_lifecycle(self) -> None:
        with self._pipeline_span(), self._observer:
            try:
                async with self._services, self._lock_runtime_service:
                    self._finalize_contract_evidence()
                    await self._run_managed_pipeline()
            finally:
                self._observer.capture_execution_metrics(self.execution_metrics)

    def _finalize_contract_evidence(self) -> None:
        """Write the immutable sidecar after lock acquire and before extract."""
        from bioetl.application.core._runner_finalize import finalize_contract_evidence

        finalize_contract_evidence(self)

    async def _finalize_debug_export(self, status: str) -> None:
        from bioetl.application.core._runner_finalize import finalize_debug_export

        await finalize_debug_export(self, status)
