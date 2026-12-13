"""Public access to settings and effective execution policy."""

from __future__ import annotations

from dataclasses import asdict
from importlib import import_module
from typing import TYPE_CHECKING, Literal

from bioetl.domain.config.parent_execution import ParentExecutionConfig
from bioetl.domain.config.runtime import (
    ParentStructurePolicy,
    StereoExecutionConfig,
    StereoPolicy,
)
from bioetl.infrastructure.config._base import (
    ObservabilitySettings,
    Settings,
    get_settings,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.parent_fragment_loader import (
    load_parent_fragment_catalog,
)
from bioetl.infrastructure.schemas.pipeline_config_common import (
    ParentPolicyOverrideSchema,
    StereoPolicyOverrideSchema,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import StereoPolicyOverrides

__all__ = [
    "PARENT_FRAGMENT_BUNDLE",
    "PARENT_FRAGMENT_MANIFEST_SHA256",
    "ObservabilitySettings",
    "Settings",
    "get_settings",
    "resolve_parent_execution_config",
    "resolve_stereo_execution_config",
]

#: The reviewed parent-fragment bundle and its pinned manifest digest. The
#: digest is a code constant, so the bundle never authenticates itself.
PARENT_FRAGMENT_BUNDLE = "reference/parent_fragments/1.0.0"
PARENT_FRAGMENT_MANIFEST_SHA256 = (
    "b6dd5d46084bdc263f93cd372ce14615514f779103cf9651a960da18bcfededd"
)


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


def resolve_parent_execution_config(
    *,
    yaml_config: ParentPolicyOverrideSchema | None,
) -> ParentExecutionConfig | None:
    """Resolve the parent opt-in and load the pinned whitelist only for it.

    A missing or disabled opt-in resolves to null without touching the
    reference bundle, so a run without the flag never loads the dictionary
    and never imports a toolkit.
    """
    if yaml_config is None:
        return None
    policy = ParentStructurePolicy(**yaml_config.model_dump(exclude_none=True))
    if not policy.enabled:
        return None
    bundle = resolve_configs_root() / PARENT_FRAGMENT_BUNDLE
    catalog = load_parent_fragment_catalog(
        bundle,
        expected_sha256=PARENT_FRAGMENT_MANIFEST_SHA256,
    )
    return ParentExecutionConfig(policy=policy, catalog=catalog)
