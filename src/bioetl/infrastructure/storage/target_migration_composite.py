"""Validate isolated Composite V31/V32 to V33 snapshots with independent evidence."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

import pandas as pd
from deltalake import DeltaTable
from pandera.errors import SchemaErrors

from bioetl.infrastructure.storage.delta import table_ops
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_migration_composite_checks import (
    _assert_string_fields,
    _check_data_path,
    _digest,
    _freeze_trees,
    _select_paths,
    _validate_history,
)
from bioetl.infrastructure.storage.target_migration_composite_checks import (
    _check_log_references as _check_log_references,
)
from bioetl.infrastructure.storage.target_migration_composite_checks import (
    _versions as _versions,
)

_GOLD_SCD = frozenset({"_valid_from", "_valid_to", "_is_current", "_version"})
_Row = Mapping[str, object]
_Cohort = Mapping[str, _Row]
_Oracle = Mapping[str, Mapping[str, str | None]]
_GoldValidator = Callable[[pd.DataFrame], object]
_SourceFields = Callable[[str], frozenset[str]]


class CompositeRuntimePolicy(NamedTuple):
    """Trusted post-join runtime bindings, supplied by the composition root."""

    source_hash_field: str
    target_id_columns: tuple[str, ...]
    row_hash: Callable[[Mapping[str, object]], str | None]
    classification_owner: str
    silver_fields: tuple[str, ...]
    gold_fields: tuple[str, ...]
    v33_fields: tuple[str, ...]
    source_fields_for_profile: _SourceFields
    validate_gold_rows: _GoldValidator
    validate_gold_projection: _GoldValidator
    classification_row_id: Callable[[str], str]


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
    selected, tables, trees, policy = _prepare_candidate_inputs(
        paths,
        source_profile=source_profile,
        source_profile_sha256=source_profile_sha256,
        candidate_profile_sha256=candidate_profile_sha256,
        runtime_policy=runtime_policy,
    )
    histories, indexed = _validate_candidate_layers(
        tables,
        trees,
        source_profile=source_profile,
        source_profile_sha256=source_profile_sha256,
        source_anchor_oracle=source_anchor_oracle,
        policy=policy,
    )
    _validate_oracle(
        indexed["candidate_composite_silver"],
        indexed["candidate_composite_gold"],
        classification_oracle,
        candidate_profile_sha256,
        policy,
    )
    for prefix in ("", "candidate_"):
        _validate_pair(
            indexed[f"{prefix}composite_silver"],
            indexed[f"{prefix}composite_gold"],
            policy,
        )
    gold_rows = list(indexed["candidate_composite_gold"].values())
    policy.validate_gold_rows(pd.DataFrame(gold_rows))
    if any(_tree_hashes(path) != trees[name] for name, path in selected.items()):
        raise ValueError("Composite Delta files changed during validation")
    return {
        "silver": {"rows": len(indexed["composite_silver"]), "hashes_verified": True},
        "gold": {"rows": len(gold_rows), "hashes_verified": False},
        "history": histories,
        "candidate_profile_sha256": candidate_profile_sha256,
        "oracle": "caller-supplied V33 projection; independence not verified",
    }


def _prepare_candidate_inputs(
    paths: Mapping[str, Path],
    *,
    source_profile: str,
    source_profile_sha256: str,
    candidate_profile_sha256: str,
    runtime_policy: CompositeRuntimePolicy,
) -> tuple[
    dict[str, Path],
    dict[str, DeltaTable],
    dict[str, dict[str, str]],
    CompositeRuntimePolicy,
]:
    if source_profile not in {"V31", "V32"}:
        raise ValueError("Composite source profile must be V31 or V32")
    if not _digest(source_profile_sha256) or not _digest(candidate_profile_sha256):
        raise ValueError("Composite profile pins must be SHA-256 digests")
    _validate_policy(runtime_policy)
    selected = _select_paths(paths)
    trees = _freeze_trees(selected)
    tables = {name: DeltaTable(str(path)) for name, path in selected.items()}
    for name, table in tables.items():
        for uri in table.file_uris():
            _check_data_path(selected[name], uri)
    if (
        tables["composite_silver"].metadata().id
        == tables["composite_gold"].metadata().id
    ):
        raise ValueError("Composite Silver and Gold must be distinct Delta tables")
    return selected, tables, trees, runtime_policy


def _validate_candidate_layers(
    tables: Mapping[str, DeltaTable],
    trees: Mapping[str, Mapping[str, str]],
    *,
    source_profile: str,
    source_profile_sha256: str,
    source_anchor_oracle: Mapping[str, str],
    policy: CompositeRuntimePolicy,
) -> tuple[dict[str, object], dict[str, dict[str, Mapping[str, object]]]]:
    histories: dict[str, object] = {}
    indexed: dict[str, dict[str, Mapping[str, object]]] = {}
    for layer in ("silver", "gold"):
        name = f"composite_{layer}"
        destination = f"candidate_{name}"
        old, new = tables[name], tables[destination]
        histories[layer] = _validate_history(old, new, trees[name], trees[destination])
        _validate_columns(layer, old, new, source_profile, policy)
        old_rows = _index_rows(
            table_ops.read_delta_records(old), policy.target_id_columns
        )
        new_rows = _index_rows(
            table_ops.read_delta_records(new), policy.target_id_columns
        )
        if old_rows.keys() != new_rows.keys():
            raise ValueError(f"Composite {layer} cohort keys changed")
        _validate_rows(
            layer,
            old_rows,
            new_rows,
            source_profile_sha256,
            policy,
            source_anchor_oracle,
        )
        indexed[name], indexed[destination] = old_rows, new_rows
    return histories, indexed


def _validate_policy(policy: CompositeRuntimePolicy) -> None:
    fields = (
        policy.source_hash_field,
        policy.target_id_columns,
        policy.classification_owner,
        policy.silver_fields,
        policy.gold_fields,
        policy.v33_fields,
    )
    callables = (
        policy.row_hash,
        policy.source_fields_for_profile,
        policy.validate_gold_rows,
        policy.validate_gold_projection,
        policy.classification_row_id,
    )
    if not all(fields) or not all(callable(item) for item in callables):
        raise ValueError("Composite runtime policy is incomplete")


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
        expected_old = set(policy.source_fields_for_profile(source))
        if old_names.intersection(policy.silver_fields) != expected_old:
            raise ValueError("Composite Silver source classification profile mismatch")
        expected_new = old_names | set(policy.silver_fields)
        added = set(policy.silver_fields)
    else:
        _validate_gold_source_columns(old_names, policy)
        expected_new = old_names | set(policy.gold_fields)
        added = set(policy.gold_fields)
    if new_names != expected_new:
        raise ValueError(f"Composite {layer} candidate physical projection mismatch")
    _assert_string_fields(after, added)


def _validate_gold_source_columns(
    columns: set[str], policy: CompositeRuntimePolicy
) -> None:
    if columns.intersection(_GOLD_SCD):
        raise ValueError("Composite Gold SCD envelope is unsupported")
    if columns.intersection({"content_hash", policy.source_hash_field}):
        raise ValueError("Composite Gold hash contract is unverified")
    if columns.intersection(policy.v33_fields):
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
    if row.get("target_classification_owner") != policy.classification_owner:
        raise ValueError("Composite Silver hash policy/owner is unverified")
    anchor = row.get(policy.source_hash_field)
    if not _digest(anchor) or not _digest(row.get("content_hash")):
        raise ValueError("Composite Silver hash or source-hash anchor is unavailable")
    if row["content_hash"] != policy.row_hash(row):
        raise ValueError("Composite Silver content hash verification failed")


def _validate_row_pair(
    layer: str,
    key: str,
    before: _Row,
    after: _Row,
    source_pin: str,
    mutable: set[str],
    policy: CompositeRuntimePolicy,
    source_anchors: Mapping[str, str],
) -> None:
    if (
        "target_class_profile_sha256" in before
        and before["target_class_profile_sha256"] != source_pin
    ):
        raise ValueError("Composite source profile binding mismatch")
    for field, value in before.items():
        if field not in mutable and not _same(value, after[field]):
            raise ValueError(f"{layer} changed original field: {key}/{field}")
    if layer != "silver":
        return
    _verify_silver_hash(before, policy)
    _verify_silver_hash(after, policy)
    if before[policy.source_hash_field] != source_anchors[key]:
        raise ValueError("Composite source-hash anchor differs from evidence")


def _validate_rows(
    layer: str,
    old: _Cohort,
    new: _Cohort,
    source_pin: str,
    policy: CompositeRuntimePolicy,
    source_anchors: Mapping[str, str],
) -> None:
    mutable = set(policy.silver_fields if layer == "silver" else policy.gold_fields)
    if layer == "silver":
        if source_anchors.keys() != old.keys():
            raise ValueError("independent source anchors must cover the Silver cohort")
        mutable.add("content_hash")
    for key, before in old.items():
        _validate_row_pair(
            layer,
            key,
            before,
            new[key],
            source_pin,
            mutable,
            policy,
            source_anchors,
        )


def _validate_pair(
    silver: _Cohort, gold: _Cohort, policy: CompositeRuntimePolicy
) -> None:
    columns = policy.target_id_columns
    if not gold.keys() <= silver.keys():
        raise ValueError("Composite Gold contains entities absent from Silver")
    for key, row in gold.items():
        if _target_id(silver[key], columns) != _target_id(row, columns):
            raise ValueError("Composite Silver/Gold target identity mismatch")
        for field in policy.gold_fields:
            if (
                field in row
                and field in silver[key]
                and row[field] != silver[key][field]
            ):
                raise ValueError("Composite Silver/Gold classification mismatch")


def _validate_oracle(
    silver: _Cohort,
    gold: _Cohort,
    oracle: _Oracle,
    pin: str,
    policy: CompositeRuntimePolicy,
) -> None:
    if oracle.keys() != silver.keys():
        raise ValueError("independent oracle must cover exact Silver cohort")
    for key, row in silver.items():
        _validate_projection(key, row, gold.get(key), oracle[key], pin, policy)
    frame = pd.DataFrame(silver.values()).loc[:, list(policy.gold_fields)]
    try:
        policy.validate_gold_projection(frame)
    except SchemaErrors as exc:
        raise ValueError("Composite reference pair or status invalid") from exc


def _assert_oracle_values(
    key: str,
    row: _Row,
    expected: Mapping[str, str | None],
) -> None:
    for field, value in expected.items():
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"invalid independent Composite classification: {field}")
        if row[field] != value:
            raise ValueError(f"Silver differs from oracle: {key}/{field}")


def _assert_gold_matches_oracle(
    key: str,
    gold: _Row,
    expected: Mapping[str, str | None],
    fields: tuple[str, ...],
) -> None:
    for field in fields:
        if gold[field] != expected[field]:
            raise ValueError(f"Gold differs from oracle: {key}/{field}")


def _validate_projection(
    key: str,
    row: _Row,
    gold: _Row | None,
    expected: Mapping[str, str | None],
    pin: str,
    policy: CompositeRuntimePolicy,
) -> None:
    if set(expected) != set(policy.silver_fields):
        raise ValueError("independent Composite oracle requires all V33 fields")
    if expected["target_class_profile_sha256"] != pin:
        raise ValueError("independent Composite oracle profile binding mismatch")
    if expected["iuphar_match_status"] != "matched" and any(
        expected[field] is not None for field in policy.v33_fields
    ):
        raise ValueError("Composite unmatched classification has reference annotations")
    _assert_oracle_values(key, row, expected)
    if gold is not None:
        _assert_gold_matches_oracle(key, gold, expected, policy.gold_fields)


__all__ = ["CompositeRuntimePolicy", "validate_composite_target_candidate"]
