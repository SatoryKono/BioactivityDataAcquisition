"""Private helpers for run-manifest creation orchestration support."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.application.services.control_plane.ledger import RunLedgerService
from bioetl.infrastructure.time import SystemClock
from bioetl.application.services.control_plane.manifest.service import (
    RunManifestCreateSpec,
)
from bioetl.composition.runtime_builders.run_manifest_support import (
    build_planned_artifacts,
)
from bioetl.composition.occurrence_identity import create_runtime_occurrence_id
from bioetl.composition.services.versioning import (
    CodeRevisionProvenance,
    get_pipeline_version,
)
from bioetl.composition.services.effective_config_serializer import (
    to_serializable_mapping,
)
from bioetl.domain.filtering.silver_filter_identity import (
    resolve_silver_filter_compatibility_mode,
)
from bioetl.domain.control_plane import ReplayCapability, RunSourceRef
from bioetl.composition.bootstrap.control_plane_store_builders import (
    create_run_ledger_store,
)

if TYPE_CHECKING:
    from bioetl.composition.runtime_builders.runner_inputs import RunnerInputs
    from bioetl.composition.runtime_builders._run_manifest_builder_policy import (
        ManifestReproducibilityContext,
    )
    from bioetl.composition.runtime_builders.run_manifest_contract_identity import (
        RunManifestContractIdentity,
    )
    from bioetl.domain.context import PipelineRunContext

_MISSING = object()


def read_attr(obj: object, attr_name: str, default: object = _MISSING) -> object:
    """Read an attribute while preserving absent versus explicit None."""
    if default is _MISSING:
        return getattr(obj, attr_name)
    return getattr(obj, attr_name, default)


@dataclass(frozen=True, slots=True)
class RunManifestCreateRequestInputs:
    ctx: PipelineRunContext
    inputs: RunnerInputs
    provider: str
    entity: str
    reproducibility_context: ManifestReproducibilityContext
    run_type_value: str
    execution_context_value: str
    config_hash: str
    resolved_config_hash: str
    effective_config_hash: str
    source_fingerprint: str | None
    contract_identity: RunManifestContractIdentity
    dq_contract_compatibility_hash: str
    effective_config_artifact_id: str
    ledger_enabled: bool = True


def current_silver_filter_compatibility_mode() -> str:
    """Expose a stable patch seam for run-manifest silver-filter compatibility."""
    return resolve_silver_filter_compatibility_mode()


def defer_empty_cached_bronze_snapshot_require(
    inputs: object, source_refs: tuple[object, ...]
) -> bool:
    """Skip pre-persist snapshot gates when cached Bronze batches are missing."""
    cached_bronze = read_attr(inputs, "cached_bronze", None)
    if cached_bronze is None or not bool(read_attr(cached_bronze, "enabled", False)):
        return False
    return not any(
        getattr(source_ref, "input_snapshots", ()) for source_ref in source_refs
    )


def launch_context_value(
    launch_context: object, key: str, default: object = None
) -> object:
    if isinstance(launch_context, Mapping):
        return launch_context.get(key, default)
    return read_attr(launch_context, key, default)


def assemble_manifest_create_spec(
    *,
    request_inputs: RunManifestCreateRequestInputs,
    source_refs: tuple[RunSourceRef, ...],
    replay_of_run_id: str | None,
    replay_of_manifest_id: str | None,
    code_revision: CodeRevisionProvenance,
    replay_capability: ReplayCapability,
    launch_context: dict[str, object],
) -> RunManifestCreateSpec:
    """Build one manifest creation spec from resolved runtime inputs."""
    ctx = request_inputs.ctx
    inputs = request_inputs.inputs
    runtime_config = to_serializable_mapping(inputs.runtime_config)
    stereo = getattr(inputs.runtime_config, "stereochemistry", None)
    if stereo is not None:
        runtime_config["stereochemistry"] = stereo.to_payload()
    elif runtime_config.get("stereochemistry") is None:
        runtime_config.pop("stereochemistry", None)
    # Authoritative: always stamp the current compatibility mode rather than
    # preserving a stale caller-supplied value via setdefault.
    runtime_config["silver_filter_compatibility_mode"] = (
        current_silver_filter_compatibility_mode()
    )
    contract_identity = request_inputs.contract_identity
    provider = request_inputs.provider
    entity = request_inputs.entity
    return RunManifestCreateSpec(
        run_id=ctx.run_id,
        run_type=ctx.run_type,
        pipeline_name=ctx.pipeline_name,
        provider=provider,
        entity=entity,
        launch_context=launch_context,
        runtime_config=runtime_config,
        resolved_config=to_serializable_mapping(inputs.yaml_config),
        predecessor_manifest_id=None,
        replay_of_run_id=replay_of_run_id,
        replay_of_manifest_id=replay_of_manifest_id,
        workflow_run_id=ctx.workflow_run_id,
        workflow_name=ctx.workflow_name,
        workflow_step_id=ctx.workflow_step_id,
        source_refs=source_refs,
        planned_artifacts=build_planned_artifacts(
            settings=inputs.settings,
            provider=provider,
            entity=entity,
            run_id=str(ctx.run_id),
            pipeline_name=ctx.pipeline_name,
            workflow_id=ctx.workflow_id,
            debug_export_root=(
                ctx.debug_export_dir if ctx.debug_export_enabled else None
            ),
        ),
        pipeline_version=get_pipeline_version(inputs.yaml_config),
        git_commit=code_revision.git_commit,
        source_revision_state=code_revision.source_revision_state,
        dependency_lock_hash=code_revision.dependency_lock_hash,
        config_hash=request_inputs.config_hash,
        resolved_config_hash=request_inputs.resolved_config_hash,
        effective_config_hash=request_inputs.effective_config_hash,
        source_fingerprint=request_inputs.source_fingerprint,
        contract_ref=contract_identity.contract_ref,
        contract_version=contract_identity.contract_version,
        contract_schema_hash=contract_identity.contract_schema_hash,
        dq_policy_ref=contract_identity.dq_policy_ref,
        rule_bundle_version=contract_identity.rule_bundle_version,
        normalization_profile_ref=contract_identity.normalization_profile_ref,
        normalization_profile_version=contract_identity.normalization_profile_version,
        normalization_profile_hash=contract_identity.normalization_profile_hash,
        dq_contract_compatibility_hash=request_inputs.dq_contract_compatibility_hash,
        effective_config_artifact_id=request_inputs.effective_config_artifact_id,
        replay_capability=replay_capability,
    )


def create_ledger_service(
    inputs: RunnerInputs,
    ctx: PipelineRunContext,
) -> RunLedgerService | None:
    """Build the optional run-ledger service for manifest publication."""

    return RunLedgerService(
        ledger_port=create_run_ledger_store(
            settings=inputs.settings,
            metrics=inputs.observability.metrics,
        ),
        manifest_id="pending",
        run_id=ctx.run_id,
        _entry_id_factory=lambda: create_runtime_occurrence_id("run_ledger_entry"),
        _occurred_at_factory=SystemClock().now,
        _manifest_id_factory=lambda: create_runtime_occurrence_id("run_manifest"),
    )


def maybe_create_ledger_service(
    *, ledger_enabled: bool, inputs: RunnerInputs, ctx: PipelineRunContext
) -> RunLedgerService | None:
    """Create the ledger only when this run enables ledger publication."""
    if not ledger_enabled:
        return None
    return create_ledger_service(inputs, ctx)


def resolve_replay_lag_seconds(
    *,
    launch_context: object,
    lag_status: str,
    read_attr: Callable[..., object | None],
) -> float | None:
    """Return measured replay lag seconds when available; never invent 0 for blocked."""
    from collections.abc import Mapping

    raw: object | None = None
    if isinstance(launch_context, Mapping):
        raw = launch_context.get("replay_lag_seconds")
        if raw is None:
            raw = launch_context.get("parent_run_age_seconds")
    else:
        raw = read_attr(launch_context, "replay_lag_seconds", None)
        if raw is None:
            raw = read_attr(launch_context, "parent_run_age_seconds", None)
    if isinstance(raw, int | float) and float(raw) >= 0.0:
        return float(raw)
    if lag_status in {"ready", "not_requested"}:
        return 0.0
    return None
