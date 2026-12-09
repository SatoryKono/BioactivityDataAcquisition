"""Bind the active target deployment and share migration config validation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Protocol, cast

import yaml

from bioetl.domain.ports import LoggerPort, TargetClassificationInput
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.composite_replay_bundle import (
    confined_path,
    digest_bytes,
    verify_bundle,
)
from bioetl.infrastructure.storage.composite_replay_inputs import table_from_bytes
from bioetl.infrastructure.storage.delta.table_ops import resolve_delta_table_path
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _check_path,
)
from bioetl.infrastructure.storage.target_composite_rehearsal_candidates import (
    CompositeTargetRehearsalReplay,
    build_composite_target_rehearsal_candidates,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_deployment_binding,
    validate_rehearsal_paths,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

type ProfileLoader = Callable[[PipelineYamlConfig], LoadedIupharProfile | None]
type TablePathResolver = Callable[[Settings, PipelineYamlConfig], tuple[Path, Path]]
type SettingsLoader = Callable[[], Settings]
type ActiveResourceProtector = Callable[[dict[str, Path], Path], None]
type ReplayAssay = Callable[..., Awaitable[JsonDict]]


class _CompositeMergePaths(Protocol):
    """Merge destinations needed to resolve physical table paths."""

    @property
    def output_silver_path(self) -> str:
        """Return the silver merge destination path."""
        ...

    @property
    def output_gold_path(self) -> str:
        """Return the gold merge destination path."""
        ...


class CompositePathConfig(Protocol):
    """Minimal composite config surface for migration path resolution."""

    @property
    def merge(self) -> _CompositeMergePaths:
        """Return merge destinations for silver and gold outputs."""
        ...

    @property
    def gold_contract_version(self) -> str | None:
        """Return the declared gold contract version, if any."""
        ...


class _ReplayFrame(Protocol):
    """Tabular capture payload that can be projected to dict rows."""

    def to_dicts(self) -> list[dict[str, object]]:
        """Return row dictionaries for rehearsal candidate builders."""
        ...


class CompositeTargetReplaySnapshotView(Protocol):
    """Capture payload fields consumed by rehearsal candidate builders."""

    @property
    def classifier_inputs(self) -> Sequence[TargetClassificationInput]:
        """Return classifier inputs observed during the replay."""
        ...

    @property
    def pre_classification(self) -> _ReplayFrame:
        """Return the pre-classification frame from the replay."""
        ...

    @property
    def sealed_before_hash(self) -> _ReplayFrame:
        """Return the sealed-before-hash frame from the replay."""
        ...

    @property
    def run_id(self) -> str:
        """Return the replay run identifier."""
        ...

    @property
    def started_at(self) -> str:
        """Return the replay start timestamp."""
        ...


class CompositeTargetReplayCapture(Protocol):
    """Minimal capture surface used when building rehearsal candidates."""

    def snapshot(self) -> CompositeTargetReplaySnapshotView:
        """Return the completed capture payload for candidate builders."""
        ...


EntityDocument = dict[str, object]
_CANONICAL_TARGET_ENTITY = "entities/chembl/target.yaml"

# Canonical target.yaml from 5b0159d6730217d0474545d996d26210447e97ec, before the live V37 cutover.
_HISTORICAL_V31_CONFIG_SHA256 = (
    "caef823532c33732aac24350bca0feb3762df0e69bd37c1e9adb348785c3b83d"
)


def _rehearsal_source_digest(active: Path, *, historical_v31: bool) -> str:
    if historical_v31:
        return _HISTORICAL_V31_CONFIG_SHA256
    return sha256_file(active / _CANONICAL_TARGET_ENTITY)


def _table_path_to_name(path: str) -> str:
    """Convert a layer-qualified table path to a storage table name."""
    normalized = path.replace("\\", "/")
    for layer in ("silver/", "gold/", "bronze/"):
        if layer in normalized:
            idx = normalized.find(layer)
            return normalized[idx + len(layer) :]
    return path


def _entity_document(path: Path, *, payload: bytes | None = None) -> EntityDocument:
    value = yaml.safe_load(path.read_bytes() if payload is None else payload)
    if not isinstance(value, dict) or not isinstance(value.get("pipeline"), dict):
        raise ValueError("migration configuration must be a complete entity YAML")
    return cast(EntityDocument, value)


def _without_classification(document: EntityDocument) -> EntityDocument:
    value = deepcopy(document)
    pipeline = cast(EntityDocument, value["pipeline"])
    pipeline.pop("target_classification", None)
    return value


def _require_enrich_v31(pipeline: EntityDocument) -> TargetClassificationYamlConfig:
    classification = TargetClassificationYamlConfig.model_validate(
        pipeline.get("target_classification")
    )
    if classification.mode != "enrich":
        raise ValueError("deployment configuration must select enrich")
    if classification.to_domain().contract_version != "3.1.0":
        raise ValueError(
            "target candidate migration writes physical contract 3.1.0 only; "
            "3.2.0 requires a later migration"
        )
    return classification


def _composite_paths(
    settings: Settings, config: CompositePathConfig
) -> tuple[Path, Path]:
    paths = tuple(
        Path(
            resolve_delta_table_path(
                base_path=str(base),
                table_name=_table_path_to_name(output),
                flat_structure=False,
            )
        ).resolve()
        for base, output in (
            (settings.silver_path, config.merge.output_silver_path),
            (settings.gold_path, config.merge.output_gold_path),
        )
    )
    return paths[0], paths[1]


def _bind_target_deployment(
    paths: TargetMigrationPaths,
    *,
    settings: Settings | None,
    configs_root: Path | None,
    load_profile: ProfileLoader,
    load_settings: SettingsLoader,
    resolve_table_paths: TablePathResolver,
) -> TargetDeploymentBinding:
    """Permit a classification-only change at the canonical entity path."""
    checked = paths.checked()
    root = resolve_configs_root(configs_root).resolve()
    canonical = (root / _CANONICAL_TARGET_ENTITY).resolve()
    if checked["config"] != canonical or paths.workspace.resolve() != root.parent:
        raise ValueError("migration workspace/config must match the active config root")
    original = _entity_document(canonical)
    deployment = _entity_document(checked["candidate_config"])
    if _without_classification(original) != _without_classification(deployment):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast(EntityDocument, deployment["pipeline"])
    classification = _require_enrich_v31(pipeline)
    baseline = load_pipeline_config_uncached("chembl_target", configs_root=root)
    future = baseline.model_copy(update={"target_classification": classification})
    future = resolve_target_classification_profile(future).resolved_yaml_config
    profile = load_profile(future)
    if profile is None:
        raise ValueError("deployment has no admitted profile")
    active_settings = settings or load_settings()
    silver, gold = resolve_table_paths(active_settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("deployment resolves different physical target destinations")
    assay = load_pipeline_config_uncached("chembl_assay", configs_root=root)
    assay_gold = resolve_table_paths(active_settings, assay)[1].resolve()
    if assay_gold != checked["assay"]:
        raise ValueError("deployment resolves a different physical assay destination")
    settings_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "data_dir": str(active_settings.data_dir.resolve()),
                "configs_root": str(root),
                "silver": str(silver.resolve()),
                "gold": str(gold.resolve()),
                "assay": str(assay_gold),
            }
        )
    )
    return TargetDeploymentBinding(
        str(canonical),
        sha256_file(canonical),
        sha256_file(checked["candidate_config"]),
        str(silver.resolve()),
        str(gold.resolve()),
        profile.profile_sha256,
        settings_digest,
    )


async def build_target_rehearsal_from_replay(
    root: Path,
    envelope_hash: str,
    destination: Path,
    *,
    paths: TargetMigrationPaths,
    deployment: TargetDeploymentBinding,
    max_rows: int,
    replay_assay: ReplayAssay,
    capture_factory: Callable[[int], CompositeTargetReplayCapture],
    logger: LoggerPort | None = None,
) -> dict[str, object]:
    """Replay and build Composite candidates within an isolated rehearsal.

    The envelope's caller-supplied digest is an integrity pin, not independent
    proof of the source cohort or authority for a production cutover.
    """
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
    capture = capture_factory(max_rows)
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
        tables[layer] = table_from_bytes(data).to_pylist()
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
