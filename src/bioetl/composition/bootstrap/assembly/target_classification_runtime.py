"""Resolve and assemble the target-classification runtime capability."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path

from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
)
from bioetl.application.core.wiring.registry import (
    TargetClassifiedTransformer,
    TargetTransformer,
)
from bioetl.application.core.wiring.transformer import BaseTransformer
from bioetl.application.services.target_runtime import classification
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    get_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import (
    hydrate_target_runtime_config,
    load_target_runtime_profile,
)
from bioetl.composition.bootstrap.runtime.composite_merge_dependency_builder import (
    assemble_composite_target_classification_stage,
    build_composite_candidates as build_composite_candidates,
)
from bioetl.composition.occurrence_identity import create_runtime_occurrence_id
from bioetl.composition.runtime_builders.config_access import (
    build_target_dependency_binding,
    get_settings,
    load_pipeline_config,
    validate_target_write_admission,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.ports import ContractPolicyProtocol
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_enzyme_sources import (
    load_reviewed_enzyme_evidence,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage import target_classification_guard
from bioetl.infrastructure.config.target_classification_profile import (
    TargetClassificationSchemaProfile,
    resolve_target_classification_profile,
    select_target_classification_versions as select_target_classification_versions,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.pipeline_contract_policy import (
    PipelineContractPolicy,
)
from bioetl.infrastructure.storage.composite_replay_bundle import (
    SUPPORTED_COMPOSITES,
    TARGET_CLASSIFICATION_CONFIG,
    load_verified_json,
    restore_target_classification_config,
)

PIPELINE_COMPOSITE_TARGET = "composite_target"

_isolated_v30_repair: ContextVar[PipelineYamlConfig | None] = ContextVar(
    "isolated_v30_target_fk_repair", default=None
)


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
    return build_target_dependency_binding(config, profile)


def validate_target_runtime_dependency(
    config: object, *, exact_replay: bool = False, dry_run: bool = False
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
    profile = load_target_runtime_profile(config, require_new_admission=not historical)
    if not historical and not dry_run:
        validate_target_write_admission(config, profile)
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
    """Select the configured ChEMBL target variant and leave other pipelines intact."""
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
        or versions.standalone_physical
        in {"3.2.0", "3.3.0", "3.4.0", "3.5.0", "3.6.0", "3.7.0"}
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


def build_target_classification_session(
    config: PipelineYamlConfig,
    settings: Settings,
    *,
    joined_ec_sources: bool = False,
    live_composite: tuple[str, str] | None = None,
    composite_contract: str | None = None,
    require_new_admission: bool = True,
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None,
) -> classification.TargetClassificationRunState | None:
    profile = load_target_runtime_profile(
        config, require_new_admission=require_new_admission
    )
    if live_composite is not None:
        validate_target_write_admission(
            config,
            profile,
            composite=live_composite,
            composite_contract=composite_contract,
        )
    if profile is None:
        return None
    mode = config.target_classification.mode
    if mode not in ("shadow", "enrich"):
        raise ValueError("enabled target classification requires shadow or enrich mode")
    table_contract = config.target_classification.to_domain().contract_version
    proof = None
    if table_contract == "3.6.0":
        root = target_classification_guard.isolated_target_v36_source_root()
        proof = load_reviewed_enzyme_evidence(root, snapshot=reviewed_enzyme_sources)
    classifier = IupharTargetClassificationAdapter(
        profile,
        table_contract=table_contract,
        joined_ec_sources=joined_ec_sources,
        reviewed_enzyme_evidence=proof,
    )
    versions = {
        "normalization_version": profile.normalization_version,
        "rules_version": profile.rules_version,
        "classification_schema_version": profile.classification_schema_version,
        "matching_policy_version": profile.matching_policy_version,
    }
    store = LocalTargetClassificationEvidenceStore(
        Path(settings.data_dir) / "output/control/target_classification",
        mode=mode,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
        **versions,
    )
    return classification.TargetClassificationRunState(
        classifier=classifier,
        evidence=store,
        mode=mode,
        occurrence_id_factory=lambda: create_runtime_occurrence_id(
            "target_classification_attempt"
        ),
        **versions,
    )


def build_composite_target_classification_stage(
    config: CompositeConfig,
    *,
    settings: Settings | None = None,
    dry_run: bool = False,
    replay_capture: CompositeTargetReplayRecorder | None = None,
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None,
) -> CompositeTargetClassification | None:
    """Wire post-join classification only for an enabled composite target."""
    if getattr(config, "name", None) != "composite_target":
        return None
    return assemble_composite_target_classification_stage(
        config,
        dependency=get_target_classification_dependency(),
        resolve_active_config=lambda: resolve_target_runtime_config(
            load_pipeline_config("chembl_target")
        ),
        resolve_pinned_config=lambda pinned: resolve_target_classification_profile(
            hydrate_target_runtime_config(pinned)
        ).resolved_yaml_config,
        build_session=build_target_classification_session,
        settings=settings,
        dry_run=dry_run,
        replay_capture=replay_capture,
        reviewed_enzyme_sources=reviewed_enzyme_sources,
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
