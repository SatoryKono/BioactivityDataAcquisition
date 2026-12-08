"""Physical V33 projection accepts only complete earlier profiles."""

from datetime import UTC, datetime

import pandas as pd
import pandera.pandas as pa
import pytest
from pandera.errors import SchemaErrors
from pandera.pandas import DataFrameModel
from pandera.typing import Series

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    validate_physical_projection,
)

pytestmark = pytest.mark.unit


class EmptyModel(DataFrameModel):
    """Permissive model isolates the physical column checks."""


class NullableTaxonModel(DataFrameModel):
    taxonomy_id: Series[pd.Int64Dtype] = pa.Field(nullable=True)


def row(version: str) -> dict[str, object]:
    return dict.fromkeys(target_classification_fields_for_version(version))


def gold_scd_rows(
    source: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    historical = {
        **row(source),
        "target_id": "CHEMBL1",
        "description": None,
        "_valid_from": datetime(2020, 1, 1, tzinfo=UTC),
        "_valid_to": "2021-01-01T00:00:00Z",
        "_is_current": False,
        "_version": 1,
    }
    current = {
        **historical,
        "_valid_from": "2021-01-01T00:00:00+00:00",
        "_valid_to": None,
        "_is_current": True,
        "_version": 2,
    }
    old = [historical, current]
    new = [{**record, **row("3.3.0")} for record in old]
    return old, new


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
def test_v33_gold_scd_preserves_valid_historical_and_current_rows(source: str) -> None:
    old, new = gold_scd_rows(source)
    before = [record.copy() for record in old], [record.copy() for record in new]

    result = validate_physical_projection(
        "gold", EmptyModel, old, new, "3.3.0", source_contract=source
    )

    assert result["policy_id"] == f"target_v3{source[2]}_to_v33_physical_v1"
    assert result["physical_columns_preserved"] is True
    assert result["storage_envelope_columns"] == [
        "_is_current",
        "_valid_from",
        "_valid_to",
        "_version",
    ]
    assert (old, new) == before


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
@pytest.mark.parametrize("cohort", ["source", "candidate"])
@pytest.mark.parametrize("row_index", [0, 1], ids=["historical", "current"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("_valid_from", "2020-01-01"),
        ("_valid_from", None),
        ("_valid_to", "not-a-time"),
        ("_valid_to", 123),
        ("_is_current", 1),
        ("_is_current", "true"),
        ("_version", True),
        ("_version", 0),
        ("_version", "2"),
    ],
)
def test_v33_gold_scd_rejects_invalid_metadata_in_every_row(
    source: str, cohort: str, row_index: int, field: str, value: object
) -> None:
    old, new = gold_scd_rows(source)
    (old if cohort == "source" else new)[row_index][field] = value

    with pytest.raises(ValueError, match=f"Gold SCD {field}"):
        validate_physical_projection(
            "gold", EmptyModel, old, new, "3.3.0", source_contract=source
        )


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
def test_gold_scd_checks_additional_candidate_rows(source: str) -> None:
    """Physical validation must not assume the two cohorts have equal lengths."""
    old, new = gold_scd_rows(source)
    new.append({**new[-1], "target_id": "CHEMBL2", "_version": True})

    with pytest.raises(ValueError, match="Gold SCD _version"):
        validate_physical_projection(
            "gold", EmptyModel, old, new, "3.3.0", source_contract=source
        )


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
def test_v33_accepts_exact_version_delta_and_preserves_inputs(source: str) -> None:
    old = {**row(source), "existing": "preserved"}
    new = {**old, **row("3.3.0")}
    before = old.copy(), new.copy()
    result = validate_physical_projection("silver", EmptyModel, [old], [new], "3.3.0")
    assert result["physical_columns_preserved"] is True
    assert result["policy_id"] == "target_v33_runtime_shape"
    assert (old, new) == before


@pytest.mark.parametrize("invalid", [True, "9606", 9606.5])
def test_nullable_silver_taxon_does_not_coerce_invalid_values(invalid: object) -> None:
    old = [{**row("3.1.0"), "taxonomy_id": value} for value in (None, invalid)]
    new = [{**record, **row("3.3.0")} for record in old]

    with pytest.raises(SchemaErrors):
        validate_physical_projection("silver", NullableTaxonModel, old, new, "3.3.0")


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0", "3.3.0"])
def test_v33_rejects_partial_mixed_source(source: str) -> None:
    old = row(source)
    if source == "3.1.0":
        old[next(iter(set(row("3.2.0")) - set(old)))] = None
    if source == "3.2.0":
        old[next(iter(set(row("3.3.0")) - set(old)))] = None
    with pytest.raises(ValueError, match="complete V31 or V32"):
        validate_physical_projection(
            "silver", EmptyModel, [old], [row("3.3.0")], "3.3.0"
        )


@pytest.mark.parametrize("mutation", ["missing", "extra", "refresh"])
def test_v33_rejects_invalid_destination(mutation: str) -> None:
    old, new = row("3.2.0"), row("3.3.0")
    if mutation == "missing":
        new.pop(next(iter(set(new) - set(old))))
    if mutation == "extra":
        new["unexpected"] = None
    with pytest.raises(ValueError):
        validate_physical_projection(
            "silver",
            EmptyModel,
            [old],
            [new],
            "3.3.0",
            refresh_v31=mutation == "refresh",
        )


def test_previous_modes_remain_supported() -> None:
    v30, v31, v32 = row("3.0.0"), row("3.1.0"), row("3.2.0")
    assert validate_physical_projection("silver", EmptyModel, [v30], [v31])[
        "physical_columns_preserved"
    ]
    assert validate_physical_projection("silver", EmptyModel, [v30], [v32], "3.2.0")[
        "physical_columns_preserved"
    ]
    assert (
        validate_physical_projection(
            "silver", EmptyModel, [v31], [v31], refresh_v31=True
        )["policy_id"]
        == "existing_physical_target_v31_to_v31_v1"
    )


def test_v34_delta_history_widens_only_gold_taxonomy(tmp_path) -> None:
    import pyarrow as arrow
    from deltalake import DeltaTable, write_deltalake

    from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
    from bioetl.infrastructure.storage.target_migration_delta_history import (
        _validate_v33_delta_history,
    )
    from bioetl.infrastructure.storage.target_migration_physical import _write_layer

    source, candidate = tmp_path / "source", tmp_path / "candidate"
    old, new = row("3.1.0"), row("3.4.0")
    schema = arrow.schema(
        [arrow.field("taxonomy_id", arrow.int64())]
        + [arrow.field(name, arrow.string()) for name in old]
    )
    write_deltalake(
        source, arrow.Table.from_pylist([{"taxonomy_id": 9606, **old}], schema=schema)
    )

    _write_layer(
        candidate,
        source,
        [{"taxonomy_id": 9606, **new}],
        tuple(new),
        source_profile="V31",
        widen_gold_taxonomy=True,
    )

    _validate_v33_delta_history(source, candidate, widen_gold_taxonomy=True)
    with pytest.raises(ValueError, match="changed a source Delta field"):
        _validate_v33_delta_history(source, candidate)
    before = DeltaTable(candidate, version=0)
    after = DeltaTable(candidate)
    assert (
        delta_schema_to_pyarrow(before.schema()).field("taxonomy_id").type
        == arrow.int64()
    )
    assert (
        delta_schema_to_pyarrow(after.schema()).field("taxonomy_id").type
        == arrow.float64()
    )
    assert after.metadata().id == before.metadata().id
    assert after.version() == 1
    assert after.to_pyarrow_table(columns=["taxonomy_id"]).to_pylist() == [
        {"taxonomy_id": 9606.0}
    ]


def test_v34_requires_explicit_isolated_v31_transition() -> None:
    from bioetl.infrastructure.storage.target_classification_migration_state import (
        resolve_target_migration_transition,
    )

    transition = resolve_target_migration_transition(
        "V31", "V34", isolated_rehearsal=True
    )
    assert transition.destination_contract_version == "3.4.0"
    for source, options in (
        ("V31", {}),
        ("V31", {"synthetic_rehearsal": True}),
        ("V32", {"isolated_rehearsal": True}),
    ):
        with pytest.raises(ValueError, match="unsupported target migration transition"):
            resolve_target_migration_transition(source, "V34", **options)
