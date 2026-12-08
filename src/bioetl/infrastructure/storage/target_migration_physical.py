"""Physical schema checks for a frozen target candidate cohort."""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

import pandas as pd
import pyarrow as pa
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake
from pandera.pandas import DataFrameModel, DataFrameSchema

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_FIELDS
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_candidate_schema import (
    _migrated_candidate_schema,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    GOLD_SCD_COLUMNS as _GOLD_SCD_COLUMNS,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    validate_scd_types as _validate_scd_types,
)

_LEGACY_PHYSICAL_POLICY = "legacy_physical_target_v30_to_v31_v1"
V31_REFRESH_PHYSICAL_POLICY = "existing_physical_target_v31_to_v31_v1"
_OMITTABLE_RUNTIME_COLUMNS = {
    "silver": frozenset({"_run_id", "_run_type", "_ingestion_ts"}),
    "gold": frozenset({"_index", "_dq_error", "_dq_warn"}),
}


def _physical_columns(rows: Sequence[Mapping[str, object]]) -> set[str]:
    if not rows:
        raise ValueError("empty physical target cohort")
    columns = set(rows[0])
    if any(set(row) != columns for row in rows):
        raise ValueError("target physical cohort has inconsistent columns")
    return columns


def _physical_policy_id(contract: str, *, legacy: bool) -> str:
    """Name the physical shape without nesting the contract choice."""
    if legacy:
        return _LEGACY_PHYSICAL_POLICY
    if contract == "3.3.0":
        return "target_v33_runtime_shape"
    if contract == "3.2.0":
        return "target_v32_runtime_shape"
    return "target_v31_runtime_shape"


def _validate_additive_shape(
    previous: set[str], current: set[str], source_contract: str, added: set[str]
) -> None:
    source_fields = set(classification_fields(source_contract))
    if previous.intersection(added) != source_fields:
        raise ValueError("source physical columns do not match source contract")
    if current != previous.union(added - source_fields):
        raise ValueError("candidate physical columns do not match destination contract")


def _validate_v33_projection(
    previous: set[str], current: set[str], added: set[str], *, refresh_v31: bool
) -> None:
    if refresh_v31:
        raise ValueError("V31 refresh cannot use the V33 physical contract")
    v31 = set(classification_fields("3.1.0"))
    v32 = set(classification_fields("3.2.0"))
    present = previous.intersection(added)
    if present and (not v31.issubset(previous) or previous.intersection(added - v32)):
        raise ValueError("V33 migration requires a complete V31 or V32 cohort")
    detail = previous.intersection(v32 - v31)
    if detail and detail != v32 - v31:
        raise ValueError("V33 migration requires a complete V31 or V32 cohort")
    if current != previous.union(added):
        raise ValueError(
            "candidate physical columns must equal source columns plus the V33 delta"
        )


def _validate_projection_columns(
    previous: set[str],
    current: set[str],
    contract: str,
    source_contract: str | None,
    *,
    refresh_v31: bool,
) -> None:
    added = set(classification_fields(contract))
    if source_contract is not None:
        if refresh_v31 or (source_contract, contract) not in {
            ("3.1.0", "3.3.0"),
            ("3.2.0", "3.3.0"),
            ("3.1.0", "3.4.0"),
        }:
            raise ValueError("unsupported explicit physical transition")
        _validate_additive_shape(previous, current, source_contract, added)
    elif contract == "3.4.0":
        raise ValueError("V34 migration requires an explicit V31 source")
    elif contract == "3.3.0":
        _validate_v33_projection(previous, current, added, refresh_v31=refresh_v31)
    elif refresh_v31:
        if not added.issubset(previous) or current != previous:
            raise ValueError("V31 refresh must preserve the complete physical schema")
    elif previous.intersection(added):
        raise ValueError("physical target migration requires a legacy V30 cohort")
    elif current != previous.union(added):
        message = (
            "candidate physical columns must equal old columns plus the 3.2.0 classification fields"
            if contract == "3.2.0"
            else "candidate physical columns must equal old columns plus nine classification fields"
        )
        raise ValueError(message)


def _coerce_nullable_taxonomy(
    frame: pd.DataFrame,
    new: Sequence[Mapping[str, object]],
    current: set[str],
    layer: str,
) -> None:
    if layer != "silver" or "taxonomy_id" not in current:
        return
    # Arrow's nullable int64 becomes float/object in a pandas frame built
    # from Python records. Preserve the model's nullable integer dtype
    # without coercing strings, booleans, or non-integral values.
    taxa = [row["taxonomy_id"] for row in new]
    if any(value is None for value in taxa) and all(
        value is None or type(value) is int for value in taxa
    ):
        frame["taxonomy_id"] = pd.array(taxa, dtype="Int64")


def _resolve_projection_policy(
    contract: str,
    *,
    refresh_v31: bool,
    source_contract: str | None,
    legacy: bool,
) -> str:
    if source_contract is not None:
        return f"target_v3{source_contract[2]}_to_v3{contract[2]}_physical_v1"
    if refresh_v31:
        return V31_REFRESH_PHYSICAL_POLICY
    return _physical_policy_id(contract, legacy=legacy)


