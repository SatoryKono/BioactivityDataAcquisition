"""Composite replay binding and post-join composite stage assembly."""

from __future__ import annotations

from contextvars import Token
from pathlib import Path
from typing import cast

from pandera.pandas import DataFrameModel

from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    commit_joined_classification,
)
from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_run_id,
)
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.config._composite_runtime_policy import (
    build_composite_runtime_policy,
)
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.storage import (
    target_composite_candidates as _composite_candidates,
)
from bioetl.infrastructure.storage.composite_replay_bundle import SUPPORTED_COMPOSITES
from bioetl.infrastructure.storage.composite_replay_bundle import (
    TARGET_CLASSIFICATION_CONFIG,
)
from bioetl.infrastructure.storage.composite_replay_bundle import load_verified_json
from bioetl.infrastructure.storage.composite_replay_bundle import (
    restore_target_classification_config,
)
from bioetl.infrastructure.storage.target_composite_candidates import (
    CompositeCandidateRequest,
)

PIPELINE_COMPOSITE_TARGET = "composite_target"


def bind_target_replay(
    root: Path, envelope: JsonDict
) -> Token[dict[str, object] | None] | None:
    """Bind historical target-classification dependency for composite_target replay."""
    if envelope["pipeline"] != PIPELINE_COMPOSITE_TARGET:
        return None
    objects = envelope["objects"]
    dep_key = "target-dependency.json"
    if dep_key not in objects or TARGET_CLASSIFICATION_CONFIG not in objects:
        raise ValueError("composite_replay_target_dependency_missing")
    payload = load_verified_json(root, dep_key, objects[dep_key])
    sealed_config = load_verified_json(
        root, TARGET_CLASSIFICATION_CONFIG, objects[TARGET_CLASSIFICATION_CONFIG]
    )
    original = payload.get("target_config")
    if not isinstance(original, dict):
        raise ValueError("composite_replay_target_dependency_invalid")
    original_classification = original.get("target_classification")
    sealed_classification = sealed_config.get("target_classification")
    if not isinstance(original_classification, dict) or not isinstance(
        sealed_classification, dict
    ):
        raise ValueError("composite_replay_target_dependency_invalid")
    sealed_classification["snapshot_manifest"] = original_classification.get(
        "snapshot_manifest"
    )
    if sealed_config != original:
        raise ValueError("composite_replay_target_dependency_mismatch")
    pinned = restore_target_classification_config(root, envelope["objects"])
    if pinned is None:
        raise ValueError("composite_replay_target_dependency_missing")
    payload["replay_mode"] = "historical"
    payload["target_config"] = pinned
    return bind_target_classification_dependency(payload)


def validate_replay_config(config: CompositeConfig, envelope: JsonDict) -> None:
    """Reject foreign families and legacy envelopes with uncaptured dependencies."""
    if config.name not in SUPPORTED_COMPOSITES or config.name != envelope["pipeline"]:
        raise ValueError("assay_replay_config_not_supported")
    if envelope["version"] == "assay-parent-replay-v1" and config.dependencies:
        raise ValueError("assay_replay_config_not_supported")


def _make_composite_stage(
    request: CompositeCandidateRequest,
) -> CompositeTargetClassification:
    profile = request.profile
    store = LocalTargetClassificationEvidenceStore(
        request.evidence_dir,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    session = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(profile, table_contract="3.3.0"),
        evidence=store,
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: request.attempt_id,
    )
    return CompositeTargetClassification(session, table_contract="3.3.0")


async def build_composite_candidates(
    request: CompositeCandidateRequest,
) -> dict[str, object]:
    """Wire application stage hooks into storage composite candidate publishing."""
    schema = resolve_composite_gold_schema("target", version="1.2.0")
    if schema is None:
        raise ValueError("composite target Gold schema 1.2.0 is required")
    policy = build_composite_runtime_policy()
    return await _composite_candidates.build_composite_candidates(
        request,
        stage=_make_composite_stage(request),
        policy=policy,
        gold_schema=cast(type[DataFrameModel], schema).to_schema(),
        project_gold=project_gold_classification_frame,
        commit_joined=commit_joined_classification,
        dependency_hashes=source_hashes(request.dependency_frames),
        occurrence_id=composite_classification_run_id,
    )
