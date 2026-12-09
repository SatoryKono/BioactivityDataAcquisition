"""Orchestration helpers for preparing runtime runner inputs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from importlib import import_module
from typing import TYPE_CHECKING, Literal

from bioetl.composition.observability import ObservabilityBundle
from bioetl.composition.runtime_builders._runner_control_plane_data_root_policy import (
    validate_strict_data_root_policy as _validate_strict_data_root_policy,
)
from bioetl.composition.runtime_builders.inputs_extraction_preflight import (
    ExtractionInputError,
    ExtractionInputProvenance,
    validate_resolved_extraction_input,
)
from bioetl.composition.runtime_builders.inputs_runtime_helpers import (
    build_runtime_config as _build_runtime_config,
    log_filter_config as _log_filter_config,
    resolve_runtime_projection as _resolve_runtime_projection,
)
from bioetl.domain.config import RuntimeConfig
from bioetl.domain.config.runtime import StereoExecutionConfig, StereoPolicy
from bioetl.infrastructure.schemas.pipeline_config_common import (
    StereoPolicyOverrideSchema,
)
from bioetl.domain.filtering import InputFilterConfig

if TYPE_CHECKING:
    from bioetl.composition.runtime_builders.inputs_runtime_models import (
        ResolvedVacuumSettings,
    )
    from bioetl.domain.config.runtime import StereoPolicyOverrides
    from bioetl.domain.context import PipelineRunContext
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig

__all__ = [
    "ExtractionInputError",
    "ExtractionInputProvenance",
    "resolve_runner_filter_config",
    "resolve_runner_runtime_config",
    "validate_resolved_extraction_input",
    "validate_runner_data_root_policy",
]


def validate_runner_data_root_policy(
    *,
    ctx: PipelineRunContext,
    settings: Settings,
    required_persistence_profile: str,
) -> None:
    _validate_strict_data_root_policy(
        settings=settings,
        required_profile=required_persistence_profile,
        exact_replay=bool(getattr(ctx, "exact_replay", False)),
    )


def _resolve_stereo_execution_config(
    *,
    cli: StereoPolicyOverrides | None,
    settings: StereoPolicyOverrideSchema | None,
    yaml_config: StereoPolicyOverrideSchema | None,
) -> StereoExecutionConfig | None:
    """Resolve per field and load the RDKit runtime only for an opt-in."""
    values: dict[str, object] = {}
    for layer in (yaml_config, settings):
        if layer is not None:
            values.update(layer.model_dump(exclude_none=True))
    if cli is not None:
        values.update(
            {key: value for key, value in asdict(cli).items() if value is not None}
        )
    overrides = StereoPolicyOverrideSchema.model_validate(values)
    policy = StereoPolicy(**overrides.model_dump(exclude_none=True))
    if not policy.enabled:
        return None
    try:
        rdkit = import_module("rdkit.rdBase")
    except (ImportError, OSError) as exc:
        raise ValueError(
            "Stereochemistry requires a working RDKit installation. "
            "Install or repair the chemistry extra from uv.lock."
        ) from exc
    rdkit_version = getattr(rdkit, "rdkitVersion", None)
    if not isinstance(rdkit_version, str) or not rdkit_version.strip():
        raise ValueError("RDKit did not report its runtime version")
    return StereoExecutionConfig(policy=policy, rdkit_version=rdkit_version)


def resolve_runner_runtime_config(
    *,
    ctx: PipelineRunContext,
    settings: Settings,
    yaml_config: PipelineYamlConfig,
    observability: ObservabilityBundle,
    default_health_check_mode: Literal["strict", "probe"],
    assemble_vacuum_settings_fn: Callable[..., ResolvedVacuumSettings],
    assemble_runtime_config_fn: Callable[..., RuntimeConfig],
) -> RuntimeConfig:
    vacuum = assemble_vacuum_settings_fn(
        cli_vacuum=ctx.vacuum,
        yaml_maintenance=yaml_config.maintenance,
    )
    runtime_projection = _resolve_runtime_projection(
        ctx=ctx,
        settings=settings,
        yaml_config=yaml_config,
        observability=observability,
        default_health_check_mode=default_health_check_mode,
    )
    runtime = _build_runtime_config(
        assemble_runtime_config_fn=assemble_runtime_config_fn,
        ctx=ctx,
        vacuum=vacuum,
        runtime_projection=runtime_projection,
    )
    stereo = _resolve_stereo_execution_config(
        cli=ctx.stereo_overrides,
        settings=settings.stereochemistry,
        yaml_config=yaml_config.stereochemistry,
    )
    return replace(runtime, stereochemistry=stereo) if stereo is not None else runtime


def resolve_runner_filter_config(
    *,
    ctx: PipelineRunContext,
    settings: Settings,
    yaml_config: PipelineYamlConfig,
    observability: ObservabilityBundle,
    assemble_filter_config_fn: Callable[..., InputFilterConfig | None],
    adjust_batch_size_for_filter_fn: Callable[..., None],
    load_source_config_fn: Callable[..., object] | None,
) -> InputFilterConfig | None:
    filter_config = assemble_filter_config_fn(
        yaml_filter=yaml_config.input_filter,
        ctx=ctx,
        test_mode=settings.test_mode,
    )
    _log_filter_config(
        observability=observability,
        filter_config=filter_config,
        from_cli=not ctx.input_filter.is_disabled,
    )
    adjust_batch_size_for_filter_fn(
        yaml_config=yaml_config,
        filter_config=filter_config,
        observability=observability,
        load_source_config_fn=load_source_config_fn,
    )
    return filter_config
