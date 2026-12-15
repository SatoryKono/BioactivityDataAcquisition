"""Resolve and assemble the target-classification runtime capability."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, cast

import polars as pl

from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers import target_classification_stage
from bioetl.application.composite.runtime_wiring_api import MergeService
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
    build_composite_candidates as build_composite_candidates,
    validate_replay_config as validate_replay_config,
)
from bioetl.composition.lazy_exports import install_lazy_exports
from bioetl.composition.occurrence_identity import create_runtime_occurrence_id
from bioetl.composition.runtime_builders.config_access import (
    build_target_dependency_binding,
    get_settings,
    load_pipeline_config,
    validate_target_write_admission,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.composite.target_classification_hash import TARGET_ID_COLUMNS
from bioetl.domain.contracts.gold import CompositeTargetGoldSchema
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters import iuphar
from bioetl.infrastructure.adapters.iuphar import (
    reviewed_enzyme_sources as enzyme_sources,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage import target_classification_guard
from bioetl.infrastructure.storage.silver.merged_operations import (
    materialize_merged_silver_schema,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
    select_target_classification_versions as select_target_classification_versions,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.storage.composite_replay_bundle import (
    TARGET_CLASSIFICATION_CONFIG,
    load_verified_json,
    restore_target_classification_config,
)

if TYPE_CHECKING:
    from bioetl.composition.factories.pipeline import transformer_builder

    configure_target_transformer = transformer_builder.configure_target_transformer
    select_target_transformer = transformer_builder.select_target_transformer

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
        proof = enzyme_sources.load_reviewed_enzyme_evidence(
            root, snapshot=reviewed_enzyme_sources
        )
    classifier = iuphar.IupharTargetClassificationAdapter(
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
    store = iuphar.LocalTargetClassificationEvidenceStore(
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
        candidate_reference=None,
        occurrence_id_factory=lambda: create_runtime_occurrence_id(
            "target_classification_attempt"
        ),
        **versions,
    )


def _validate_composite_gold_version(gold: str | None, physical: str) -> None:
    for g_ver, p_ver in (("2.0.0", "4.0.0"), ("1.7.0", "3.7.0"), ("1.6.0", "3.6.0")):
        if (gold == g_ver) != (physical == p_ver):
            raise ValueError(
                f"Composite Gold {g_ver} and target contract {p_ver} must be paired"
            )
    if gold == "1.5.0" and physical != "3.5.0":
        raise ValueError("Composite Gold 1.5.0 requires the catalytic contract 3.5.0")
    if gold == "1.4.0" and physical != "3.4.0":
        raise ValueError(
            "Composite Gold 1.4.0 requires the target subclass contract 3.4.0"
        )
    if gold == "1.3.0" and physical not in {"3.2.0", "3.3.0", "3.4.0"}:
        raise ValueError("Composite target Gold 1.3.0 requires a detail contract")


def _resolve_composite_target_stage_config(
    config: CompositeConfig, binding: Mapping[str, object] | None
) -> tuple[PipelineYamlConfig | None, bool]:
    replay_mode = binding.get("replay_mode") if isinstance(binding, Mapping) else None
    if replay_mode not in (None, "historical"):
        raise ValueError(f"unsupported composite target replay_mode: {replay_mode!r}")
    historical = replay_mode == "historical"
    pinned = binding.get("target_config") if isinstance(binding, Mapping) else None
    if historical and not isinstance(pinned, Mapping):
        raise ValueError(
            "historical composite target replay requires a pinned target_config"
        )
    yaml_config = (
        resolve_target_classification_profile(
            hydrate_target_runtime_config(pinned)
        ).resolved_yaml_config
        if isinstance(pinned, Mapping)
        else resolve_target_runtime_config(load_pipeline_config("chembl_target"))
    )
    if historical and yaml_config.target_classification.mode == "off":
        gold_ver = getattr(config, "gold_contract_version", None)
        if (gold_ver, yaml_config.target_classification.table_contract) == (
            "1.1.0",
            "3.0.0",
        ):
            return None, True
        raise ValueError(
            "Composite target cannot replay without a classification stage "
            "unless historical Gold 1.1.0 and Target 3.0.0 are pinned explicitly"
        )
    return yaml_config, historical


def _materialize_v33_silver(df: pl.DataFrame, *, table_name: str) -> pl.DataFrame:
    """Prepare the registered Silver values before recording the V33 seal."""
    target_id, qualified_id = TARGET_ID_COLUMNS
    if target_id not in df.columns and qualified_id in df.columns:
        # Typed nullable columns would otherwise mask the seed ID in Gold.
        df = df.with_columns(pl.col(qualified_id).alias(target_id))
    normalized = materialize_merged_silver_schema(
        df.to_dicts(), schema=CompositeTargetGoldSchema, table_name=table_name
    )
    return cast(pl.DataFrame, pl.from_arrow(normalized))


def build_composite_target_classification_stage(
    config: CompositeConfig,
    *,
    settings: Settings | None = None,
    dry_run: bool = False,
    replay_capture: CompositeTargetReplayRecorder | None = None,
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None,
) -> target_classification_stage.CompositeTargetClassification | None:
    """Wire post-join classification only for an enabled composite target."""
    if getattr(config, "name", None) != "composite_target":
        return None
    yaml_config, historical = _resolve_composite_target_stage_config(
        config, get_target_classification_dependency()
    )
    if yaml_config is None:
        return None
    yaml_config.target_classification.to_domain().require_active()
    versions = select_target_classification_versions(yaml_config, None)
    gold_contract_version = getattr(config, "gold_contract_version", None)
    _validate_composite_gold_version(gold_contract_version, versions.composite_physical)
    runtime_settings = settings or get_settings()
    session = build_target_classification_session(
        yaml_config,
        runtime_settings,
        joined_ec_sources=versions.composite_physical
        in {"3.5.0", "3.6.0", "3.7.0", "4.0.0"},
        reviewed_enzyme_sources=reviewed_enzyme_sources,
        live_composite=None
        if historical or dry_run
        else (
            MergeService._path_to_table_name(config.merge.output_silver_path),
            MergeService._path_to_table_name(config.merge.output_gold_path),
        ),
        composite_contract=gold_contract_version,
        require_new_admission=not historical,
    )
    if session is None:
        raise ValueError("composite_target requires a target classification session")
    materialize_silver = None
    if versions.composite_physical == "3.3.0" and session.mode == "enrich":
        materialize_silver = partial(
            _materialize_v33_silver,
            table_name=MergeService._path_to_table_name(
                config.merge.output_silver_path
            ),
        )
    return target_classification_stage.CompositeTargetClassification(
        session,
        table_contract=versions.composite_physical,
        replay_capture=replay_capture,
        gold_contract_version=gold_contract_version,
        target_ec_policy=getattr(config, "target_ec_policy", None),
        materialize_silver=materialize_silver,
    )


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


install_lazy_exports(
    module_globals=globals(),
    public_exports=dict.fromkeys(
        ("configure_target_transformer", "select_target_transformer"),
        "bioetl.composition.factories.pipeline.transformer_builder",
    ),
    module_name=__name__,
    cache=True,
)
