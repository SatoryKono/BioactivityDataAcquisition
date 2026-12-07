"""Build isolated Composite V33 candidates from observed replay output.

This is not production admission: the caller must separately authenticate the
replay bundle and prove its input, code and profile provenance.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake

from bioetl.domain.ports import TargetClassificationInput
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_rehearsal_files_local,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_deployment_binding,
)
from bioetl.infrastructure.storage.target_migration_composite_validation import (
    _index,
    validate_composite_target_comparison,
    validate_composite_target_v33_bindings,
    validate_composite_target_v33_classifier_replay,
    validate_composite_target_v33_silver_hashes,
)
from bioetl.infrastructure.storage.target_migration_delta_history import (
    _validate_v33_delta_history,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    GOLD_SCD_COLUMNS,
    read_delta,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    _candidate_table_contract,
    _load_candidate_profile,
)


@dataclass(frozen=True, slots=True)
class CompositeTargetRehearsalReplay:
    """Caller-supplied observations from one V33 Composite execution."""

    silver: Sequence[Mapping[str, object]]
    gold: Sequence[Mapping[str, object]]
    classifier_inputs: Sequence[TargetClassificationInput]
    pre_classification: Sequence[Mapping[str, object]]
    sealed_before_hash: Sequence[Mapping[str, object]]
    run_id: str
    run_started_at: str


_IS_CURRENT = "_is_current"
_ERR_GOLD_COHORT = "composite replay Gold current cohort differs"


def _current_gold_rows(
    indexed: Mapping[tuple[str, object], Mapping[str, object]],
) -> dict[str, Mapping[str, object]]:
    return {
        identity: row
        for (identity, _), row in indexed.items()
        if row.get(_IS_CURRENT) is not False
    }


def _require_gold_current_cohort(
    current_old: Mapping[str, Mapping[str, object]],
    current_new: Mapping[str, Mapping[str, object]],
    fresh: Mapping[tuple[str, object], Mapping[str, object]],
) -> None:
    if (
        not current_new
        or len(current_new) != len(fresh)
        or current_old.keys() != current_new.keys()
    ):
        raise ValueError(_ERR_GOLD_COHORT)


def _project_current_gold_row(
    source: Mapping[str, object],
    replay_row: Mapping[str, object],
) -> dict[str, object]:
    projected = {
        key: value for key, value in replay_row.items() if key not in GOLD_SCD_COLUMNS
    }
    projected.update({key: source[key] for key in GOLD_SCD_COLUMNS if key in source})
    return projected


def _gold_candidate(
    original: Sequence[Mapping[str, object]],
    replay: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    """Retain closed rows and restore source SCD metadata on current rows."""
    old = _index(original)
    fresh = _index(replay)
    current_old = _current_gold_rows(old)
    current_new = _current_gold_rows(fresh)
    _require_gold_current_cohort(current_old, current_new, fresh)
    additions = set(next(iter(current_new.values()))) - set(next(iter(old.values())))
    additions -= GOLD_SCD_COLUMNS
    result: list[dict[str, object]] = []
    for (identity, _), row in old.items():
        if row.get(_IS_CURRENT) is False:
            result.append({**dict.fromkeys(additions), **row})
        else:
            result.append(_project_current_gold_row(row, current_new[identity]))
    validate_composite_target_comparison(original, result)
    return result


def _write_candidate(
    source: Path, destination: Path, rows: Sequence[Mapping[str, object]]
) -> None:
    """Append a single version to a fresh copy, retaining all original files."""
    if not rows or any(set(row) != set(rows[0]) for row in rows):
        raise ValueError("composite candidate rows have inconsistent columns")
    table = DeltaTable(str(source))
    old_schema = delta_schema_to_pyarrow(table.schema())
    additions = set(rows[0]) - set(old_schema.names)
    schema = pa.schema(
        [*old_schema, *(pa.field(name, pa.string()) for name in sorted(additions))]
    )
    output = pa.Table.from_pylist([dict(row) for row in rows], schema=schema)
    shutil.copytree(source, destination)
    write_deltalake(
        str(destination),
        output,
        mode="overwrite",
        schema_mode="merge" if additions else None,
        partition_by=table.metadata().partition_columns or None,
        post_commithook_properties=PostCommitHookProperties(
            create_checkpoint=False, cleanup_expired_logs=False
        ),
    )
    _validate_v33_delta_history(source, destination)


def _checked_rehearsal_paths(
    paths: TargetMigrationPaths, deployment: TargetDeploymentBinding
) -> dict[str, Path]:
    """Validate the occurrence and require fresh Composite destinations."""
    if deployment.role != "rehearsal":
        raise ValueError("composite candidate builder is restricted to rehearsal")
    if Path(deployment.approved_workspace).resolve() != paths.workspace.resolve():
        raise ValueError("composite rehearsal workspace differs from its binding")
    checked = paths.checked(isolated_rehearsal=True)
    validate_deployment_binding(checked, deployment)
    if _candidate_table_contract(checked) != "3.3.0":
        raise ValueError("composite candidate builder requires contract 3.3.0")
    for name in ("candidate_composite_silver", "candidate_composite_gold"):
        if checked[name].exists():
            raise ValueError("composite candidate destination already exists")
    return checked


def build_composite_target_rehearsal_candidates(
    paths: TargetMigrationPaths,
    deployment: TargetDeploymentBinding,
    replay: CompositeTargetRehearsalReplay,
) -> dict[str, object]:
    """Build two fresh Delta candidates inside a fenced rehearsal workspace.

    This validates replayed classifier decisions, Silver hash inputs, the
    standalone/Silver/Gold linkage, row preservation and physical Delta history.
    Caller-supplied observations are not authenticated by these checks and
    therefore cannot authorize a live promotion. A failed build is retained for
    inspection and must not be reused as a completed occurrence.
    """
    checked = _checked_rehearsal_paths(paths, deployment)
    sources = ("composite_silver", "composite_gold", "candidate_silver")
    for name in sources:
        _assert_rehearsal_files_local(checked[name])
    before = {name: _tree_hashes(checked[name]) for name in sources}
    profile = _load_candidate_profile(checked, workspace=paths.workspace)
    if profile.profile_sha256 != deployment.profile_sha256:
        raise ValueError("composite candidate profile differs from its binding")
    validate_composite_target_v33_classifier_replay(
        replay.silver,
        replay.classifier_inputs,
        profile=profile,
        run_id=replay.run_id,
        run_started_at=replay.run_started_at,
    )
    validate_composite_target_v33_silver_hashes(
        replay.pre_classification, replay.sealed_before_hash, replay.silver
    )
    original_silver = read_delta(checked["composite_silver"])
    original_gold = read_delta(checked["composite_gold"])
    silver = [dict(row) for row in replay.silver]
    gold = _gold_candidate(original_gold, replay.gold)
    validate_composite_target_comparison(original_silver, silver)
    validate_composite_target_v33_bindings(
        silver,
        gold,
        read_delta(checked["candidate_silver"]),
        profile_sha256=profile.profile_sha256,
    )
    if any(_tree_hashes(checked[name]) != before[name] for name in sources):
        raise ValueError("composite rehearsal sources changed during validation")
    for name, rows in (("silver", silver), ("gold", gold)):
        _write_candidate(
            checked["composite_" + name],
            checked["candidate_composite_" + name],
            rows,
        )
    if any(_tree_hashes(checked[name]) != before[name] for name in sources):
        raise ValueError("composite rehearsal sources changed during candidate build")
    validate_deployment_binding(checked, deployment)
    _load_candidate_profile(checked, workspace=paths.workspace)
    actual_silver = read_delta(checked["candidate_composite_silver"])
    actual_gold = read_delta(checked["candidate_composite_gold"])
    validate_composite_target_comparison(original_silver, actual_silver)
    validate_composite_target_comparison(original_gold, actual_gold)
    validate_composite_target_v33_classifier_replay(
        actual_silver,
        replay.classifier_inputs,
        profile=profile,
        run_id=replay.run_id,
        run_started_at=replay.run_started_at,
    )
    validate_composite_target_v33_silver_hashes(
        replay.pre_classification, replay.sealed_before_hash, actual_silver
    )
    validate_composite_target_v33_bindings(
        actual_silver,
        actual_gold,
        read_delta(checked["candidate_silver"]),
        profile_sha256=profile.profile_sha256,
    )
    return {
        "status": "isolated_candidate_built",
        "scope": "caller-supplied replay; provenance and production admission not verified",
        "rows": {"silver": len(silver), "gold": len(gold)},
    }


__all__ = [
    "CompositeTargetRehearsalReplay",
    "build_composite_target_rehearsal_candidates",
]
