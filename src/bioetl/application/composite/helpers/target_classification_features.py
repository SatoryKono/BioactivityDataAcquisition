"""Row projection for composite target classification."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Final, cast

import polars as pl

from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.application.composite.helpers.target_classification_values import (
    text_value,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.behavior.identity_service import generate_content_hash
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_BATCH_ID,
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    TARGET_CLASSIFICATION_V36_FIELDS,
    composite_classification_row_id,
    target_classification_fields_for_version,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
)
from bioetl.domain.types import JsonDict

HASH_ANCHOR: Final = "1970-01-01T00:00:00+00:00"
METADATA_FIELDS: Final = (
    "target_classification_owner",
    "target_classification_completeness",
    "target_classification_absent_features",
)
FRAME_FIELDS: Final = (*TARGET_CLASSIFICATION_FIELDS, *METADATA_FIELDS)


def composite_classification_fields(
    table_contract: str, gold_contract_version: str | None
) -> tuple[str, ...]:
    """Resolve the versioned set accepted at the post-join/write boundary."""
    if table_contract not in {
        "3.0.0",
        "3.1.0",
        "3.2.0",
        "3.3.0",
        "3.4.0",
        "3.5.0",
        "3.6.0",
    }:
        raise ValueError(f"unknown target classification contract: {table_contract}")
    if gold_contract_version == "1.4.0" and table_contract != "3.4.0":
        raise ValueError(
            "Composite Gold 1.4.0 requires the target subclass contract 3.4.0"
        )
    if (gold_contract_version == "1.6.0") != (table_contract == "3.6.0"):
        raise ValueError(
            "Composite Gold 1.6.0 and target contract 3.6.0 must be paired"
        )
    if gold_contract_version == "1.5.0" and table_contract != "3.5.0":
        raise ValueError("Composite Gold 1.5.0 requires the catalytic contract 3.5.0")
    selected_fields = target_classification_fields_for_version(table_contract)
    if gold_contract_version == "1.3.0" and table_contract == "3.2.0":
        # V32 computes no scoped scalars. Seal explicit nulls for Gold.
        selected_fields = (*selected_fields, *TARGET_CLASSIFICATION_V33_FIELDS)
    return selected_fields


def schema_column_names(schema: object) -> frozenset[str] | None:
    """Return Pandera column names when the object exposes them."""
    current = schema
    to_schema = getattr(current, "to_schema", None)
    if callable(to_schema):
        current = to_schema()
    columns = getattr(current, "columns", None)
    if isinstance(columns, dict):
        return frozenset(str(name) for name in columns)
    return None


def project_gold_classification_frame(df: pl.DataFrame, schema: object) -> pl.DataFrame:
    """Keep target lineage and only the classification fields declared in Gold."""
    names = schema_column_names(schema)
    if names is None:
        return df
    seed_target_id = "chembl.target.target_id"
    if (
        "target_class_profile_sha256" in names
        and "target_id" not in df.columns
        and seed_target_id in df.columns
    ):
        df = df.with_columns(pl.col(seed_target_id).alias("target_id"))
    hidden = [
        column
        for column in (
            SOURCE_HASH_FIELD,
            *FRAME_FIELDS,
            *TARGET_CLASSIFICATION_DETAIL_FIELDS,
            *COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
            *TARGET_CLASSIFICATION_V34_FIELDS,
            *TARGET_CLASSIFICATION_V35_FIELDS,
            *TARGET_CLASSIFICATION_V36_FIELDS,
        )
        if column not in names and column in df.columns
    ]
    if not hidden:
        return df
    return df.drop(hidden)


def project_row(
    row: Mapping[str, object],
    *,
    source_hashes_index: Mapping[tuple[str, str], str],
    session: TargetClassificationRunState,
    classification_fields: tuple[str, ...],
    occurrence: str,
    started_at: str,
    seen: set[str],
    capture_input: Callable[[str, JsonDict], None] | None = None,
    target_ec_policy: str | None = None,
) -> dict[str, str | None]:
    """Project one joined row and classify it when a target id is present."""
    features = feature_bundle(
        row, source_hashes_index, target_ec_policy=target_ec_policy
    )
    business = cast(JsonDict, features["business"])
    if session.classification_schema_version != "3.3.0":
        # Historical inputs and evidence bytes must not acquire V33 features.
        business.pop("scoped_identifiers", None)
    if (
        "ec_assignment_status" in classification_fields
        or session.matching_policy_version == "hgnc-uniprot-reviewed-target-class-v3"
    ):
        # Only the ChEMBL seed owns primary component provenance.
        for field in ("target_components", "primary_component_id"):
            qualified = f"chembl.target.{field}"
            value = row[qualified] if qualified in row else row.get(field)
            if value is not None:
                business[field] = value
    if "enzyme_subclass_projection_version" in classification_fields:
        _retain_review_source_versions(row, business)
    absent = cast(tuple[str, ...], features["absent"])
    output = empty_output(str(features["completeness"]), absent)
    output.update(dict.fromkeys(classification_fields))
    target_id = text_value(business.get("target_id"))
    if target_id is None:
        return output
    _classify(
        session,
        business,
        output,
        occurrence,
        started_at,
        seen,
        target_id,
        classification_fields,
        capture_input,
    )
    return output


def _retain_review_source_versions(
    row: Mapping[str, object], business: JsonDict
) -> None:
    """Preserve explicit provider revisions for the reviewed protein form gate."""
    for key, qualified_columns in (
        ("chembl_release", ("chembl.target.chembl_release", "chembl_release")),
        (
            "uniprot_entry_version",
            ("uniprot.protein.entry_version", "uniprot.protein.uniprot_entry_version"),
        ),
    ):
        versions = {
            str(row[column])
            for column in qualified_columns
            if row.get(column) is not None
        }
        if versions:
            business[key] = (
                next(iter(versions)) if len(versions) == 1 else "conflicting_revisions"
            )


def empty_output(completeness: str, absent: tuple[str, ...]) -> dict[str, str | None]:
    """Return owner metadata and null classification fields."""
    output: dict[str, str | None] = dict.fromkeys(FRAME_FIELDS)
    output["target_classification_owner"] = COMPOSITE_CLASSIFICATION_OWNER
    output["target_classification_completeness"] = completeness
    output["target_classification_absent_features"] = json.dumps(
        list(absent), separators=(",", ":")
    )
    return output


def write_columns(
    df: pl.DataFrame, updates: Mapping[str, list[str | None]]
) -> pl.DataFrame:
    """Write the classification decisions into a frame."""
    result = df
    for name, values in updates.items():
        result = result.with_columns(pl.Series(name=name, values=values, dtype=pl.Utf8))
    return result


def row_hash(row: Mapping[str, object]) -> str | None:
    """Bind classification fields and the source digest into the row hash."""
    if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
        return text_value(row.get("content_hash"))
    if SOURCE_HASH_FIELD not in row:
        raise ValueError("classified target row lacks source hash provenance")
    payload: JsonDict = {
        name: value
        for name, value in row.items()
        if name != "content_hash" and not name.startswith("_")
    }
    payload["source_content_hash"] = row[SOURCE_HASH_FIELD]
    return str(generate_content_hash(payload, "composite_target"))


def _classify(
    session: TargetClassificationRunState,
    business: JsonDict,
    output: dict[str, str | None],
    occurrence: str,
    started_at: str,
    seen: set[str],
    target_id: str,
    classification_fields: tuple[str, ...],
    capture_input: Callable[[str, JsonDict], None] | None,
) -> None:
    row_id = composite_classification_row_id(target_id)
    if row_id in seen:
        raise ValueError("duplicate composite classification target id")
    seen.add(row_id)
    if capture_input is not None:
        capture_input(row_id, business)
    result = session.classify_detached(
        run_id=occurrence,
        batch_id=COMPOSITE_CLASSIFICATION_BATCH_ID,
        row_id=row_id,
        business_data=business,
        run_started_at=started_at,
    )
    for field_name in classification_fields:
        output[field_name] = text_value(result.projection.get(field_name))


__all__ = [
    "FRAME_FIELDS",
    "HASH_ANCHOR",
    "METADATA_FIELDS",
    "SOURCE_HASH_FIELD",
    "TARGET_ID_COLUMNS",
    "empty_output",
    "project_gold_classification_frame",
    "project_row",
    "row_hash",
    "schema_column_names",
    "write_columns",
]
