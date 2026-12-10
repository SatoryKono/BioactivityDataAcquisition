"""Execute ADR-062 offline assay replay through production storage writers."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID

from iuphar_target_class.reviewed_enzyme_evidence import REVIEWED_ENZYME_SOURCE_FILES

from bioetl.application.composite.helpers.replay_context import (
    output_table_name,
    required_replay_tables,
    restore_field_groups,
    restore_merge_request,
)
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
    capture_scope,
    validate_capture_envelope,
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
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    PIPELINE_COMPOSITE_TARGET,
    bind_target_replay,
    validate_replay_config,
)
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    SYSTEM_COLUMNS_TO_DROP,
    CompositeTargetClassificationContext,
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
    digest_bytes,
    load_verified_json,
    publish_json,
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
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_replay_destinations,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_v40_replay_destinations,
)
from bioetl.infrastructure.time import SystemClock

if TYPE_CHECKING:
    from bioetl.application.composite.merger_orchestration import MergeExecutionRequest
    from bioetl.composition.factories.storage import StorageBundle

_FIELD_GROUPS = "field-groups.json"


def _bind_target_replay_destinations(
    scope: ExitStack,
    root: Path,
    destination: Path,
    config: CompositeConfig,
    objects: JsonDict,
) -> None:
    version = config.gold_contract_version
    if version not in {"1.6.0", "2.0.0"}:
        return
    output = destination / "output"
    silver = (
        output / "silver" / output_table_name(config.merge.output_silver_path, "silver")
    )
    gold = output / "gold" / output_table_name(config.merge.output_gold_path, "gold")
    if version == "2.0.0":
        scope.enter_context(
            isolated_target_v40_replay_destinations(
                silver, gold, destination=destination
            )
        )
        return
    sources = root / "reviewed-enzyme-sources"
    for name in REVIEWED_ENZYME_SOURCE_FILES:
        if (sources / name).is_file() != (f"reviewed-enzyme-sources/{name}" in objects):
            raise ValueError("reviewed enzyme replay source is missing or unbound")
    scope.enter_context(
        isolated_target_v36_replay_destinations(
            silver,
            gold,
            destination=destination,
            reviewed_source_root=sources,
        )
    )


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
    with capture_scope(classification_capture):
        logger = logger or NoOpLogger()
        envelope = verify_bundle(root, envelope_hash)
        validate_capture_envelope(
            envelope, capture_enabled=classification_capture is not None
        )
        objects = envelope["objects"]

        def verified_json(key: str) -> JsonDict:
            return load_verified_json(root, key, objects[key])

        if digest_bytes(Path("uv.lock").read_bytes()) != objects["uv.lock"]:
            raise ValueError("assay_replay_dependency_lock_mismatch")
        with (
            mapping_scope(
                mapping.restore_target_mapping(verified_json("target-mapping.json"))
                if envelope["pipeline"] == PIPELINE_COMPOSITE_TARGET
                else None
            ),
            ExitStack() as scope,
        ):
            config = CompositeConfig.from_dict(verified_json("config.json"))
            validate_replay_config(config, envelope)
            _bind_target_replay_destinations(scope, root, destination, config, objects)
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
                target_token = bind_target_replay(root, envelope)
                merger = build_composite_merge_service(
                    config=config,
                    storage=cast(CompositeMergeStorageProtocol, storage),
                    resolve_gold_schema=resolve_composite_gold_schema,
                    delta_reader=reader,
                    classification=CompositeTargetClassificationContext(
                        settings=settings, capture=classification_capture
                    ),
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
                await _verify_replayed_pair(root, destination, config, storage, logger)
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


async def _verify_replayed_pair(
    root: Path,
    destination: Path,
    config: CompositeConfig,
    storage: StorageBundle,
    logger: LoggerPort,
) -> None:
    """Compare both physical replay outputs with the sealed reference tables."""
    output_reader = DeltaReader(destination / "output", logger)
    layers: tuple[Literal["silver", "gold"], ...] = ("silver", "gold")
    paths: dict[str, Path] = {
        layer: storage.get_table_path(
            output_table_name(getattr(config.merge, f"output_{layer}_path"), layer),
            layer=layer,
        )
        for layer in layers
    }
    await verify_replay_outputs(root, output_reader, paths)
