"""Path, history, and Delta-log checks for Composite target candidates."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote

import meteorjson as orjson
import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import DeltaTable

from bioetl.infrastructure.storage.delta import table_ops
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    _reject_links,
)

_META = ("name", "description", "partition_columns", "created_time", "configuration")
_VERSION = re.compile(r"_delta_log/(\d{20})\.json")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _select_paths(paths: Mapping[str, Path]) -> dict[str, Path]:
    names = (
        "composite_silver",
        "candidate_composite_silver",
        "composite_gold",
        "candidate_composite_gold",
    )
    if any(name not in paths for name in names):
        raise ValueError("validation requires all four composite paths")
    selected = {name: paths[name] for name in names}
    resolved = {name: path.resolve() for name, path in selected.items()}
    if any(
        path == other or path.is_relative_to(other)
        for name, path in resolved.items()
        for other_name, other in resolved.items()
        if name != other_name
    ):
        raise ValueError("Composite Delta paths must be disjoint")
    for path in selected.values():
        _reject_links(path)
    return selected


def _versions(tree: Mapping[str, str]) -> set[int]:
    return {int(match[1]) for path in tree if (match := _VERSION.fullmatch(path))}


def _check_data_path(root: Path, reference: str) -> None:
    if not isinstance(reference, str) or not reference:
        raise ValueError("Composite Delta data-file reference is invalid")
    value = reference if reference.startswith("file:") else unquote(reference)
    try:
        path = _local_path(root.resolve(), value, base=root.resolve())
    except ValueError as exc:
        raise ValueError("Delta data-file reference is external or linked") from exc
    if not path.is_file():
        raise ValueError("Delta historical data-file reference is missing")


def _check_action(root: Path, action: Mapping[str, object]) -> None:
    if action.get("sidecar") is not None:
        raise ValueError("Composite Delta sidecar checkpoints are unsupported")
    for kind in ("add", "remove", "cdc"):
        entry = action.get(kind)
        if entry is None:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ValueError("Composite Delta data-file reference is invalid")
        if entry.get("deletionVector") is not None:
            raise ValueError("Composite Delta deletion vectors are unsupported")
        _check_data_path(root, entry["path"])


def _check_checkpoint_references(root: Path, relative: str) -> None:
    if not re.fullmatch(
        r"_delta_log/\d{20}\.checkpoint(?:\.\d{10}\.\d{10})?\.parquet",
        relative,
    ):
        raise ValueError("Composite Delta checkpoint format is unsupported")
    with pq.ParquetFile(root / relative) as checkpoint:
        kinds = ("add", "remove", "cdc", "sidecar")
        columns = [name for name in kinds if name in checkpoint.schema_arrow.names]
        if not columns:
            raise ValueError("Composite Delta checkpoint references are unavailable")
        for batch in checkpoint.iter_batches(columns=columns):
            for action in batch.to_pylist():
                _check_action(root, action)


def _check_log_references(root: Path, tree: Mapping[str, str]) -> None:
    for version in sorted(_versions(tree)):
        log = root / "_delta_log" / f"{version:020d}.json"
        with log.open("rb") as stream:
            for line in stream:
                _check_action(root, orjson.loads(line))
    for relative in sorted(tree):
        if not relative.startswith("_delta_log/") or ".checkpoint" not in relative:
            continue
        _check_checkpoint_references(root, relative)


def _assert_physical_columns(old: DeltaTable, new: DeltaTable) -> None:
    expected = delta_schema_to_pyarrow(old.schema())
    for tbl in (old, new):
        partitions = tbl.metadata().partition_columns
        for uri in tbl.file_uris():
            data = pq.read_schema(table_ops.resolve_parquet_file_uri(uri))
            fields = dict(zip(data.names, map(data.field, data.names), strict=True))
            for col in expected:
                typ = getattr(fields.get(col.name), "type", None)
                if col.name not in partitions and typ != col.type:
                    raise ValueError("Composite changed original physical column")


def _validate_history(
    old: DeltaTable,
    new: DeltaTable,
    old_tree: Mapping[str, str],
    new_tree: Mapping[str, str],
) -> dict[str, object]:
    if old.metadata().id != new.metadata().id or new.version() != old.version() + 1:
        raise ValueError("Composite requires same Delta table and one appended version")
    if old.protocol() != new.protocol() or any(
        getattr(old.metadata(), field) != getattr(new.metadata(), field)
        for field in _META
    ):
        raise ValueError("Composite Delta table metadata or protocol changed")
    if any(new_tree.get(path) != digest for path, digest in old_tree.items()):
        raise ValueError("Composite migration changed an original Delta file")
    versions = _versions(old_tree)
    if versions != set(range(old.version() + 1)):
        raise ValueError("Composite source Delta history is incomplete")
    if _versions(new_tree) != versions | {old.version() + 1}:
        raise ValueError("Composite candidate Delta version sequence changed")
    _assert_physical_columns(old, new)
    return {
        "table_id": old.metadata().id,
        "source_version": old.version(),
        "candidate_version": new.version(),
        "first_available_version": min(versions),
        "all_available_files_preserved": True,
    }


def _assert_string_fields(schema: pa.Schema, fields: set[str]) -> None:
    for field in fields:
        datatype = schema.field(field).type
        if not (pa.types.is_string(datatype) or pa.types.is_large_string(datatype)):
            raise ValueError(f"Composite classification field is not text: {field}")


def _freeze_trees(selected: Mapping[str, Path]) -> dict[str, dict[str, str]]:
    trees = {name: _tree_hashes(path) for name, path in selected.items()}
    for name, path in selected.items():
        _check_log_references(path, trees[name])
    return trees
