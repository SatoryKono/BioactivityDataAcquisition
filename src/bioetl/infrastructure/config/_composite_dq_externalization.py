"""Internal helpers for externalized composite DQ config merging."""

from __future__ import annotations

from copy import deepcopy
from os.path import normpath
from pathlib import Path

import yaml

from bioetl.domain.types import JsonDict

__all__ = ["merge_external_dq_overrides"]


def _deep_merge_dicts(
    base: JsonDict,  # Any: YAML config has heterogeneous values
    override: JsonDict,  # Any: YAML config has heterogeneous values
) -> JsonDict:  # Any: YAML config has heterogeneous values
    """Recursively merge two dictionaries with override precedence."""
    merged = deepcopy(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _deep_merge_dicts(current, value)
            continue
        merged[key] = deepcopy(value)
    return merged


def _external_config_path(
    config_path: Path, name: str, dependency_root: Path | None
) -> Path:
    """Resolve only digest-covered dependencies when qualifying a config tree."""
    path = config_path.parent / name
    if dependency_root is None:
        return path
    resolved = path.resolve()
    if (
        not resolved.is_relative_to(dependency_root)
        or resolved == dependency_root
        or resolved != Path(normpath(path))
        or any(
            part.startswith(".env")
            for part in resolved.relative_to(dependency_root).parts
        )
    ):
        raise ValueError(
            f"external config dependency must be inside the hashed tree: {path}"
        )
    return resolved


def _load_external_dq_payload(
    dq_config_file: str,
    config_path: Path,
    dependency_root: Path | None,
) -> JsonDict:  # Any: YAML config has heterogeneous values
    """Load and validate external DQ config, returning the dq_overrides payload."""
    dq_path = _external_config_path(config_path, dq_config_file, dependency_root)
    if not dq_path.exists():
        raise FileNotFoundError(
            f"Composite DQ config not found: {dq_path} (referenced from {config_path})"
        )

    with dq_path.open(encoding="utf-8") as handle:
        external_raw = yaml.safe_load(handle) or {}

    if not isinstance(external_raw, dict):
        raise ValueError(f"Composite DQ config must be a mapping: {dq_path}")

    external_dq = external_raw.get("dq_overrides", external_raw)
    if not isinstance(external_dq, dict):
        raise ValueError(
            f"Composite DQ payload must be a mapping under 'dq_overrides': {dq_path}"
        )
    return external_dq


def merge_external_dq_overrides(
    raw: JsonDict,  # Any: YAML config has heterogeneous values
    config_path: Path,
    *,
    dependency_root: Path | None = None,
) -> None:
    """Merge external composite DQ config into inline dq_overrides."""
    composite = raw.get("composite")
    if not isinstance(composite, dict):
        return

    dq_overrides = composite.get("dq_overrides")
    if not isinstance(dq_overrides, dict):
        return

    dq_config_file = dq_overrides.get("dq_config_file")
    if not isinstance(dq_config_file, str) or not dq_config_file.strip():
        return

    external_dq = _load_external_dq_payload(
        dq_config_file, config_path, dependency_root
    )
    inline_dq = {
        key: value for key, value in dq_overrides.items() if key != "dq_config_file"
    }
    composite["dq_overrides"] = _deep_merge_dicts(external_dq, inline_dq)
