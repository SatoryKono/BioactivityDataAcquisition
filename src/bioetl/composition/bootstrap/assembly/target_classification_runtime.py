"""Resolve and assemble the target-classification runtime capability."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from pandera.pandas import DataFrameModel

from bioetl.application.core.wiring.registry import (
    TargetClassifiedTransformer,
    TargetTransformer,
)
from bioetl.application.core.wiring.transformer import BaseTransformer
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    commit_joined_classification,
)
from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_run_id,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LoadedIupharProfile,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.config.composite_config_api import (
    build_composite_runtime_policy,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.storage import (
    target_composite_candidates as _composite_candidates,
)
from bioetl.infrastructure.storage.target_composite_candidates import (
    CompositeCandidateRequest,
)
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    get_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import (
    build_target_classification_session,
    hydrate_target_runtime_config,
    load_target_runtime_profile,
)
from bioetl.composition.runtime_builders.config_access import (
    get_settings,
    load_pipeline_config,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.ports import ContractPolicyProtocol
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar.adapter import validate_adapter_compatibility
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.target_classification_profile import (
    TargetClassificationSchemaProfile,
    resolve_target_classification_profile,
)
from bioetl.infrastructure.storage.composite_replay_bundle import (
    SUPPORTED_COMPOSITES,
    TARGET_CLASSIFICATION_CONFIG,
    load_verified_json,
    restore_target_classification_config,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.pipeline_contract_policy import (
    PipelineContractPolicy,
)

STANDALONE_PHYSICAL_VERSIONS = frozenset({"3.0.0", "3.1.0", "3.2.0", "3.3.0"})
COMPUTATIONAL_SCHEMA_VERSIONS = frozenset({"3.1.0", "3.2.0", "3.3.0"})
COMPOSITE_PHYSICAL_VERSIONS = frozenset({"3.1.0", "3.2.0", "3.3.0"})

_isolated_v30_repair: ContextVar[PipelineYamlConfig | None] = ContextVar(
    "isolated_v30_target_fk_repair", default=None
)


@dataclass(frozen=True, slots=True)
class TargetClassificationVersionTuple:
    """Explicit standalone / computational / composite versions for one run."""

    standalone_physical: str
    computational_schema: str
    composite_physical: str


def select_target_classification_versions(
    config: PipelineYamlConfig,
    profile: LoadedIupharProfile | None,
) -> TargetClassificationVersionTuple:
    """Bind physical and computational versions without guessing defaults."""
    standalone = config.target_classification.to_domain().contract_version
    if standalone not in STANDALONE_PHYSICAL_VERSIONS:
        raise ValueError(f"unsupported standalone physical contract: {standalone}")
    if profile is None:
        computational = "3.1.0"
    else:
        computational = profile.classification_schema_version
        if computational not in COMPUTATIONAL_SCHEMA_VERSIONS:
            raise ValueError(
                f"unsupported IUPHAR computational profile tuple: {computational}"
            )
        validate_adapter_compatibility(profile, table_contract=standalone)
    composite = standalone if standalone in COMPOSITE_PHYSICAL_VERSIONS else "3.1.0"
    return TargetClassificationVersionTuple(standalone, computational, composite)


@contextmanager
def isolated_v30_target_fk_repair(config: PipelineYamlConfig) -> Iterator[None]:
    """Bind the exact config whose V30 contract and isolated sinks the repair verified."""
    token = _isolated_v30_repair.set(config)
    try:
        yield
    finally:
        _isolated_v30_repair.reset(token)


def resolve_target_runtime_config(
    config: PipelineYamlConfig, *, exact_replay: bool = False
) -> PipelineYamlConfig:
    """Choose one typed schema/hash profile, respecting a workflow's pinned input."""
    if not isinstance(config, PipelineYamlConfig) or (
        config.provider,
        config.entity_type,
    ) != ("chembl", "target"):
        return config
    historical = exact_replay or config is _isolated_v30_repair.get()
    binding = None if historical else get_target_classification_dependency()
    if binding is not None:
        payload = binding.get("target_config")
        if not isinstance(payload, Mapping):
            raise ValueError("workflow target dependency has no pinned configuration")
        config = hydrate_target_runtime_config(payload)
    if not historical:
        config.target_classification.to_domain().require_active()
    return resolve_target_classification_profile(config).resolved_yaml_config


def resolve_composite_target_binding(name: str) -> dict[str, object] | None:
    """Reuse workflow admission, or capture the standalone target configuration."""
    if name != "composite_target":
        return None
    binding = get_target_classification_dependency()
    if binding is not None:
        return binding
    config = resolve_target_runtime_config(load_pipeline_config("chembl_target"))
    profile = load_target_runtime_profile(config)
    binding = {"target_config": config.model_dump(mode="json")}
    if profile is not None:
        binding.update(
            {
                "profile_sha256": profile.profile_sha256,
                "profile_uri": profile.profile_uri,
                "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
                "snapshot_uri": profile.snapshot.immutable_uri,
                "snapshot_id": profile.snapshot.snapshot.snapshot_id,
                "acceptance_sha256": profile.acceptance_sha256,
                "acceptance_uri": profile.acceptance_uri,
                "reference_pins": dict(sorted(profile.reference_pins.items())),
                "reference_uris": dict(sorted(profile.reference_uris.items())),
                "classification_schema_version": profile.classification_schema_version,
                "table_contract": config.target_classification.to_domain().contract_version,
            }
        )
    return binding


