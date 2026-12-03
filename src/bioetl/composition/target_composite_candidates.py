"""Build isolated Composite target snapshots; this does not authorize promotion."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

import polars as pl
import pyarrow as pa

from bioetl.application.composite.helpers.target_classification_features import (
    TARGET_ID_COLUMNS,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    SealIdentity,
    commit_joined_classification,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.composition._target_composite_candidate_io import (
    _prepare_gold,
    _write_candidate,
)
from bioetl.composition._target_composite_candidate_sources import (
    _SourceCohorts,
    _check_locations,
    _freeze_composite_inputs,
    _load_sources,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    composite_classification_run_id,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    composite_target_classification_hash as _row_hash,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LoadedIupharProfile,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    _digest,
    _index_rows,
    _validate_oracle,
    _validate_pair,
    _validate_rows,
    validate_composite_target_candidate,
)
from iuphar_target_class.stage0.io import sha256_file

_SILVER_FIELDS = target_classification_fields_for_version("3.3.0")
_POLICY = CompositeRuntimePolicy(SOURCE_HASH_FIELD, TARGET_ID_COLUMNS, _row_hash)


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


def _check_frozen(request: CompositeCandidateRequest) -> None:
    if freeze_composite_inputs(request.paths) != request.frozen_inputs:
        raise ValueError("Composite sources differ from the frozen occurrence")
    if source_hashes(request.dependency_frames) != request.frozen_dependency_hashes:
        raise ValueError(
            "Composite dependency hashes differ from the frozen occurrence"
        )


def _make_stage(request: CompositeCandidateRequest) -> CompositeTargetClassification:
    adapter = IupharTargetClassificationAdapter(request.profile, table_contract="3.3.0")
    store = LocalTargetClassificationEvidenceStore(
        request.evidence_dir,
        mode="enrich",
        snapshot_manifest_sha256=request.profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=request.profile.profile_sha256,
        normalization_version=request.profile.normalization_version,
        rules_version=request.profile.rules_version,
        classification_schema_version=request.profile.classification_schema_version,
        matching_policy_version=request.profile.matching_policy_version,
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=store,
        mode="enrich",
        normalization_version=request.profile.normalization_version,
        rules_version=request.profile.rules_version,
        classification_schema_version=request.profile.classification_schema_version,
        matching_policy_version=request.profile.matching_policy_version,
        occurrence_id_factory=lambda: request.attempt_id,
    )
    return CompositeTargetClassification(session, table_contract="3.3.0")


async def _prepare_candidates(
    request: CompositeCandidateRequest,
    stage: CompositeTargetClassification,
    paths: Mapping[str, Path],
    source: _SourceCohorts,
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
    new_index = _index_rows(new_silver, TARGET_ID_COLUMNS)
    _validate_rows(
        "silver",
        source.silver_index,
        new_index,
        request.source_profile_sha256,
        _POLICY,
        request.source_anchor_oracle,
    )
    new_gold = await _prepare_gold(
        silver, source.gold_rows, paths["candidate_composite_gold"]
    )
    new_gold_index = _index_rows(new_gold, TARGET_ID_COLUMNS)
    _validate_rows(
        "gold",
        source.gold_index,
        new_gold_index,
        request.source_profile_sha256,
        _POLICY,
        request.source_anchor_oracle,
    )
    _validate_pair(new_index, new_gold_index, TARGET_ID_COLUMNS)
    _validate_oracle(
        new_index,
        new_gold_index,
        request.classification_oracle,
        request.profile.profile_sha256,
    )
    return new_silver, new_gold


async def _commit_candidates(
    request: CompositeCandidateRequest,
    stage: CompositeTargetClassification,
    paths: Mapping[str, Path],
    source: _SourceCohorts,
    new_silver: list[dict[str, object]],
    new_gold: list[dict[str, object]],
) -> dict[str, object]:
    targets = MergedTransactionTargets(
        str(paths["candidate_composite_silver"].resolve()),
        str(paths["candidate_composite_gold"].resolve()),
        paths["candidate_composite_silver"].name,
        paths["candidate_composite_gold"].name,
    )
    identity: SealIdentity | None = None
    validation: dict[str, object] = {}

    def capture(seal: SealIdentity | None) -> None:
        nonlocal identity
        identity = seal

    async def write() -> None:
        nonlocal validation
        if identity is None:
            raise ValueError("Composite evidence seal is required")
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
            ("silver", new_silver, _SILVER_FIELDS),
            ("gold", new_gold, COMPOSITE_CLASSIFICATION_V12_FIELDS),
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
            runtime_policy=_POLICY,
        )
        _check_frozen(request)

    try:
        # Recovery takes this same pair lock when it verifies a sealed attempt.
        with merged_write_lock(targets.silver_uri, targets.gold_uri):
            await commit_joined_classification(
                stage, request.run_id, write, targets=targets, on_seal=capture
            )
    except BaseException:
        if identity is None:
            stage.abandon(request.run_id)
        raise
    return validation


async def build_composite_candidates(
    request: CompositeCandidateRequest,
) -> dict[str, object]:
    """Write two candidate versions, then publish evidence only after validation.

    Sources and outputs are separate; callers must supply a prior frozen snapshot
    and independent full-cohort projection/anchor evidence. Failed occurrences
    are retained for inspection, never retried or promoted here. Source freeze
    checks are point-in-time checks; callers must keep source writers quiescent.
    """
    paths = _check_locations(request)
    if request.source_profile not in {"V31", "V32"}:
        raise ValueError("Composite source profile must be V31 or V32")
    if request.profile.classification_schema_version != "3.3.0":
        raise ValueError("Composite candidate requires a V33 computational profile")
    if not _digest(request.source_profile_sha256) or not _digest(
        request.profile.profile_sha256
    ):
        raise ValueError("Composite profile pins must be SHA-256 digests")
    _check_frozen(request)
    source = _load_sources(request, paths, _POLICY, _SILVER_FIELDS)
    stage = _make_stage(request)
    ready = False
    try:
        new_silver, new_gold = await _prepare_candidates(request, stage, paths, source)
        _check_frozen(request)
        for layer in ("silver", "gold"):
            shutil.copytree(
                paths[f"composite_{layer}"], paths[f"candidate_composite_{layer}"]
            )
        _check_frozen(request)
        ready = True
    finally:
        if not ready:
            stage.abandon(request.run_id)

    validation = await _commit_candidates(
        request, stage, paths, source, new_silver, new_gold
    )
    occurrence = composite_classification_run_id(request.run_id)
    manifest = request.evidence_dir / occurrence / "manifest.json"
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
