"""Shared application settings validation helpers."""

from __future__ import annotations

from dataclasses import asdict
from importlib import import_module
from typing import TYPE_CHECKING, Literal

from bioetl.domain.config.runtime import StereoExecutionConfig, StereoPolicy
from bioetl.infrastructure.schemas.pipeline_config_common import (
    StereoPolicyOverrideSchema,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import StereoPolicyOverrides

__all__ = ["coerce_silver_dedup_timeout_seconds", "resolve_stereo_execution_config"]


def coerce_silver_dedup_timeout_seconds(value: object) -> float:
    """Coerce empty, bool, and non-positive timeout values to the safe default."""
    if value is None or value == "":
        return 60.0
    if isinstance(value, bool):
        return 60.0
    if isinstance(value, (int, float, str)):
        parsed = float(value)
        return parsed if parsed > 0 else 60.0
    return 60.0


def resolve_stereo_execution_config(
    *,
    distribution: Literal["rdkit"],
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
        rdkit = import_module(f"{distribution}.rdBase")
    except (ImportError, OSError) as exc:
        raise ValueError(
            "Stereochemistry requires a working RDKit installation. "
            "Install or repair the chemistry extra from uv.lock."
        ) from exc
    version = getattr(rdkit, "rdkitVersion", None)
    if not isinstance(version, str) or not version.strip():
        raise ValueError("RDKit did not report its runtime version")
    return StereoExecutionConfig(policy=policy, rdkit_version=version)
