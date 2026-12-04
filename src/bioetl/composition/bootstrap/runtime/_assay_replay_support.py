"""Private helpers for ADR-062 assay replay bootstrap and execution."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import Token
from pathlib import Path
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.storage.composite_replay_bundle import (
    SUPPORTED_COMPOSITES,
    TARGET_CLASSIFICATION_CONFIG,
    load_verified_json,
    restore_target_classification_config,
)

_TARGET_DEPENDENCY = "target-dependency.json"
_PIPELINE_COMPOSITE_TARGET = "composite_target"
_ERR_TARGET_DEP_MISSING = "composite_replay_target_dependency_missing"
_ERR_TARGET_DEP_INVALID = "composite_replay_target_dependency_invalid"
_ERR_TARGET_DEP_MISMATCH = "composite_replay_target_dependency_mismatch"
_ERR_REPLAY_UNSUPPORTED = "assay_replay_config_not_supported"
_TARGET_CONFIG = "target_config"
_TARGET_CLASSIFICATION = "target_classification"


def _require_target_dependency_dicts(
    payload: JsonDict, sealed_config: JsonDict
) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    original = payload.get(_TARGET_CONFIG)
    if not isinstance(original, dict):
        raise ValueError(_ERR_TARGET_DEP_INVALID)
    original_classification = original.get(_TARGET_CLASSIFICATION)
    sealed_classification = sealed_config.get(_TARGET_CLASSIFICATION)
    if not isinstance(original_classification, dict) or not isinstance(
        sealed_classification, dict
    ):
        raise ValueError(_ERR_TARGET_DEP_INVALID)
    return original, original_classification, sealed_classification


def _bind_target_replay(
    root: Path, envelope: JsonDict
) -> Token[dict[str, object] | None] | None:
    if envelope["pipeline"] != _PIPELINE_COMPOSITE_TARGET:
        return None
    objects = envelope["objects"]
    if _TARGET_DEPENDENCY not in objects or TARGET_CLASSIFICATION_CONFIG not in objects:
        raise ValueError(_ERR_TARGET_DEP_MISSING)
    payload = load_verified_json(root, _TARGET_DEPENDENCY, objects[_TARGET_DEPENDENCY])
    sealed_config = load_verified_json(
        root, TARGET_CLASSIFICATION_CONFIG, objects[TARGET_CLASSIFICATION_CONFIG]
    )
    original, original_classification, sealed_classification = (
        _require_target_dependency_dicts(payload, sealed_config)
    )
    sealed_classification["snapshot_manifest"] = original_classification.get(
        "snapshot_manifest"
    )
    if sealed_config != original:
        raise ValueError(_ERR_TARGET_DEP_MISMATCH)
    pinned = restore_target_classification_config(root, envelope["objects"])
    if pinned is None:
        raise ValueError(_ERR_TARGET_DEP_MISSING)
    payload["replay_mode"] = "historical"
    payload[_TARGET_CONFIG] = pinned
    return bind_target_classification_dependency(payload)


@contextmanager
def _capture_scope(
    capture: CompositeTargetReplayRecorder | None,
) -> Iterator[None]:
    if capture is not None:
        capture.defer_snapshot()
    try:
        yield
        if capture is not None:
            capture.release_snapshot()
    except BaseException:
        if capture is not None:
            capture.discard()
        raise


def _validate_capture_envelope(envelope: JsonDict, *, capture_enabled: bool) -> None:
    if capture_enabled and envelope["pipeline"] != _PIPELINE_COMPOSITE_TARGET:
        raise ValueError("target replay capture requires composite_target")


def _validate_replay_config(config: CompositeConfig, envelope: JsonDict) -> None:
    """Reject foreign families and legacy envelopes with uncaptured dependencies."""
    if config.name not in SUPPORTED_COMPOSITES or config.name != envelope["pipeline"]:
        raise ValueError(_ERR_REPLAY_UNSUPPORTED)
    if envelope["version"] == "assay-parent-replay-v1" and config.dependencies:
        raise ValueError(_ERR_REPLAY_UNSUPPORTED)


__all__ = [
    "_PIPELINE_COMPOSITE_TARGET",
    "_bind_target_replay",
    "_capture_scope",
    "_validate_capture_envelope",
    "_validate_replay_config",
]
