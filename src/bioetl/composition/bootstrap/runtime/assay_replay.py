"""Execute ADR-062 offline assay replay through production storage writers."""

from __future__ import annotations


from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import Token
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID

from bioetl.application.ports.storage import CompositeMergeStorageProtocol
from bioetl.application.services.run_reports.observations import (
    bind_run_observations,
    reset_run_observations,
)
from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.application.composite.runtime_wiring_api import (
    JOIN_KEY_NORMALIZATION_POLICIES,
    EnrichmentCrossValidator,
)
from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    build_composite_merge_service,
    SYSTEM_COLUMNS_TO_DROP,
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
    confined_path,
    digest_bytes,
    load_verified_json,
    publish_json,
    restore_target_classification_config,
    verify_bundle,
)
from bioetl.infrastructure.storage.composite_replay_evidence import (
    verify_replay_outputs,
    verification_receipt,
)
from bioetl.infrastructure.storage.composite_replay_inputs import (
    CompositeReplayInputReader,
)
from bioetl.infrastructure.storage.delta_reader import DeltaReader
from bioetl.infrastructure.time import SystemClock
from bioetl.application.composite.helpers.replay_context import (
    output_table_name,
    required_replay_tables,
    restore_field_groups,
    restore_merge_request,
)

if TYPE_CHECKING:
    from bioetl.application.composite.helpers.target_classification_stage import (
        CompositeTargetReplayCapture,
    )
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        TargetMigrationPaths,
    )
    from bioetl.infrastructure.storage.target_deployment_binding import (
        TargetDeploymentBinding,
    )

_TARGET_DEPENDENCY = "target-dependency.json"


def _bind_target_replay(
    root: Path, envelope: JsonDict
) -> Token[dict[str, object] | None] | None:
    if envelope["pipeline"] != "composite_target":
        return None
    objects = envelope["objects"]
    if _TARGET_DEPENDENCY not in objects or TARGET_CLASSIFICATION_CONFIG not in objects:
        raise ValueError("composite_replay_target_dependency_missing")
    payload = load_verified_json(root, _TARGET_DEPENDENCY, objects[_TARGET_DEPENDENCY])
    original = payload.get("target_config")
    if not isinstance(original, dict):
        raise ValueError("composite_replay_target_dependency_invalid")
    sealed_config = load_verified_json(
        root, TARGET_CLASSIFICATION_CONFIG, objects[TARGET_CLASSIFICATION_CONFIG]
    )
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


@contextmanager
def _capture_scope(
    capture: CompositeTargetReplayCapture | None,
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


async def replay_assay(
    root: Path,
    envelope_hash: str,
    destination: Path,
    *,
    logger: LoggerPort | None = None,
    classification_capture: CompositeTargetReplayCapture | None = None,
) -> JsonDict:
    """Rebuild and compare physical outputs, optionally capturing diagnostics.

    The row-limited capture is released only after output comparison, receipt
    publication and resource cleanup. It does not itself admit a migration or
    establish authenticity of the supplied replay bundle.
    """
    with _capture_scope(classification_capture):
        logger = logger or NoOpLogger()
        envelope = verify_bundle(root, envelope_hash)
        if (
            classification_capture is not None
            and envelope["pipeline"] != "composite_target"
        ):
            raise ValueError("target replay capture requires composite_target")
        objects = envelope["objects"]

        def verified_json(key: str) -> JsonDict:
            return load_verified_json(root, key, objects[key])

        field_key = "field-groups.json"
        if digest_bytes(Path("uv.lock").read_bytes()) != objects["uv.lock"]:
            raise ValueError("assay_replay_dependency_lock_mismatch")
        with mapping_scope(
            mapping.restore_target_mapping(verified_json("target-mapping.json"))
            if envelope["pipeline"] == "composite_target"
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
            storage = bootstrap_storage_adapter(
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
                    field_group_registry=restore_field_groups(verified_json(field_key))
                    if field_key in objects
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


async def build_target_rehearsal_from_replay(
    root: Path,
    envelope_hash: str,
    destination: Path,
    *,
    paths: TargetMigrationPaths,
    deployment: TargetDeploymentBinding,
    max_rows: int,
    logger: LoggerPort | None = None,
) -> dict[str, object]:
    """Replay and build Composite candidates within an isolated rehearsal.

    The envelope's caller-supplied digest is an integrity pin, not independent
    proof of the source cohort or authority for a production cutover.
    """
    import pyarrow as pa

    from bioetl.application.composite.helpers.target_classification_stage import (
        CompositeTargetReplayCapture,
    )
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _check_path,
    )
    from bioetl.infrastructure.storage.target_composite_candidate_builder import (
        CompositeTargetRehearsalReplay,
        build_composite_target_rehearsal_candidates,
    )
    from bioetl.infrastructure.storage.target_deployment_binding import (
        validate_deployment_binding,
        validate_rehearsal_paths,
    )

    if deployment.role != "rehearsal":
        raise ValueError("candidate replay is restricted to rehearsal")
    if Path(deployment.approved_workspace).resolve() != paths.workspace.resolve():
        raise ValueError("candidate replay workspace differs from its binding")
    checked = paths.checked(isolated_rehearsal=True)
    validate_deployment_binding(checked, deployment)
    destination = destination.absolute()
    _check_path(destination, paths.workspace.resolve(strict=True))
    validate_rehearsal_paths(
        {"replay": destination},
        workspace=paths.workspace,
        rehearsal_root=Path(deployment.rehearsal_root),
    )
    destination = destination.resolve()
    protected = (*checked.values(), root.resolve())
    if any(
        destination == path
        or destination.is_relative_to(path)
        or path.is_relative_to(destination)
        for path in protected
    ):
        raise ValueError("candidate replay overlaps a migration resource or input")
    capture = CompositeTargetReplayCapture(max_rows=max_rows)
    receipt = await replay_assay(
        root,
        envelope_hash,
        destination,
        logger=logger,
        classification_capture=capture,
    )
    envelope = verify_bundle(root, envelope_hash)
    if envelope["pipeline"] != "composite_target":
        raise ValueError("candidate replay requires composite_target")
    tables = {}
    for layer in ("silver", "gold"):
        name = f"expected/{layer}.arrow"
        data = confined_path(root, name).read_bytes()
        if digest_bytes(data) != envelope["objects"][name]:
            raise ValueError("candidate replay output digest mismatch")
        tables[layer] = pa.ipc.open_file(pa.BufferReader(data)).read_all().to_pylist()
    snapshot = capture.snapshot()
    candidate = build_composite_target_rehearsal_candidates(
        paths,
        deployment,
        CompositeTargetRehearsalReplay(
            silver=tables["silver"],
            gold=tables["gold"],
            classifier_inputs=snapshot.classifier_inputs,
            pre_classification=snapshot.pre_classification.to_dicts(),
            sealed_before_hash=snapshot.sealed_before_hash.to_dicts(),
            run_id=snapshot.run_id,
            run_started_at=snapshot.started_at,
        ),
    )
    return {"replay": receipt, "candidate": candidate}


def _validate_replay_config(config: CompositeConfig, envelope: JsonDict) -> None:
    """Reject foreign families and legacy envelopes with uncaptured dependencies."""
    if config.name not in SUPPORTED_COMPOSITES or config.name != envelope["pipeline"]:
        raise ValueError("assay_replay_config_not_supported")
    if envelope["version"] == "assay-parent-replay-v1" and config.dependencies:
        raise ValueError("assay_replay_config_not_supported")
