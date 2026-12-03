"""Validate isolated Composite V31/V32 to V33 snapshots with independent evidence."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import DeltaTable
from pandera.errors import SchemaErrors

from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_V33_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
from bioetl.infrastructure.storage.delta import table_ops
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    _reject_links,
)

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_GOLD_SCD = frozenset({"_valid_from", "_valid_to", "_is_current", "_version"})
_SILVER_FIELDS = target_classification_fields_for_version("3.3.0")
_GOLD_FIELDS = COMPOSITE_CLASSIFICATION_V12_FIELDS
_META = ("name", "description", "partition_columns", "created_time", "configuration")
_VERSION = re.compile(r"_delta_log/(\d{20})\.json")
_Row = Mapping[str, object]
_Cohort = Mapping[str, _Row]
_Oracle = Mapping[str, Mapping[str, str | None]]


class CompositeRuntimePolicy(NamedTuple):
    """Trusted post-join runtime bindings, supplied by the composition root."""

    source_hash_field: str
    target_id_columns: tuple[str, ...]
    row_hash: Callable[[Mapping[str, object]], str | None]


def validate_composite_target_candidate(
    paths: Mapping[str, Path],
    *,
    source_profile: str,
    source_profile_sha256: str,
    candidate_profile_sha256: str,
    classification_oracle: Mapping[str, Mapping[str, str | None]],
    source_anchor_oracle: Mapping[str, str],
    runtime_policy: CompositeRuntimePolicy,
) -> dict[str, object]:
    """Validate full cohorts; callers must independently qualify the oracle.

    Gold is not SCD; hold the post-join policy and lock until promotion."""
    if source_profile not in {"V31", "V32"}:
        raise ValueError("Composite source profile must be V31 or V32")
    if not _digest(source_profile_sha256) or not _digest(candidate_profile_sha256):
        raise ValueError("Composite profile pins must be SHA-256 digests")
    _validate_policy(runtime_policy)
    selected = _select_paths(paths)
    trees = {name: _tree_hashes(path) for name, path in selected.items()}
    for name, path in selected.items():
        _check_log_references(path, trees[name])
    tables = {name: DeltaTable(str(path)) for name, path in selected.items()}
    for name, table in tables.items():
        for uri in table.file_uris():
            _check_data_path(selected[name], uri)
    if (
        tables["composite_silver"].metadata().id
        == tables["composite_gold"].metadata().id
    ):
        raise ValueError("Composite Silver and Gold must be distinct Delta tables")
    histories: dict[str, object] = {}
    indexed: dict[str, dict[str, Mapping[str, object]]] = {}
    pin, policy = source_profile_sha256, runtime_policy
    id_columns = policy.target_id_columns
    for layer in ("silver", "gold"):
        name = f"composite_{layer}"
        destination = f"candidate_{name}"
        old, new = tables[name], tables[destination]
        histories[layer] = _validate_history(old, new, trees[name], trees[destination])
        _validate_columns(layer, old, new, source_profile, policy)
        old_rows = _index_rows(table_ops.read_delta_records(old), id_columns)
        new_rows = _index_rows(table_ops.read_delta_records(new), id_columns)
        if old_rows.keys() != new_rows.keys():
            raise ValueError(f"Composite {layer} cohort keys changed")
        _validate_rows(layer, old_rows, new_rows, pin, policy, source_anchor_oracle)
        indexed[name], indexed[destination] = old_rows, new_rows

    _validate_oracle(
        indexed["candidate_composite_silver"],
        indexed["candidate_composite_gold"],
        classification_oracle,
        candidate_profile_sha256,
    )
    for prefix in ("", "candidate_"):
        silver = indexed[f"{prefix}composite_silver"]
        gold = indexed[f"{prefix}composite_gold"]
        _validate_pair(silver, gold, id_columns)
    gold_rows = list(indexed["candidate_composite_gold"].values())
    CompositeTargetGoldSchemaV120.to_schema().validate(
        pd.DataFrame(gold_rows), lazy=True
    )
    if any(_tree_hashes(path) != trees[name] for name, path in selected.items()):
        raise ValueError("Composite Delta files changed during validation")
    return {
        "silver": {"rows": len(indexed["composite_silver"]), "hashes_verified": True},
        "gold": {"rows": len(gold_rows), "hashes_verified": False},
        "history": histories,
        "candidate_profile_sha256": candidate_profile_sha256,
        "oracle": "caller-supplied V33 projection; independence not verified",
    }


def _digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _validate_policy(policy: CompositeRuntimePolicy) -> None:
    fields = (policy.source_hash_field, policy.target_id_columns)
    if not all(fields) or not callable(policy.row_hash):
        raise ValueError("Composite runtime policy is incomplete")


def _select_paths(paths: Mapping[str, Path]) -> dict[str, Path]:
    selected = {
        name: paths[name]
        for layer in ("silver", "gold")
        for name in (f"composite_{layer}", f"candidate_composite_{layer}")
    }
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


def _check_log_references(root: Path, tree: Mapping[str, str]) -> None:
    for version in sorted(_versions(tree)):
        log = root / "_delta_log" / f"{version:020d}.json"
        with log.open(encoding="utf-8") as stream:
            for line in stream:
                _check_action(root, json.loads(line))
    for relative in sorted(tree):
        if not relative.startswith("_delta_log/") or ".checkpoint" not in relative:
            continue
        if not re.fullmatch(
            r"_delta_log/\d{20}\.checkpoint(?:\.\d{10}\.\d{10})?\.parquet",
            relative,
        ):
            raise ValueError("Composite Delta checkpoint format is unsupported")
        with pq.ParquetFile(root / relative) as checkpoint:
            kinds = ("add", "remove", "cdc", "sidecar")
            columns = [name for name in kinds if name in checkpoint.schema_arrow.names]
            if not columns:
                raise ValueError(
                    "Composite Delta checkpoint references are unavailable"
                )
            for batch in checkpoint.iter_batches(columns=columns):
                for action in batch.to_pylist():
                    _check_action(root, action)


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
    for tbl in (old, new):
        for uri in tbl.file_uris():
            data = pq.read_schema(table_ops.resolve_parquet_file_uri(uri))
            fields = dict(zip(data.names, map(data.field, data.names), strict=True))
            for col in delta_schema_to_pyarrow(old.schema()):
                typ = getattr(fields.get(col.name), "type", None)
                if col.name not in tbl.metadata().partition_columns and typ != col.type:
                    raise ValueError("Composite changed original physical column")
    return {
        "table_id": old.metadata().id,
        "source_version": old.version(),
        "candidate_version": new.version(),
        "first_available_version": min(versions),
        "all_available_files_preserved": True,
    }


def _validate_columns(
    layer: str,
    old: DeltaTable,
    new: DeltaTable,
    source: str,
    policy: CompositeRuntimePolicy,
) -> None:
    before = delta_schema_to_pyarrow(old.schema())
    after = delta_schema_to_pyarrow(new.schema())
    if len(before.names) != len(set(before.names)) or len(after.names) != len(
        set(after.names)
    ):
        raise ValueError("Composite Delta schema has duplicate column names")
    if any(
        name not in after.names
        or not before.field(name).equals(after.field(name), check_metadata=True)
        for name in before.names
    ):
        raise ValueError("Composite candidate changed an original physical column")
    old_names, new_names = set(before.names), set(after.names)
    if layer == "silver":
        version = "3.1.0" if source == "V31" else "3.2.0"
        expected_old = set(target_classification_fields_for_version(version))
        if old_names.intersection(_SILVER_FIELDS) != expected_old:
            raise ValueError("Composite Silver source classification profile mismatch")
        expected_new = old_names | set(_SILVER_FIELDS)
    else:
        _validate_gold_source_columns(old_names, policy.source_hash_field)
        expected_new = old_names | set(_GOLD_FIELDS)
    if new_names != expected_new:
        raise ValueError(f"Composite {layer} candidate physical projection mismatch")
    for field in set(_SILVER_FIELDS) if layer == "silver" else set(_GOLD_FIELDS):
        datatype = after.field(field).type
        if not (pa.types.is_string(datatype) or pa.types.is_large_string(datatype)):
            raise ValueError(f"Composite classification field is not text: {field}")


def _validate_gold_source_columns(columns: set[str], source_hash_field: str) -> None:
    if columns.intersection(_GOLD_SCD):
        raise ValueError("Composite Gold SCD envelope is unsupported")
    if columns.intersection({"content_hash", source_hash_field}):
        raise ValueError("Composite Gold hash contract is unverified")
    if columns.intersection(TARGET_CLASSIFICATION_V33_FIELDS):
        raise ValueError("Composite Gold source already has V33 fields")


def _index_rows(
    rows: list[dict[str, object]], target_id_columns: tuple[str, ...]
) -> dict[str, Mapping[str, object]]:
    indexed: dict[str, Mapping[str, object]] = {}
    targets: set[str] = set()
    for row in rows:
        key = row.get("entity_id")
        if (
            not isinstance(key, str)
            or not key.strip()
            or key != key.strip()
            or key in indexed
        ):
            raise ValueError("Composite cohort requires unique nonblank entity_id keys")
        target = _target_id(row, target_id_columns)
        if target in targets:
            raise ValueError("Composite cohort requires unique target IDs")
        indexed[key] = row
        targets.add(target)
    if not indexed:
        raise ValueError("empty Composite cohort cannot replace a canonical table")
    return indexed


def _target_id(row: Mapping[str, object], columns: tuple[str, ...]) -> str:
    values = [row[name] for name in columns if row.get(name) is not None]
    if not values or any(
        not isinstance(value, str) or not value.strip() or value != value.strip()
        for value in values
    ):
        raise ValueError("Composite cohort requires nonblank target IDs")
    if any(value != values[0] for value in values[1:]):
        raise ValueError("Composite target ID aliases disagree")
    return str(values[0])


def _same(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, float) and isinstance(right, float):
        return left == right or (math.isnan(left) and math.isnan(right))
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _same(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _same(left[key], right[key]) for key in left
        )
    return bool(left == right)


def _verify_silver_hash(row: _Row, policy: CompositeRuntimePolicy) -> None:
    if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
        raise ValueError("Composite Silver hash policy/owner is unverified")
    anchor = row.get(policy.source_hash_field)
    if not _digest(anchor) or not _digest(row.get("content_hash")):
        raise ValueError("Composite Silver hash or source-hash anchor is unavailable")
    if row["content_hash"] != policy.row_hash(row):
        raise ValueError("Composite Silver content hash verification failed")


def _validate_rows(
    layer: str,
    old: _Cohort,
    new: _Cohort,
    source_pin: str,
    policy: CompositeRuntimePolicy,
    source_anchors: Mapping[str, str],
) -> None:
    mutable = set(_SILVER_FIELDS if layer == "silver" else _GOLD_FIELDS)
    if layer == "silver":
        if source_anchors.keys() != old.keys():
            raise ValueError("independent source anchors must cover the Silver cohort")
        mutable.add("content_hash")
    for key, before in old.items():
        after = new[key]
        if (
            "target_class_profile_sha256" in before
            and before["target_class_profile_sha256"] != source_pin
        ):
            raise ValueError("Composite source profile binding mismatch")
        for field, value in before.items():
            if field not in mutable and not _same(value, after[field]):
                raise ValueError(f"{layer} changed original field: {key}/{field}")
        if layer == "silver":
            _verify_silver_hash(before, policy)
            _verify_silver_hash(after, policy)
            if before[policy.source_hash_field] != source_anchors[key]:
                raise ValueError("Composite source-hash anchor differs from evidence")


def _validate_pair(silver: _Cohort, gold: _Cohort, columns: tuple[str, ...]) -> None:
    if not gold.keys() <= silver.keys():
        raise ValueError("Composite Gold contains entities absent from Silver")
    for key, row in gold.items():
        if _target_id(silver[key], columns) != _target_id(row, columns):
            raise ValueError("Composite Silver/Gold target identity mismatch")
        for field in _GOLD_FIELDS:
            if (
                field in row
                and field in silver[key]
                and row[field] != silver[key][field]
            ):
                raise ValueError("Composite Silver/Gold classification mismatch")


def _validate_oracle(silver: _Cohort, gold: _Cohort, oracle: _Oracle, pin: str) -> None:
    if oracle.keys() != silver.keys():
        raise ValueError("independent oracle must cover exact Silver cohort")
    for key, row in silver.items():
        _validate_projection(key, row, gold.get(key), oracle[key], pin)
    schema = CompositeTargetGoldSchemaV120.to_schema()
    frame = pd.DataFrame(silver.values()).loc[:, list(_GOLD_FIELDS)]
    try:
        schema.select_columns(list(_GOLD_FIELDS)).validate(frame, lazy=True)
    except SchemaErrors as exc:
        raise ValueError("Composite reference pair or status invalid") from exc


def _validate_projection(
    key: str,
    row: _Row,
    gold: _Row | None,
    expected: Mapping[str, str | None],
    pin: str,
) -> None:
    if set(expected) != set(_SILVER_FIELDS):
        raise ValueError("independent Composite oracle requires all V33 fields")
    if expected["target_class_profile_sha256"] != pin:
        raise ValueError("independent Composite oracle profile binding mismatch")
    if expected["iuphar_match_status"] != "matched" and any(
        expected[field] is not None for field in TARGET_CLASSIFICATION_V33_FIELDS
    ):
        raise ValueError("Composite unmatched classification has reference annotations")
    for field, value in expected.items():
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"invalid independent Composite classification: {field}")
        if row[field] != value:
            raise ValueError(f"Silver differs from oracle: {key}/{field}")
    if gold is not None:
        for field in _GOLD_FIELDS:
            if gold[field] != expected[field]:
                raise ValueError(f"Gold differs from oracle: {key}/{field}")


__all__ = ["CompositeRuntimePolicy", "validate_composite_target_candidate"]