def validate_physical_projection(
    layer: str,
    model: type[DataFrameModel],
    old: Sequence[Mapping[str, object]],
    new: Sequence[Mapping[str, object]],
    contract: str = "3.1.0",
    *,
    refresh_v31: bool = False,
    source_contract: str | None = None,
) -> dict[str, object]:
    """Validate a frozen physical projection without changing runtime schemas.

    Only declared historical technical omissions are permitted. Gold's absent
    nullable description is represented as unknown in the validation view,
    never materialized into the preserved rows or used as invented provenance.
    """
    previous, current = _physical_columns(old), _physical_columns(new)
    _validate_projection_columns(
        previous, current, contract, source_contract, refresh_v31=refresh_v31
    )
    schema = model.to_schema()
    omissions = sorted(
        _OMITTABLE_RUNTIME_COLUMNS[layer].intersection(schema.columns) - previous
    )
    if omissions:
        schema = schema.remove_columns(omissions)
    frame = pd.DataFrame(new)
    _coerce_nullable_taxonomy(frame, new, current, layer)
    storage = _validate_storage_envelope(layer, previous, old)
    if storage:
        _validate_storage_envelope(layer, current, new)
        frame = frame.drop(columns=storage)
    nullable_absences = _logical_nullable_absences(layer, previous, schema, frame)
    schema.validate(frame, lazy=True)
    policy_id = _resolve_projection_policy(
        contract,
        refresh_v31=refresh_v31,
        source_contract=source_contract,
        legacy=any((omissions, storage, nullable_absences)),
    )
    return {
        "policy_id": policy_id,
        "omitted_runtime_columns": omissions,
        "logical_nullable_absences": nullable_absences,
        "storage_envelope_columns": storage,
        "physical_columns_preserved": True,
    }


def _logical_nullable_absences(
    layer: str, previous: set[str], schema: DataFrameSchema, frame: pd.DataFrame
) -> list[str]:
    if layer != "gold" or "description" in previous:
        return []
    if not schema.columns["description"].nullable:
        raise ValueError("Gold description is no longer a nullable logical field")
    frame["description"] = None
    return ["description"]


def _validate_storage_envelope(
    layer: str, columns: set[str], rows: Sequence[Mapping[str, object]]
) -> list[str]:
    storage = columns.intersection(_GOLD_SCD_COLUMNS)
    if not storage:
        return []
    if layer != "gold" or storage != _GOLD_SCD_COLUMNS:
        raise ValueError("unsupported or incomplete target storage envelope")
    for row in rows:
        _validate_scd_types(row)
    return sorted(storage)


def _check_candidate_destinations(checked: dict[str, Path]) -> None:
    """Require fresh candidate table destinations before creating evidence."""
    for name in ("candidate_silver", "candidate_gold"):
        if checked[name].exists() and any(checked[name].iterdir()):
            raise ValueError("target candidate destination is not empty")


def _write_layer(
    destination: Path,
    original: Path,
    rows: list[dict[str, object]],
    columns: tuple[str, ...] = TARGET_CLASSIFICATION_FIELDS,
    *,
    refresh_v31: bool = False,
    source_profile: str = "V30",
    widen_gold_taxonomy: bool = False,
) -> None:
    """Write additive classification fields while retaining the original Delta schema."""
    table = DeltaTable(str(original))
    old_schema = delta_schema_to_pyarrow(table.schema())
    migrate_v33 = source_profile in {"V31", "V32"} and not refresh_v31
    preserve_history = refresh_v31 or migrate_v33
    schema = _candidate_layer_schema(
        old_schema, destination, original, columns, refresh_v31, source_profile
    )
    output = pa.Table.from_pylist(rows, schema=schema)
    schema_mode: Literal["merge", "overwrite"] | None = "merge" if migrate_v33 else None
    if widen_gold_taxonomy:
        index = schema.get_field_index("taxonomy_id")
        field = schema.field("taxonomy_id")
        if field.type == pa.int64():
            from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
                _cast_gold_float_column,
            )

            output = output.set_column(
                index,
                field.with_type(pa.float64()),
                _cast_gold_float_column(output.column(index), pa.float64()),
            )
            schema_mode = "overwrite"
        elif field.type != pa.float64():
            raise ValueError("V34 Gold requires integer or double source taxonomy_id")
    write_deltalake(
        str(destination),
        output,
        mode="overwrite" if preserve_history else "error",
        schema_mode=schema_mode,
        partition_by=table.metadata().partition_columns or None,
        post_commithook_properties=(
            PostCommitHookProperties(
                create_checkpoint=False, cleanup_expired_logs=False
            )
            if preserve_history
            else None
        ),
    )


def _build_candidate_schema(
    old_schema: pa.Schema,
    columns: tuple[str, ...],
    *,
    migrate_v33: bool,
    refresh_v31: bool,
    source_profile: str,
) -> pa.Schema:
    """Choose the candidate Arrow schema for a V30/V31/V33 source profile."""
    names = set(old_schema.names)
    if migrate_v33:
        return _migrated_candidate_schema(old_schema, names, columns, source_profile)
    if refresh_v31:
        if not set(columns).issubset(names):
            raise ValueError("V31 refresh requires all existing classification columns")
        return old_schema
    if names.intersection(columns):
        raise ValueError("candidate builder requires a legacy V30 source")
    return pa.schema([*old_schema, *(pa.field(name, pa.string()) for name in columns)])


def _candidate_layer_schema(
    old_schema: pa.Schema,
    destination: Path,
    original: Path,
    columns: tuple[str, ...],
    refresh_v31: bool,
    source_profile: str,
) -> pa.Schema:
    """Validate the source schema and prepare the candidate schema."""
    migrate_v33 = source_profile in {"V31", "V32"} and not refresh_v31
    schema = _build_candidate_schema(
        old_schema,
        columns,
        migrate_v33=migrate_v33,
        refresh_v31=refresh_v31,
        source_profile=source_profile,
    )
    if migrate_v33 or refresh_v31:
        if destination.exists() and any(destination.iterdir()):
            raise ValueError("target refresh destination is not empty")
        shutil.copytree(original, destination, dirs_exist_ok=True)
    return schema
