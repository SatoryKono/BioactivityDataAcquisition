"""Fence candidate destinations and validate frozen Composite source cohorts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from deltalake import DeltaTable

from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _reject_environment,
    _reject_links,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    _index_rows,
    _validate_gold_source_columns,
    _validate_pair,
    _validate_rows,
)
from bioetl.infrastructure.storage.target_migration_composite_checks import (
    _check_data_path,
    _check_log_references,
    _versions,
)


@dataclass(frozen=True, slots=True)
class _SourceCohorts:
    tables: dict[str, DeltaTable]
    silver_rows: list[dict[str, object]]
    gold_rows: list[dict[str, object]]
    silver_index: dict[str, Mapping[str, object]]
    gold_index: dict[str, Mapping[str, object]]


def _freeze_composite_inputs(paths: Mapping[str, Path]) -> dict[str, object]:
    facts: dict[str, object] = {}
    for name in ("composite_silver", "composite_gold"):
        path = paths[name]
        _reject_links(path)
        tree = _tree_hashes(path)
        _check_log_references(path, tree)
        table = DeltaTable(str(path))
        if _versions(tree) != set(range(table.version() + 1)):
            raise ValueError("Composite source Delta history is incomplete")
        for uri in table.file_uris():
            _check_data_path(path, uri)
        facts[name] = {
            "path": str(path.resolve()),
            "table_id": table.metadata().id,
            "version": table.version(),
            "files": tree,
        }
    return facts


def _assert_workspace_paths(
    paths: Mapping[str, Path], workspace: Path, evidence_dir: Path
) -> None:
    for path in (*paths.values(), evidence_dir):
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Composite paths must be explicit absolute paths")
        _reject_environment(path)
        if path.resolve() == workspace or not path.resolve().is_relative_to(workspace):
            raise ValueError("Composite path escapes the approved workspace")


def _assert_disjoint_outputs(
    output: Mapping[str, Path],
    all_paths: Mapping[str, Path],
    selected: Mapping[str, Path],
) -> None:
    for name, path in output.items():
        _reject_links(path)
        if path.exists():
            raise ValueError(f"Composite {name} destination already exists")
        resolved = path.resolve()
        for other_name, other in all_paths.items():
            if name == other_name and name in selected:
                continue
            peer = other.resolve()
            if (
                resolved == peer
                or resolved.is_relative_to(peer)
                or peer.is_relative_to(resolved)
            ):
                raise ValueError("Composite output paths must be disjoint")


def _assert_candidate_locks(
    output: Mapping[str, Path], all_paths: Mapping[str, Path], evidence_dir: Path
) -> None:
    for name in ("candidate_composite_silver", "candidate_composite_gold"):
        candidate = output[name]
        lock = candidate.with_name(candidate.name + ".write.lock")
        _reject_links(lock)
        if lock.exists() and not lock.is_file():
            raise ValueError("Composite candidate lock path is not a file")
        for other in (*all_paths.values(), evidence_dir):
            peer = other.resolve()
            if (
                lock.resolve() == peer
                or lock.resolve().is_relative_to(peer)
                or peer.is_relative_to(lock.resolve())
            ):
                raise ValueError("Composite candidate lock overlaps another resource")


def _check_locations(
    paths: Mapping[str, Path],
    *,
    workspace: Path,
    evidence_dir: Path,
    rehearsal_root: Path,
) -> dict[str, Path]:
    from bioetl.infrastructure.storage.target_migration_composite_checks import (
        _select_paths,
    )

    selected = _select_paths(paths)
    output = {
        name: selected[name]
        for name in ("candidate_composite_silver", "candidate_composite_gold")
    }
    output["evidence"] = evidence_dir
    workspace = workspace.resolve(strict=True)
    _assert_workspace_paths(selected, workspace, evidence_dir)
    validate_rehearsal_paths(output, workspace=workspace, rehearsal_root=rehearsal_root)
    _assert_disjoint_outputs(output, paths, selected)
    _assert_candidate_locks(output, paths, evidence_dir)
    return selected


def _load_sources(
    paths: Mapping[str, Path],
    *,
    source_profile: str,
    source_profile_sha256: str,
    source_anchor_oracle: Mapping[str, str],
    policy: CompositeRuntimePolicy,
) -> _SourceCohorts:
    tables = {
        layer: DeltaTable(str(paths[f"composite_{layer}"]))
        for layer in ("silver", "gold")
    }
    if tables["silver"].metadata().id == tables["gold"].metadata().id:
        raise ValueError("Composite Silver and Gold must be distinct Delta tables")
    _validate_gold_source_columns(
        set(delta_schema_to_pyarrow(tables["gold"].schema()).names), policy
    )
    silver_rows = read_delta_records(tables["silver"])
    gold_rows = read_delta_records(tables["gold"])
    silver_index = _index_rows(silver_rows, policy.target_id_columns)
    gold_index = _index_rows(gold_rows, policy.target_id_columns)
    _validate_pair(silver_index, gold_index, policy)
    _validate_rows(
        "silver",
        silver_index,
        silver_index,
        source_profile_sha256,
        policy,
        source_anchor_oracle,
    )
    _validate_rows(
        "gold",
        gold_index,
        gold_index,
        source_profile_sha256,
        policy,
        source_anchor_oracle,
    )
    expected = set(policy.source_fields_for_profile(source_profile))
    if (
        set(delta_schema_to_pyarrow(tables["silver"].schema()).names).intersection(
            policy.silver_fields
        )
        != expected
    ):
        raise ValueError("Composite Silver source classification profile mismatch")
    return _SourceCohorts(tables, silver_rows, gold_rows, silver_index, gold_index)
