# Host attrs/methods are initialized by concrete classes (PD2 W1 host surface).
"""Seed/dependency phase flows for composite runner stage orchestration."""

from __future__ import annotations

from bioetl.application.composite.checkpoint import (
    CompositeCheckpointState,
)
from bioetl.application.composite.runner_pkg.runner_stage_state_flow import (
    complete_seed_phase,
    fail_required_dependencies,
    find_required_failures,
    handle_seed_phase_exception,
    persist_failed_state,
    start_seed_phase,
    summarize_dependency_outcomes,
    transition_state_with_fsm_log,
)
from bioetl.application.composite.runner_pkg.runner_stage_support_types import (
    _CompositeRunnerStageSupportHostProtocol,
)
from bioetl.domain.composite.result import (
    DependencyResult,
    SeedResult,
)
from bioetl.domain.composite.state import CompositePipelineState

__all__ = ["_CompositeRunnerStageSupportFlowMixin"]


class _CompositeRunnerStageSupportFlowMixin:
    """Guards, transitions, and seed/dependency phase flows."""

    def _has_dependencies_configured(
        self: _CompositeRunnerStageSupportHostProtocol,
    ) -> bool:
        """Check if dependencies phase is configured and ready."""
        return bool(
            self._config.dependencies
            and self._dependency_coordinator
            and self._dependencies_runner_factory
        )

    def _find_required_failures(
        self: _CompositeRunnerStageSupportHostProtocol,
        results: dict[str, DependencyResult],
    ) -> list[str]:
        """Find required dependencies that failed."""
        return find_required_failures(self, results)

    def _transition_state_with_fsm_log(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
        to_state: CompositePipelineState,
        *,
        stage: str,
        validate: bool = True,
        recovery_reason: object = None,
        **transition_kwargs: object,
    ) -> CompositeCheckpointState:
        """Transition immutable state and emit FSM log entry.

        Keeps the validate -> with_state -> log choreography in one place while
        leaving checkpoint persistence order to the caller.
        """
        if recovery_reason is not None and not isinstance(recovery_reason, str):
            raise TypeError("recovery_reason must be a string or None")
        return transition_state_with_fsm_log(
            self,
            state,
            to_state,
            stage=stage,
            validate=validate,
            recovery_reason=recovery_reason,
            **transition_kwargs,
        )

    async def _persist_failed_state(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
        *,
        stage: str,
        error: str,
    ) -> CompositeCheckpointState:
        """Transition to FAILED and persist the checkpoint via the shared safe seam."""
        return await persist_failed_state(
            self,
            state,
            stage=stage,
            error=error,
        )

    async def _start_seed_phase(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
    ) -> CompositeCheckpointState:
        """Transition checkpoint/FSM to SEED_RUNNING and persist checkpoint."""
        return await start_seed_phase(self, state)

    async def _complete_seed_phase(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
        seed_result: SeedResult,
    ) -> CompositeCheckpointState:
        """Record successful seed completion and persist checkpoint."""
        return await complete_seed_phase(self, state, seed_result)

    async def _handle_seed_phase_exception(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
        error: Exception,
    ) -> None:
        """Handle seed-phase failure and persist FAILED checkpoint."""
        await handle_seed_phase_exception(self, state, error)

    async def _fail_required_dependencies(
        self: _CompositeRunnerStageSupportHostProtocol,
        state: CompositeCheckpointState,
        required_failed: list[str],
    ) -> None:
        """Persist dependency failure state when required dependencies fail."""
        await fail_required_dependencies(self, state, required_failed)

    @staticmethod
    def _summarize_dependency_outcomes(
        dependency_results: dict[str, DependencyResult],
    ) -> tuple[int, int]:
        """Return counts of successful and failed dependency executions."""
        return summarize_dependency_outcomes(dependency_results)
