"""Build isolated Composite target snapshots; this does not authorize promotion."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Awaitable, Callable, Mapping
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol, cast

import polars as pl
import pyarrow as pa

from bioetl.domain.types.merged_transaction import (
    MergedTransactionIdentity,
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_composite_candidate_io import (
    _physical_candidate,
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
) -> tuple[pa.Table, pa.Table]:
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
    new_silver = _physical_candidate(
        source.tables["silver"], silver.to_dicts(), policy.silver_fields
    )
    new_index = _index_rows(new_silver.to_pylist(), policy.target_id_columns)
    _validate_rows(
        "silver",
        source.silver_index,
        new_index,
        request.source_profile_sha256,
        policy,
        request.source_anchor_oracle,
    )
    gold_rows = await _prepare_gold(
        silver,
        source.gold_rows,
        paths["candidate_composite_gold"],
        gold_fields=policy.gold_fields,
        schema=gold_schema,
        project_gold=project_gold,
    )
    new_gold = _physical_candidate(source.tables["gold"], gold_rows, policy.gold_fields)
    policy.validate_gold_rows(new_gold.to_pandas())
    new_gold_index = _index_rows(new_gold.to_pylist(), policy.target_id_columns)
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
    new_silver: pa.Table,
    new_gold: pa.Table,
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
    for layer, data in (("silver", new_silver), ("gold", new_gold)):
        _write_candidate(
            paths[f"candidate_composite_{layer}"],
            source.tables[layer],
            data,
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
    new_silver: pa.Table,
    new_gold: pa.Table,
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
        worker = asyncio.create_task(
            asyncio.to_thread(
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
        )
        try:
            validation = await asyncio.shield(worker)
        except asyncio.CancelledError:
            while not worker.done():
                with suppress(asyncio.CancelledError):
                    await asyncio.shield(worker)
            worker.result()
            raise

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
        with ExitStack() as cleanup:
            for layer in ("silver", "gold"):
                destination = paths[f"candidate_composite_{layer}"]
                destination.mkdir(parents=True, exist_ok=False)
                cleanup.callback(shutil.rmtree, destination)
                shutil.copytree(
                    paths[f"composite_{layer}"], destination, dirs_exist_ok=True
                )
            _check_frozen(request, dependency_hashes=dependency_hashes)
            ready = True
            cleanup.pop_all()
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


__all__ = [
    "CompositeCandidateRequest",
    "build_composite_candidates",
    "freeze_composite_inputs",
]
