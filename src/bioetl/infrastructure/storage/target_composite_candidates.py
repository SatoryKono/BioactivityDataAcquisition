"""Build isolated Composite target snapshots; this does not authorize promotion."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol, cast

import polars as pl
import pyarrow as pa
from pandera.pandas import DataFrameModel

from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    composite_classification_row_id,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
    composite_target_classification_hash,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionIdentity,
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_composite_candidate_io import (
    _prepare_gold,
    _write_candidate,
)
from bioetl.infrastructure.storage.target_composite_candidate_sources import (
    _check_locations,
    _freeze_composite_inputs,
    _load_sources,
    _SourceCohorts,
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    _index_rows,
    _validate_oracle,
    _validate_pair,
    _validate_rows,
    validate_composite_target_candidate,
)
from bioetl.infrastructure.storage.target_migration_composite_checks import _digest
from iuphar_target_class.stage0.io import sha256_file

_GoldProjector = Callable[[pl.DataFrame, object], pl.DataFrame]
_CommitJoined = Callable[..., Awaitable[None]]


class _CompositeStage(Protocol):
    """Classification operations the candidate store coordinates."""

    def apply(
        self,
        df: pl.DataFrame,
        *,
        run_id: str,
        started_at: datetime | None,
        dependency_frames: Mapping[str, pl.DataFrame] | None = None,
    ) -> pl.DataFrame: ...

    def seal_decision(self, df: pl.DataFrame) -> pl.DataFrame: ...

    def refresh_content_hash(self, df: pl.DataFrame) -> pl.DataFrame: ...

    def abandon(self, run_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class CompositeCandidateRequest:
    """Frozen cohorts and caller-supplied dependency frames and their hash index.

    Empty dependency frames mean no dependency provenance was supplied; the
    builder never reads or fetches missing dependencies on the caller's behalf.
    """

    paths: Mapping[str, Path]
    workspace: Path
    rehearsal_root: Path
    evidence_dir: Path
    frozen_inputs: Mapping[str, object]
    source_profile: str
    source_profile_sha256: str
    profile: LoadedIupharProfile
    classification_oracle: Mapping[str, Mapping[str, str | None]]
    source_anchor_oracle: Mapping[str, str]
    run_id: str
    attempt_id: str
    started_at: datetime
    dependency_frames: Mapping[str, pl.DataFrame] = field(default_factory=dict)
    frozen_dependency_hashes: Mapping[tuple[str, str], str] = field(
        default_factory=dict
    )


def freeze_composite_inputs(paths: Mapping[str, Path]) -> dict[str, object]:
    """Capture complete local source history without writing any source or manifest."""
    return _freeze_composite_inputs(paths)


def _check_frozen(
    request: CompositeCandidateRequest,
    *,
    dependency_hashes: Mapping[tuple[str, str], str],
) -> None:
    if freeze_composite_inputs(request.paths) != request.frozen_inputs:
        raise ValueError("Composite sources differ from the frozen occurrence")
    if dependency_hashes != request.frozen_dependency_hashes:
        raise ValueError(
            "Composite dependency hashes differ from the frozen occurrence"
        )


async def _prepare_candidates(
    request: CompositeCandidateRequest,
    stage: _CompositeStage,
    paths: Mapping[str, Path],
    source: _SourceCohorts,
    *,
    policy: CompositeRuntimePolicy,
    gold_schema: object,
    project_gold: _GoldProjector,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    silver = cast(
        pl.DataFrame,
        pl.from_arrow(
            pa.Table.from_pylist(
                source.silver_rows,
                schema=delta_schema_to_pyarrow(source.tables["silver"].schema()),
            )
        ),
    )
    silver = stage.apply(
        silver,
        run_id=request.run_id,
        started_at=request.started_at,
        dependency_frames=request.dependency_frames,
    )
    silver = stage.refresh_content_hash(stage.seal_decision(silver))
    new_silver = silver.to_dicts()
    new_index = _index_rows(new_silver, policy.target_id_columns)
    _validate_rows(
        "silver",
        source.silver_index,
        new_index,
        request.source_profile_sha256,
        policy,
        request.source_anchor_oracle,
    )
    new_gold = await _prepare_gold(
        silver,
        source.gold_rows,
        paths["candidate_composite_gold"],
        gold_fields=policy.gold_fields,
        schema=gold_schema,
        project_gold=project_gold,
    )
    new_gold_index = _index_rows(new_gold, policy.target_id_columns)
    _validate_rows(
        "gold",
        source.gold_index,
        new_gold_index,
        request.source_profile_sha256,
        policy,
        request.source_anchor_oracle,
    )
    _validate_pair(new_index, new_gold_index, policy)
    _validate_oracle(
        new_index,
        new_gold_index,
        request.classification_oracle,
        request.profile.profile_sha256,
        policy,
    )
    return new_silver, new_gold


def _write_sealed_candidates(
    request: CompositeCandidateRequest,
    paths: Mapping[str, Path],
    source: _SourceCohorts,
    new_silver: list[dict[str, object]],
    new_gold: list[dict[str, object]],
    *,
    policy: CompositeRuntimePolicy,
    targets: MergedTransactionTargets,
    identity: MergedTransactionIdentity,
    dependency_hashes: Mapping[tuple[str, str], str],
) -> dict[str, object]:
    metadata = {
        layer: MergedTransactionMetadata(
            identity.run_id,
            identity.attempt_id,
            identity.seal_digest,
            layer,
            getattr(targets, f"{layer}_table"),
        )
        for layer in ("silver", "gold")
    }
    for layer, rows, fields in (
        ("silver", new_silver, policy.silver_fields),
        ("gold", new_gold, policy.gold_fields),
    ):
        _write_candidate(
            paths[f"candidate_composite_{layer}"],
            source.tables[layer],
            rows,
            fields,
            metadata[layer],
        )
    if not verify_merged_commits(
        targets.silver_uri,
        targets.gold_uri,
        silver=metadata["silver"],
        gold=metadata["gold"],
    ):
        raise ValueError("Composite candidate commit identities are not verified")
    validation = validate_composite_target_candidate(
        paths,
        source_profile=request.source_profile,
        source_profile_sha256=request.source_profile_sha256,
        candidate_profile_sha256=request.profile.profile_sha256,
        classification_oracle=request.classification_oracle,
        source_anchor_oracle=request.source_anchor_oracle,
        runtime_policy=policy,
    )
    _check_frozen(request, dependency_hashes=dependency_hashes)
    return validation


async def _commit_candidates(
    request: CompositeCandidateRequest,
    stage: _CompositeStage,
    paths: Mapping[str, Path],
    source: _SourceCohorts,
    new_silver: list[dict[str, object]],
    new_gold: list[dict[str, object]],
    *,
    policy: CompositeRuntimePolicy,
    commit_joined: _CommitJoined,
    dependency_hashes: Mapping[tuple[str, str], str],
) -> dict[str, object]:
    targets = MergedTransactionTargets(
        str(paths["candidate_composite_silver"].resolve()),
        str(paths["candidate_composite_gold"].resolve()),
        paths["candidate_composite_silver"].name,
        paths["candidate_composite_gold"].name,
    )
    identity: MergedTransactionIdentity | None = None
    validation: dict[str, object] = {}

    def capture(seal: MergedTransactionIdentity | None) -> None:
        nonlocal identity
        identity = seal

    async def write() -> None:
        nonlocal validation
        if identity is None:
            raise ValueError("Composite evidence seal is required")
        validation = await asyncio.to_thread(
            _write_sealed_candidates,
            request,
            paths,
            source,
            new_silver,
            new_gold,
            policy=policy,
            targets=targets,
            identity=identity,
            dependency_hashes=dependency_hashes,
        )

    try:
        # Recovery takes this same pair lock when it verifies a sealed attempt.
        with merged_write_lock(targets.silver_uri, targets.gold_uri):
            await commit_joined(
                stage, request.run_id, write, targets=targets, on_seal=capture
            )
    except BaseException:
        if identity is None:
            stage.abandon(request.run_id)
        raise
    return validation


async def build_composite_candidates(
    request: CompositeCandidateRequest,
    *,
    stage: _CompositeStage,
    policy: CompositeRuntimePolicy,
    gold_schema: object,
    project_gold: _GoldProjector,
    commit_joined: _CommitJoined,
    dependency_hashes: Mapping[tuple[str, str], str],
    occurrence_id: Callable[[str], str],
) -> dict[str, object]:
    """Write two candidate versions, then publish evidence only after validation."""
    paths = _check_locations(
        request.paths,
        workspace=request.workspace,
        evidence_dir=request.evidence_dir,
        rehearsal_root=request.rehearsal_root,
    )
    if request.source_profile not in {"V31", "V32"}:
        raise ValueError("Composite source profile must be V31 or V32")
    if request.profile.classification_schema_version != "3.3.0":
        raise ValueError("Composite candidate requires a V33 computational profile")
    if not _digest(request.source_profile_sha256) or not _digest(
        request.profile.profile_sha256
    ):
        raise ValueError("Composite profile pins must be SHA-256 digests")
    _check_frozen(request, dependency_hashes=dependency_hashes)
    source = _load_sources(
        paths,
        source_profile=request.source_profile,
        source_profile_sha256=request.source_profile_sha256,
        source_anchor_oracle=request.source_anchor_oracle,
        policy=policy,
    )
    ready = False
    try:
        new_silver, new_gold = await _prepare_candidates(
            request,
            stage,
            paths,
            source,
            policy=policy,
            gold_schema=gold_schema,
            project_gold=project_gold,
        )
        _check_frozen(request, dependency_hashes=dependency_hashes)
        for layer in ("silver", "gold"):
            shutil.copytree(
                paths[f"composite_{layer}"], paths[f"candidate_composite_{layer}"]
            )
        _check_frozen(request, dependency_hashes=dependency_hashes)
        ready = True
    finally:
        if not ready:
            stage.abandon(request.run_id)

    validation = await _commit_candidates(
        request,
        stage,
        paths,
        source,
        new_silver,
        new_gold,
        policy=policy,
        commit_joined=commit_joined,
        dependency_hashes=dependency_hashes,
    )
    manifest = request.evidence_dir / occurrence_id(request.run_id) / "manifest.json"
    return {
        "status": "complete",
        "validation": validation,
        "evidence_manifest": {
            "immutable_uri": manifest.resolve().as_uri(),
            "sha256": sha256_file(manifest),
        },
    }


def build_composite_runtime_policy() -> CompositeRuntimePolicy:
    """Bind trusted Composite classification constants for storage validators."""
    silver = target_classification_fields_for_version("3.3.0")
    gold = COMPOSITE_CLASSIFICATION_V12_FIELDS
    schema_cls = resolve_composite_gold_schema("target", version="1.2.0")
    if schema_cls is None:
        raise ValueError("composite target Gold schema 1.2.0 is required")
    schema = cast(type[DataFrameModel], schema_cls).to_schema()

    def source_fields(profile: str) -> frozenset[str]:
        version = "3.1.0" if profile == "V31" else "3.2.0"
        return frozenset(target_classification_fields_for_version(version))

    return CompositeRuntimePolicy(
        SOURCE_HASH_FIELD,
        TARGET_ID_COLUMNS,
        composite_target_classification_hash,
        COMPOSITE_CLASSIFICATION_OWNER,
        silver,
        gold,
        TARGET_CLASSIFICATION_V33_FIELDS,
        source_fields,
        lambda frame: schema.validate(frame, lazy=True),
        lambda frame: schema.select_columns(list(gold)).validate(frame, lazy=True),
        composite_classification_row_id,
    )


__all__ = [
    "CompositeCandidateRequest",
    "build_composite_candidates",
    "build_composite_runtime_policy",
    "freeze_composite_inputs",
]