def validate_target_runtime_dependency(
    config: object, *, exact_replay: bool = False
) -> None:
    """Recheck pinned bytes immediately before a target run can clear outputs."""
    if (
        not isinstance(config, PipelineYamlConfig)
        or config.pipeline_name != "chembl_target"
    ):
        return
    historical = exact_replay or config is _isolated_v30_repair.get()
    if not historical:
        config.target_classification.to_domain().require_active()
    profile = load_target_runtime_profile(config)
    stored = None if historical else get_target_classification_dependency()
    if stored is None or profile is None:
        return
    pins_mismatch = False
    if "reference_pins" in stored:
        raw_pins = stored.get("reference_pins")
        stored_pins = dict(raw_pins) if isinstance(raw_pins, Mapping) else {}
        pins_mismatch = stored_pins != dict(profile.reference_pins)
    if (
        stored.get("profile_sha256") != profile.profile_sha256
        or stored.get("snapshot_manifest_sha256")
        != profile.snapshot.snapshot_manifest_sha256
        or pins_mismatch
        or stored.get("classification_schema_version")
        not in (None, profile.classification_schema_version)
    ):
        raise ValueError("workflow target classification dependency identity changed")


def select_target_transformer(
    pipeline_name: str,
    transformer_class: type[BaseTransformer],
    yaml_config: PipelineYamlConfig,
    contract_policy: ContractPolicyProtocol | None,
    pandera_silver_schema: object | None,
) -> tuple[
    type[BaseTransformer],
    PipelineYamlConfig,
    ContractPolicyProtocol | None,
    object | None,
    TargetClassificationSchemaProfile | None,
]:
    if pipeline_name != "chembl_target":
        return (
            transformer_class,
            yaml_config,
            contract_policy,
            pandera_silver_schema,
            None,
        )
    target_profile = resolve_target_classification_profile(
        yaml_config,
        contract_policy
        if isinstance(contract_policy, PipelineContractPolicy)
        else None,
    )
    # Physical projector selection is config-owned; computational pins are
    # rechecked when the session loads the immutable profile.
    versions = select_target_classification_versions(
        target_profile.resolved_yaml_config, None
    )
    selected = transformer_class
    if target_profile.config.enabled and (
        target_profile.config.mode == "enrich"
        or versions.standalone_physical in {"3.2.0", "3.3.0"}
    ):
        selected = TargetClassifiedTransformer.for_physical_contract(
            versions.standalone_physical
        )
    return (
        selected,
        target_profile.resolved_yaml_config,
        target_profile.contract_policy,
        target_profile.pandera_silver_schema,
        target_profile,
    )


def build_composite_target_classification_stage(
    config: object,
    *,
    settings: Settings | None = None,
    replay_capture: CompositeTargetReplayRecorder | None = None,
) -> CompositeTargetClassification | None:
    """Wire post-join classification only for an enabled composite target."""
    if getattr(config, "name", None) != "composite_target":
        return None
    binding = get_target_classification_dependency()
    historical = (
        isinstance(binding, Mapping) and binding.get("replay_mode") == "historical"
    )
    pinned = binding.get("target_config") if isinstance(binding, Mapping) else None
    if historical and pinned is None:
        return None
    if isinstance(pinned, Mapping):
        yaml_config = resolve_target_classification_profile(
            hydrate_target_runtime_config(pinned)
        ).resolved_yaml_config
    else:
        yaml_config = resolve_target_runtime_config(
            load_pipeline_config("chembl_target")
        )
    if historical and yaml_config.target_classification.mode == "off":
        return None
    yaml_config.target_classification.to_domain().require_active()
    versions = select_target_classification_versions(yaml_config, None)
    session = build_target_classification_session(
        yaml_config, settings or get_settings()
    )
    if session is None:
        raise ValueError("composite_target requires a target classification session")
    return CompositeTargetClassification(
        session,
        table_contract=versions.composite_physical,
        replay_capture=replay_capture,
    )


def configure_target_transformer(
    transformer: BaseTransformer,
    yaml_config: PipelineYamlConfig,
    target_profile: TargetClassificationSchemaProfile | None,
    settings: Settings | None,
) -> None:
    """Bind the optional classification session after generic collaborators exist."""
    if target_profile is not None and target_profile.config.enabled:
        if not isinstance(transformer, TargetTransformer):
            raise TypeError("target classification requires a TargetTransformer")
        session = build_target_classification_session(
            yaml_config, settings or get_settings()
        )
        if session is not None:
            transformer.configure_target_classification(session)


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

