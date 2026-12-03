"""Execute ADR-062 offline assay replay through production storage writers."""

from __future__ import annotations


from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import Token
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID

from bioetl.application.composite.helpers.replay_context import (
    output_table_name,
    required_replay_tables,
    restore_field_groups,
    restore_merge_request,
)
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.runtime_wiring_api import (
    JOIN_KEY_NORMALIZATION_POLICIES,
    EnrichmentCrossValidator,
)
from bioetl.application.ports.storage import CompositeMergeStorageProtocol
from bioetl.application.services.run_reports.observations import (
    bind_run_observations,
    reset_run_observations,
)
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    SYSTEM_COLUMNS_TO_DROP,
    build_composite_merge_service,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.mapping.protein_class_target_type import (
    scoped_protein_class_target_type_mapping as mapping_scope,
)
from bioetl.domain.ports import LoggerPort
from bioetl.domain.ports.noop import NoOpMetrics, NoOpTracing
from bioetl.domain.types import JsonDict, RunID, RunType
from bioetl.domain.value_objects.run_context import RunContext
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.config.settings_api import Settings
import bioetl.infrastructure.config.protein_class_target_type_loader as mapping
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.composite_replay_bundle import (
    SUPPORTED_COMPOSITES,
    TARGET_CLASSIFICATION_CONFIG,
    digest_bytes,
    load_verified_json,
    publish_json,
    restore_target_classification_config,
    verify_bundle,
)
from bioetl.infrastructure.storage.composite_replay_evidence import (
    verification_receipt,
    verify_replay_outputs,
)
from bioetl.infrastructure.storage.composite_replay_inputs import (
    CompositeReplayInputReader,
)
from bioetl.infrastructure.storage.delta_reader import DeltaReader
from bioetl.infrastructure.time import SystemClock

if TYPE_CHECKING:
    from bioetl.application.composite.merger_orchestration import MergeExecutionRequest
    from bioetl.composition.factories.storage import StorageBundle

_TARGET_DEPENDENCY = "target-dependency.json"
_PIPELINE_COMPOSITE_TARGET = "composite_target"
_ERR_TARGET_DEP_MISSING = "composite_replay_target_dependency_missing"
_ERR_TARGET_DEP_INVALID = "composite_replay_target_dependency_invalid"
_ERR_TARGET_DEP_MISMATCH = "composite_replay_target_dependency_mismatch"
_ERR_REPLAY_UNSUPPORTED = "assay_replay_config_not_supported"
_FIELD_GROUPS = "field-groups.json"
_TARGET_CONFIG = "target_config"
_TARGET_CLASSIFICATION = "target_classification"


def bootstrap_replay_storage(
    config: CompositeConfig,
    request: MergeExecutionRequest,
    settings: Settings,
    logger: LoggerPort,
) -> StorageBundle:
    """Build replay writers using the original request identity and timestamp."""
    assert request.metadata_timestamp is not None
    return bootstrap_storage_adapter(
        run_context=RunContext(
            run_id=RunID(UUID(request.run_id)),
            run_type=RunType.REBUILD,
            started_at=request.metadata_timestamp,
            pipeline_name=config.name,
            provider="composite",
            entity=config.name.removeprefix("composite_"),
        ),
        logger=logger,
        metrics=NoOpMetrics(),
        tracing=NoOpTracing(),
        settings=settings,
    )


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


async def replay_assay(
    root: Path,
    envelope_hash: str,
    destination: Path,
    *,
    logger: LoggerPort | None = None,
    classification_capture: CompositeTargetReplayRecorder | None = None,
) -> JsonDict:
    """Rebuild and compare physical outputs, optionally capturing diagnostics.

    The row-limited capture is released after comparison, receipt and cleanup.
    It does not admit migration or establish replay-bundle authenticity.
    """
    with _capture_scope(classification_capture):
        logger = logger or NoOpLogger()
        envelope = verify_bundle(root, envelope_hash)
        _validate_capture_envelope(
            envelope, capture_enabled=classification_capture is not None
        )
        objects = envelope["objects"]

        def verified_json(key: str) -> JsonDict:
            return load_verified_json(root, key, objects[key])

        if digest_bytes(Path("uv.lock").read_bytes()) != objects["uv.lock"]:
            raise ValueError("assay_replay_dependency_lock_mismatch")
        with mapping_scope(
            mapping.restore_target_mapping(verified_json("target-mapping.json"))
            if envelope["pipeline"] == _PIPELINE_COMPOSITE_TARGET
            else None
        ):
            config = CompositeConfig.from_dict(verified_json("config.json"))
            _validate_replay_config(config, envelope)
            reader = CompositeReplayInputReader(
                root / "inputs", envelope_sha256=envelope["input_snapshot_fingerprint"]
            )
            request = restore_merge_request(
                config, envelope["request"], envelope["run_id"]
            )
            reader.validate_required_tables(required_replay_tables(request))
            assert request.metadata_timestamp is not None
            destination.mkdir(parents=True, exist_ok=False)
            settings = Settings.model_validate(
                {
                    "data_dir": destination,
                    "pipeline": verified_json("pipeline-settings.json"),
                }
            )
            storage = bootstrap_replay_storage(config, request, settings, logger)
            observation_token = bind_run_observations()
            target_token = None
            try:
                target_token = _bind_target_replay(root, envelope)
                merger = build_composite_merge_service(
                    config=config,
                    storage=cast(CompositeMergeStorageProtocol, storage),
                    resolve_gold_schema=resolve_composite_gold_schema,
                    delta_reader=reader,
                    classification_settings=settings,
                    classification_capture=classification_capture,
                    field_group_registry=restore_field_groups(
                        verified_json(_FIELD_GROUPS)
                    )
                    if _FIELD_GROUPS in objects
                    else None,
                    cross_validator=EnrichmentCrossValidator(
                        config=config.cross_validation, logger=logger
                    )
                    if config.cross_validation.enabled
                    else None,
                    logger=logger,
                    system_columns_to_drop=SYSTEM_COLUMNS_TO_DROP,
                    normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
                    clock=SystemClock(),
                )
                result = await merger.execute_request(request)
                output_reader = DeltaReader(destination / "output", logger)
                layers: tuple[Literal["silver", "gold"], ...] = ("silver", "gold")
                paths: dict[str, Path] = {
                    layer: storage.get_table_path(
                        output_table_name(
                            getattr(config.merge, f"output_{layer}_path"), layer
                        ),
                        layer=layer,
                    )
                    for layer in layers
                }
                await verify_replay_outputs(root, output_reader, paths)
                receipt = verification_receipt(
                    destination, envelope_hash, request.run_id, result.records_merged
                )
                publish_json(destination, "verification.json", receipt)
                return receipt
            finally:
                try:
                    await storage.aclose()
                finally:
                    if target_token is not None:
                        reset_target_classification_dependency(target_token)
                    reset_run_observations(observation_token)


def _validate_replay_config(config: CompositeConfig, envelope: JsonDict) -> None:
    """Reject foreign families and legacy envelopes with uncaptured dependencies."""
    if config.name not in SUPPORTED_COMPOSITES or config.name != envelope["pipeline"]:
        raise ValueError(_ERR_REPLAY_UNSUPPORTED)
    if envelope["version"] == "assay-parent-replay-v1" and config.dependencies:
        raise ValueError(_ERR_REPLAY_UNSUPPORTED)
