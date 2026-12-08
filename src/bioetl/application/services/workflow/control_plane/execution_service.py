"""Workflow-owned orchestration with manifest, ledger, state, and locking."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from typing import cast

from bioetl.application.services.control_plane.workflow.ledger_service import (
    WorkflowLedgerService,
)
from bioetl.application.services.control_plane.workflow.manifest_service import (
    WorkflowManifestService,
)
from bioetl.application.services.run_reports.observations import (
    bind_run_observations,
    reset_run_observations,
)
from bioetl.application.services.target_runtime.scope import (
    TARGET_CLASSIFICATION_DEPENDENCY_KEY,
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.application.services.workflow.control_plane._execution_resume_support import (
    load_resume_manifest,
    load_resume_state,
)
from bioetl.application.services.workflow.control_plane.execution_incremental_metadata import (
    extract_incremental_metadata,
)
from bioetl.application.services.workflow.control_plane.execution_preparation import (
    prepare_workflow_execution,
)
from bioetl.application.services.workflow.control_plane.execution_preparation_incremental import (
    _apply_incremental_offset,
)
from bioetl.application.services.workflow.control_plane.execution_recording import (
    WorkflowExecutionRecorder,
    record_step_completed,
    record_step_started,
    record_transform_commit,
    record_workflow_finished,
    record_workflow_started,
)
from bioetl.application.services.workflow.control_plane.mutation_plan import (
    WorkflowMutationSpec,
    build_workflow_mutation_plan,
)
from bioetl.application.services.workflow.control_plane.selected_snapshot_resume import (
    SelectedSnapshotResumeOptions,
    restore_selected_snapshot_outputs,
)
from bioetl.application.services.workflow.workflow_runner_service import (
    WorkflowRunExecutionResult,
    WorkflowRunnerService,
    WorkflowStepExecutionResult,
)
from bioetl.domain.control_plane import WorkflowExecutionState, WorkflowManifest
from bioetl.domain.ports import (
    LockPort,
    WorkflowExecutionStatePort,
    WorkflowLedgerPort,
)
from bioetl.domain.types import RunID
from bioetl.domain.workflow import WorkflowConfig

__all__ = ["WorkflowExecutionService", "WorkflowLedgerFactory"]

WorkflowLedgerFactory = Callable[
    [WorkflowLedgerPort, WorkflowManifest],
    WorkflowLedgerService,
]


def _missing_run_id_factory() -> RunID:
    raise RuntimeError("workflow run_id_factory must be supplied by composition root")


def _missing_now_factory() -> datetime:
    raise RuntimeError("workflow now_factory must be supplied by composition root")


@dataclass(slots=True)
class WorkflowExecutionService:
    """Orchestrate workflow execution around durable control-plane artifacts."""

    workflow_runner: WorkflowRunnerService
    manifest_service: object
    workflow_ledger_port: WorkflowLedgerPort
    workflow_ledger_factory: WorkflowLedgerFactory
    workflow_state_port: WorkflowExecutionStatePort
    workflow_lock_port: LockPort
    now_factory: Callable[[], datetime] = field(
        default_factory=lambda: _missing_now_factory
    )
    run_id_factory: Callable[[], RunID] = _missing_run_id_factory
    dependency_preflight: (
        Callable[
            [WorkflowConfig, dict[str, object], WorkflowMutationSpec], dict[str, object]
        ]
        | None
    ) = None

    async def run_workflow(
        self,
        config: WorkflowConfig,
        *,
        launch_context: dict[str, object] | None = None,
        resume_last: bool = False,
        resume_manifest_id: str | None = None,
        resume_run_id: RunID | str | None = None,
        force_steps: tuple[str, ...] = (),
        repair_steps: tuple[str, ...] = (),
        incremental: bool = False,
    ) -> WorkflowRunExecutionResult:
        """Execute a workflow with durable manifest, ledger, state, and lock."""
        resolved_launch_context = _resolve_launch_context(
            launch_context=launch_context,
            resume_last=resume_last,
            resume_manifest_id=resume_manifest_id,
            resume_run_id=resume_run_id,
            force_steps=force_steps,
            repair_steps=repair_steps,
        )
        lock_key = _workflow_lock_key(config)
        lock_owner_id = self.run_id_factory()
        await _acquire_workflow_lock(
            lock_port=self.workflow_lock_port,
            lock_key=lock_key,
            workflow_name=config.name,
            owner_id=lock_owner_id,
        )
        # RF-004: one observation scope through prepare (create_manifest register)
        # → runner finalize/report so registration soft-failures are not dropped.
        observation_token = bind_run_observations()
        dependency_token = None
        try:
            try:
                resume_state = _restore_workflow_target_dependency(
                    service=self,
                    config=config,
                    launch_context=resolved_launch_context,
                    resume_requested=bool(
                        resume_last or resume_manifest_id or resume_run_id
                    ),
                )
                prepare_incremental = incremental
                if self.dependency_preflight is not None:
                    if incremental and resume_state is None:
                        config = _apply_incremental_offset(
                            config=config, workflow_state_port=self.workflow_state_port
                        )
                        prepare_incremental = False
                    mutation_plan = build_workflow_mutation_plan(
                        config,
                        resume_state,
                        force_steps=force_steps,
                        repair_steps=repair_steps,
                    )
                    resolved_launch_context.update(
                        self.dependency_preflight(
                            config, resolved_launch_context, mutation_plan
                        )
                    )
                binding = resolved_launch_context.get(
                    TARGET_CLASSIFICATION_DEPENDENCY_KEY
                )
                dependency_token = bind_target_classification_dependency(
                    binding if isinstance(binding, dict) else None
                )
                return await self._run_bound_workflow(
                    config=config,
                    resolved_launch_context=resolved_launch_context,
                    resume_last=resume_last,
                    resume_manifest_id=resume_manifest_id,
                    resume_run_id=resume_run_id,
                    force_steps=force_steps,
                    repair_steps=repair_steps,
                    prepare_incremental=prepare_incremental,
                    incremental=incremental,
                    lock_owner_id=lock_owner_id,
                )
            finally:
                if dependency_token is not None:
                    reset_target_classification_dependency(dependency_token)
                reset_run_observations(observation_token)
        finally:
            await self.workflow_lock_port.release(
                lock_key,
                lock_owner_id,
                exclusive=True,
            )

    async def _run_bound_workflow(
        self,
        *,
        config: WorkflowConfig,
        resolved_launch_context: dict[str, object],
        resume_last: bool,
        resume_manifest_id: str | None,
        resume_run_id: RunID | str | None,
        force_steps: tuple[str, ...],
        repair_steps: tuple[str, ...],
        prepare_incremental: bool,
        incremental: bool,
        lock_owner_id: RunID,
    ) -> WorkflowRunExecutionResult:
        prepared = prepare_workflow_execution(
            config=config,
            launch_context=resolved_launch_context,
            resume_last=resume_last,
            resume_manifest_id=resume_manifest_id,
            resume_run_id=resume_run_id,
            force_steps=force_steps,
            repair_steps=repair_steps,
            manifest_service=self.manifest_service,
            workflow_state_port=self.workflow_state_port,
            now_factory=self.now_factory,
            run_id_factory=lambda: lock_owner_id,
            incremental=prepare_incremental,
        )
        ledger = self.workflow_ledger_factory(
            self.workflow_ledger_port,
            prepared.manifest,
        )
        return await _run_locked_workflow(
            runner=self.workflow_runner,
            recorder=WorkflowExecutionRecorder(
                ledger=ledger,
                state_port=self.workflow_state_port,
                state=prepared.state,
            ),
            prepared_manifest=prepared.manifest,
            completed_step_ids=prepared.completed_step_ids,
            completed_transform_fingerprints=(
                prepared.completed_transform_fingerprints
            ),
            config=prepared.config,
            resumed=prepared.resumed,
            repair_steps=repair_steps,
            force_steps=force_steps,
            now_factory=self.now_factory,
            incremental=incremental
            or (prepared.resumed and "start_offset" in prepared.manifest.defaults),
        )

    def record_expected_pipeline_metrics(self, config: WorkflowConfig) -> None:
        """Record planned pipeline scopes for workflow-backed selectors."""
        self.workflow_runner.record_expected_pipeline_metrics(config)


def _restore_workflow_target_dependency(
    *,
    service: WorkflowExecutionService,
    config: WorkflowConfig,
    launch_context: dict[str, object],
    resume_requested: bool,
) -> WorkflowExecutionState | None:
    """Restore a pinned dependency before calculating the resume fingerprint."""
    if not resume_requested or service.dependency_preflight is None:
        return None
    state = load_resume_state(
        workflow_state_port=service.workflow_state_port,
        workflow_name=config.name,
        resume_manifest_id=(
            str(launch_context["resume_manifest_id"])
            if launch_context.get("resume_manifest_id")
            else None
        ),
        resume_run_id=(
            str(launch_context["resume_run_id"])
            if launch_context.get("resume_run_id")
            else None
        ),
    )
    manifest = load_resume_manifest(
        manifest_service=cast(WorkflowManifestService, service.manifest_service),
        latest_state=state,
    )
    stored_launch_context = manifest.to_dict()["launch_context"]
    if not isinstance(stored_launch_context, Mapping):
        raise ValueError("stored workflow launch context is not a mapping")
    stored = stored_launch_context.get(TARGET_CLASSIFICATION_DEPENDENCY_KEY)
    supplied = launch_context.get(TARGET_CLASSIFICATION_DEPENDENCY_KEY)
    if supplied is not None and supplied != stored:
        raise ValueError(
            "resume cannot replace the pinned target classification dependency"
        )
    if stored is not None:
        launch_context[TARGET_CLASSIFICATION_DEPENDENCY_KEY] = stored
    return state


def _resolve_launch_context(
    *,
    launch_context: dict[str, object] | None,
    resume_last: bool,
    resume_manifest_id: str | None,
    resume_run_id: RunID | str | None,
    force_steps: tuple[str, ...],
    repair_steps: tuple[str, ...],
) -> dict[str, object]:
    resolved_launch_context = dict(launch_context or {})
    resolved_launch_context["resume_last"] = resume_last
    resolved_launch_context["resume_manifest_id"] = resume_manifest_id
    resolved_launch_context["resume_run_id"] = (
        str(resume_run_id) if resume_run_id is not None else None
    )
    resolved_launch_context["force_steps"] = list(force_steps)
    resolved_launch_context["repair_steps"] = list(repair_steps)
    return resolved_launch_context


def _workflow_lock_key(config: WorkflowConfig) -> str:
    return f"workflow:{config.name}"


async def _acquire_workflow_lock(
    *,
    lock_port: LockPort,
    lock_key: str,
    workflow_name: str,
    owner_id: RunID,
) -> None:
    token = await lock_port.acquire(
        lock_key,
        owner_id,
        wait=False,
        exclusive=True,
    )
    if token is None:
        raise RuntimeError(
            f"Workflow '{workflow_name}' is already running inside the current "
            "local runtime boundary"
        )


async def _run_locked_workflow(
    *,
    runner: WorkflowRunnerService,
    recorder: WorkflowExecutionRecorder,
    prepared_manifest: WorkflowManifest,
    completed_step_ids: frozenset[str],
    completed_transform_fingerprints: dict[str, str],
    config: WorkflowConfig,
    resumed: bool,
    repair_steps: tuple[str, ...],
    force_steps: tuple[str, ...],
    now_factory: Callable[[], datetime],
    incremental: bool = False,
) -> WorkflowRunExecutionResult:
    restored_outputs = (
        restore_selected_snapshot_outputs(config, recorder.state, completed_step_ids)
        if resumed
        else {}
    )
    if not resumed:
        recorder.ledger.record_manifest_created(prepared_manifest)
    record_workflow_started(
        recorder,
        resumed=resumed,
        repair_steps=repair_steps,
        force_steps=force_steps,
    )
    resume_options: SelectedSnapshotResumeOptions = {}
    if restored_outputs:
        resume_options["restored_step_outputs"] = restored_outputs
    held_failed_steps = {
        step.step_id: WorkflowStepExecutionResult(
            step_id=step.step_id,
            step_kind=step.step_kind,
            status=step.status,
            error_type=step.error_type,
            error_message=step.error_message,
        )
        for step in recorder.state.steps
        if step.step_id in completed_step_ids and step.status == "failed"
    }
    if held_failed_steps:
        resume_options["held_failed_steps"] = held_failed_steps
    result = await runner.run_workflow(
        config,
        workflow_run_id=str(prepared_manifest.workflow_run_id),
        manifest_id=prepared_manifest.manifest_id,
        execution_fingerprint=prepared_manifest.execution_fingerprint,
        resumed=resumed,
        completed_step_ids=completed_step_ids,
        completed_transform_fingerprints=completed_transform_fingerprints,
        step_started_callback=partial(record_step_started, recorder),
        step_completed_callback=partial(record_step_completed, recorder),
        transform_commit_callback=partial(record_transform_commit, recorder),
        created_at_factory=now_factory,
        **resume_options,
    )

    if incremental:
        last_offset, last_limit = extract_incremental_metadata(config)
        record_workflow_finished(
            recorder,
            result,
            completed_at=now_factory(),
            last_start_offset=last_offset,
            last_limit=last_limit,
        )
    else:
        record_workflow_finished(
            recorder,
            result,
            completed_at=now_factory(),
        )
    return replace(
        result,
        workflow_run_id=str(prepared_manifest.workflow_run_id),
        manifest_id=prepared_manifest.manifest_id,
        execution_fingerprint=prepared_manifest.execution_fingerprint,
        resumed=resumed,
    )
