"""Control-plane helpers for runtime runner assembly."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import is_dataclass, replace
from typing import TYPE_CHECKING, Any, cast

from bioetl.composition.runtime_builders._manifest_publication_context_support import (
    build_effective_config_artifact_kwargs,
    resolve_manifest_publication_context,
)
from bioetl.composition.runtime_builders._run_manifest_context_updates import (
    apply_manifest_updates_to_mutable_context,
    build_dataclass_manifest_updates,
    extract_optional_updates_from_refs,
    iter_optional_control_plane_updates_from_mapping,
)
from bioetl.composition.runtime_builders._run_manifest_creation_support_helpers import (
    build_manifest_source_refs,
)
from bioetl.composition.runtime_builders.effective_config_artifact_builder import (
    create_and_persist_effective_config_artifact,
)
from bioetl.composition.runtime_builders.run_manifest_builder import (
    ManifestControlPlaneRefs as _ManifestControlPlaneRefs,
    build_run_manifest_provenance_bundle,
    create_run_manifest,
    resolve_pipeline_input_snapshot_refs,
)

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from bioetl.application.services.control_plane.ledger.service import (
        RunLedgerService,
    )
    from bioetl.composition.runtime_builders.runner_inputs import RunnerInputs
    from bioetl.domain.context import PipelineRunContext


def attach_manifest_id[T](
    ctx: T,
    manifest_id: str | None = None,
    *,
    control_plane_refs: _ManifestControlPlaneRefs | None = None,
    optional_fields: Mapping[str, object] | None = None,
) -> T:
    """Return context with full refs or compact optional provenance (Sonar S107)."""
    if control_plane_refs is not None:
        manifest_id = control_plane_refs.manifest_id
        optional_updates = extract_optional_updates_from_refs(control_plane_refs)
    else:
        if manifest_id is None:
            raise TypeError(
                "attach_manifest_id requires either manifest_id or control_plane_refs"
            )
        optional_updates = iter_optional_control_plane_updates_from_mapping(
            optional_fields or {}
        )
    if is_dataclass(ctx):
        return cast(
            "T",
            replace(
                cast("DataclassInstance", ctx),
                **build_dataclass_manifest_updates(
                    ctx,
                    manifest_id,
                    optional_updates=optional_updates,
                ),
            ),
        )
    if hasattr(ctx, "__dict__"):
        return cast(
            "T",
            apply_manifest_updates_to_mutable_context(
                cast("Any", ctx),  # Any: mutable context host
                manifest_id,
                optional_updates=optional_updates,
            ),
        )
    raise TypeError("PipelineRunContext must support manifest_id attachment")


def _preflight_pipeline_input_snapshots(
    *,
    ctx: PipelineRunContext,
    inputs: RunnerInputs,
    provider: str,
    entity: str,
) -> None:
    """Fail closed on snapshot gaps before durable control-plane writes.

    Exact-replay / cached-Bronze validation must not wait until after
    effective-config artifacts are persisted: on cloud-synced Windows
    worktrees the mkdir/write path can exceed the 60s test budget.
    """
    resolve_pipeline_input_snapshot_refs(
        ctx=ctx,
        cached_bronze=getattr(ctx, "cached_bronze", None),
        settings=inputs.settings,
        provider=provider,
        entity=entity,
    )


def create_run_manifest_with_effective_config(
    *,
    ctx: PipelineRunContext,
    inputs: RunnerInputs,
    ledger_enabled: bool,
) -> tuple[_ManifestControlPlaneRefs, RunLedgerService | None]:
    """Create immutable manifest before pipeline assembly begins."""
    publication_context = resolve_manifest_publication_context(ctx=ctx, inputs=inputs)
    provider = publication_context.provider
    entity = publication_context.entity
    if getattr(inputs, "replay_parent", None) is not None:
        source_refs = build_manifest_source_refs(
            ctx=ctx,
            inputs=inputs,
            provider=provider,
            entity=entity,
            required_persistence_profile=(
                publication_context.reproducibility_context.required_persistence_profile
            ),
        )
        inputs = replace(inputs, preflight_source_refs=source_refs)
    else:
        _preflight_pipeline_input_snapshots(
            ctx=ctx,
            inputs=inputs,
            provider=provider,
            entity=entity,
        )
    provenance = build_run_manifest_provenance_bundle(
        create_and_persist_effective_config_artifact(
            **build_effective_config_artifact_kwargs(
                ctx=ctx,
                inputs=inputs,
                publication_context=publication_context,
            )
        )
    )
    return create_run_manifest(
        ctx=ctx,
        inputs=inputs,
        ledger_enabled=ledger_enabled,
        provenance=provenance,
        publication_context=publication_context,
    )
