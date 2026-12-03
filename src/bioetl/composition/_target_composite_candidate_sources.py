"""Fence candidate destinations and validate frozen Composite source cohorts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_features import (
    TARGET_ID_COLUMNS,
)
from bioetl.domain.composite.target_classification_hash import SOURCE_HASH_FIELD
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    _check_data_path,
    _check_log_references,
    _index_rows,
    _select_paths,
    _validate_gold_source_columns,
    _validate_pair,
    _validate_rows,
    _versions,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _reject_environment,
    _reject_links,
)

if TYPE_CHECKING:
    from bioetl.composition.target_composite_candidates import CompositeCandidateRequest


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


def _check_locations(request: CompositeCandidateRequest) -> dict[str, Path]:
    paths = _select_paths(request.paths)
    output = {
        name: paths[name]
        for name in ("candidate_composite_silver", "candidate_composite_gold")
    }
    output["evidence"] = request.evidence_dir
    workspace = request.workspace.resolve(strict=True)
    for path in (*paths.values(), request.evidence_dir):
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Composite paths must be explicit absolute paths")
        _reject_environment(path)
        if path.resolve() == workspace or not path.resolve().is_relative_to(workspace):
            raise ValueError("Composite path escapes the approved workspace")
    validate_rehearsal_paths(
        output, workspace=request.workspace, rehearsal_root=request.rehearsal_root
    )
    for name, path in output.items():
        _reject_links(path)
        if path.exists():
            raise ValueError(f"Composite {name} destination already exists")
        resolved = path.resolve()
        for other_name, other in request.paths.items():
            if name == other_name and name in paths:
                continue
            peer = other.resolve()
            if (
                resolved == peer
                or resolved.is_relative_to(peer)
                or peer.is_relative_to(resolved)
            ):
                raise ValueError("Composite output paths must be disjoint")
    for name in ("candidate_composite_silver", "candidate_composite_gold"):
        candidate = output[name]
        lock = candidate.with_name(candidate.name + ".write.lock")
        _reject_links(lock)
        if lock.exists() and not lock.is_file():
            raise ValueError("Composite candidate lock path is not a file")
        for other in (*request.paths.values(), request.evidence_dir):
            peer = other.resolve()
            if (
                lock.resolve() == peer
                or lock.resolve().is_relative_to(peer)
                or peer.is_relative_to(lock.resolve())
            ):
                raise ValueError("Composite candidate lock overlaps another resource")
    return paths


def _load_sources(
    request: CompositeCandidateRequest,
    paths: Mapping[str, Path],
    policy: CompositeRuntimePolicy,
    silver_fields: tuple[str, ...],
) -> _SourceCohorts:
    tables = {
        layer: DeltaTable(str(paths[f"composite_{layer}"]))
        for layer in ("silver", "gold")
    }
    if tables["silver"].metadata().id == tables["gold"].metadata().id:
        raise ValueError("Composite Silver and Gold must be distinct Delta tables")
    _validate_gold_source_columns(
        set(delta_schema_to_pyarrow(tables["gold"].schema()).names), SOURCE_HASH_FIELD
    )
    silver_rows = read_delta_records(tables["silver"])
    gold_rows = read_delta_records(tables["gold"])
    silver_index = _index_rows(silver_rows, TARGET_ID_COLUMNS)
    gold_index = _index_rows(gold_rows, TARGET_ID_COLUMNS)
    _validate_pair(silver_index, gold_index, TARGET_ID_COLUMNS)
    _validate_rows(
        "silver",
        silver_index,
        silver_index,
        request.source_profile_sha256,
        policy,
        request.source_anchor_oracle,
    )
    _validate_rows(
        "gold",
        gold_index,
        gold_index,
        request.source_profile_sha256,
        policy,
        request.source_anchor_oracle,
    )
    version = "3.1.0" if request.source_profile == "V31" else "3.2.0"
    if set(delta_schema_to_pyarrow(tables["silver"].schema()).names).intersection(
        silver_fields
    ) != set(target_classification_fields_for_version(version)):
        raise ValueError("Composite Silver source classification profile mismatch")
    return _SourceCohorts(tables, silver_rows, gold_rows, silver_index, gold_index)
