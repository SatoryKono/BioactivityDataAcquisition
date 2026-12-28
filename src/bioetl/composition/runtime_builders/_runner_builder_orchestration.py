# Host/cast bridge residual; prefer Protocol self when rewriting module.
"""Private orchestration helpers for runtime runner builder leaf module."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from bioetl.application.services.control_plane.ledger.service import RunLedgerService
from bioetl.composition.pipeline_runner_request import (
    PipelineCreateRunnerCore,
    PipelineCreateRunnerExtras,
    build_pipeline_create_runner_request,
)
from bioetl.composition.providers import ensure_providers_loaded
from bioetl.composition.registry_api import PipelineRegistry, create_registry
from bioetl.domain.control_plane.artifact_publication_policy import (
    validate_artifact_recorder_attachment as _validate_artifact_recorder_attachment,
)
from bioetl.composition.runtime_builders.ledger_collaborator import (
    attach_control_plane_collaborators,
)
from bioetl.domain.context import MISSING_RUNTIME_TIMESTAMP
from bioetl.domain.ports import PipelineControlPlaneArtifacts, PipelineFactoryPort
from bioetl.domain.types import ExecutionContext

if TYPE_CHECKING:
    from bioetl.application.ports.pipeline import PipelineRunnerProtocol
    from bioetl.composition.runtime_builders.runner_inputs import (
        RunnerInputs as _RunnerInputs,
    )
    from bioetl.domain.context import PipelineRunContext
    from bioetl.domain.ports import (
        ExecutionObservabilityPort,
        SettingsPort,
    )
    from bioetl.infrastructure.config.settings_api import Settings


@dataclass(frozen=True, slots=True)
class RunnerFactoryBootstrap:
    registry: PipelineRegistry
    factory: PipelineFactoryPort


def bootstrap_runner_factory(
    *,
    pipeline_name: str,
    registry: PipelineRegistry | None,
    create_registry_fn: Callable[[], PipelineRegistry] = create_registry,
    ensure_providers_loaded_fn: Callable[[], None] = ensure_providers_loaded,
    register_all_pipelines_fn: Callable[..., None],
) -> RunnerFactoryBootstrap:
    """Initialize registry once and resolve the canonical runner factory."""
    effective_registry = registry if registry is not None else create_registry_fn()
    ensure_providers_loaded_fn()
    register_all_pipelines_fn(registry=effective_registry)
    return RunnerFactoryBootstrap(
        registry=effective_registry,
        factory=effective_registry.get(pipeline_name).factory,
    )


def create_runner(
    *,
    factory: PipelineFactoryPort,
    ctx: PipelineRunContext,
    inputs: _RunnerInputs,
) -> PipelineRunnerProtocol:
    """Create the runtime runner from the registered factory seam."""
    request = build_pipeline_create_runner_request(
        core=PipelineCreateRunnerCore(
            run_id=ctx.run_id,
            runtime=inputs.runtime_config,
            started_at=getattr(ctx, "started_at", MISSING_RUNTIME_TIMESTAMP),
            settings=cast("SettingsPort", inputs.settings),
            observability=cast(
                "ExecutionObservabilityPort",
                inputs.observability,
            ),
        ),
        extras=PipelineCreateRunnerExtras(
            control_plane=PipelineControlPlaneArtifacts(
                manifest_id=getattr(ctx, "manifest_id", None),
                execution_fingerprint=getattr(ctx, "execution_fingerprint", None),
                config_hash=getattr(ctx, "config_hash", None),
                resolved_config_hash=getattr(ctx, "resolved_config_hash", None),
                effective_config_hash=getattr(ctx, "effective_config_hash", None),
                dq_contract_compatibility_hash=getattr(
                    ctx, "dq_contract_compatibility_hash", None
                ),
                effective_config_artifact_id=getattr(
                    ctx, "effective_config_artifact_id", None
                ),
                replay_of_run_id=getattr(ctx, "replay_of_run_id", None),
                replay_of_manifest_id=getattr(ctx, "replay_of_manifest_id", None),
                input_snapshot_fingerprint=getattr(
                    ctx, "input_snapshot_fingerprint", None
                ),
            ),
            # Enricher keys can be normalized or use title fallbacks. They describe
            # the join in the manifest, not a direct selector on raw snapshot rows.
            filter_config=(
                None
                if getattr(ctx, "execution_context", ExecutionContext.ISOLATED)
                == ExecutionContext.ENRICHER
                and inputs.cached_bronze.enabled
                else inputs.filter_config
            ),
            config=inputs.yaml_config,
            cached_bronze=inputs.cached_bronze,
        ),
    )
    return cast("PipelineRunnerProtocol", factory.create_runner(request))  # pyright: ignore[reportInvalidCast]


def attach_runner_control_plane_collaborators(
    *,
    runner: PipelineRunnerProtocol,
    required_profile: str,
    run_ledger_service: RunLedgerService | None,
    launch_context: PipelineRunContext | None = None,
    settings: Settings | None = None,
) -> None:
    """Attach optional control-plane collaborators and validate closure."""
    if run_ledger_service is None:
        _validate_artifact_recorder_attachment(
            required_profile=required_profile,
            candidate_count=0,
            attached_count=0,
            missing_attach_method_count=0,
            failed_count=0,
        )
        return
    attachment_result = attach_control_plane_collaborators(
        runner,
        run_ledger_service,
        launch_context=launch_context,
        settings=settings,
    )
    _validate_artifact_recorder_attachment(
        required_profile=required_profile,
        candidate_count=attachment_result.candidate_count,
        attached_count=attachment_result.attached_count,
        missing_attach_method_count=attachment_result.missing_attach_method_count,
        failed_count=attachment_result.failed_count,
    )
