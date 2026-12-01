"""Physical V33 contract checks, independent of policy activation."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pandera.pandas as pa
import pytest

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV33,
    target_v33_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v33_normalization_profile,
)
from bioetl.domain.schemas.chembl.target import TargetSchemaV33
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V33,
)

pytestmark = pytest.mark.unit
FIELDS = (
    "iuphar_family_name",
    "iuphar_family_id",
    "iuphar_type_name",
    "iuphar_type_index",
)
_PAIR_FIELDS = {
    "iuphar_family_name": "Family",
    "iuphar_family_id": "local:0320",
    "iuphar_type_name": "Type",
    "iuphar_type_index": "1-02",
}


def _typed_frame(
    schema_cls: type[pa.DataFrameModel], row: dict[str, object]
) -> pd.DataFrame:
    frame = pd.DataFrame([row])
    for name, column in schema_cls.to_schema().columns.items():
        dtype = str(column.dtype).lower()
        if "bool" in dtype:
            # Pandera bool columns here expect numpy bool, not BooleanDtype.
            frame[name] = frame[name].map(
                lambda value: None if value is pd.NA or value is None else bool(value)
            )
        elif "int" in dtype:
            frame[name] = frame[name].astype("Int64")
        elif "float" in dtype:
            frame[name] = pd.to_numeric(frame[name], errors="coerce")
    return frame


def _gold_row(**updates: object) -> dict[str, object]:
    row: dict[str, object] = dict.fromkeys(
        ChEMBLTargetGoldSchemaV33.to_schema().columns
    )
    row.update(
        entity_id="chembl:CHEMBL1",
        target_id="CHEMBL1",
        content_hash="a" * 64,
        species_group_flag=False,
        _dq_warn=False,
        _dq_error=False,
        _index=0,
        **_PAIR_FIELDS,
    )
    row.update(updates)
    return row


def _target_row(**updates: object) -> dict[str, object]:
    row: dict[str, object] = dict.fromkeys(TargetSchemaV33.to_schema().columns, pd.NA)
    row.update(
        entity_id="a" * 16,
        content_hash="b" * 64,
        _run_id="run1",
        _run_type="incremental",
        _ingestion_ts="2026-01-01T00:00:00Z",
        _index=0,
        _dq_warn=False,
        _dq_error=False,
        target_id="CHEMBL1",
        target_type="SINGLE PROTEIN",
        pref_name="Example",
        organism="Homo sapiens",
        species_group_flag=False,
        **_PAIR_FIELDS,
    )
    row.update(updates)
    return row


def test_v33_columns_and_hash_coverage() -> None:
    profile = target_v33_normalization_profile()
    for name in FIELDS:
        assert TargetSchemaV33.to_schema().columns[name].nullable
        assert ChEMBLTargetGoldSchemaV33.to_schema().columns[name].nullable
        assert CHEMBL_TARGET_SCHEMA_V33.field(name).nullable
        assert profile.field_rules[name].include_in_hash
    assert hasattr(TargetSchemaV33, "scalar_pairs")
    assert hasattr(ChEMBLTargetGoldSchemaV33, "scalar_pairs")
    assert target_v33_schema_hash() == target_v33_schema_hash()


@pytest.mark.parametrize(
    ("schema_cls", "builder"),
    [
        (TargetSchemaV33, _target_row),
        (ChEMBLTargetGoldSchemaV33, _gold_row),
    ],
)
@pytest.mark.parametrize(
    "updates",
    [
        {"iuphar_family_id": None},
        # Pair XOR: filled name + missing index ("" is notna and only checks format).
        {"iuphar_type_name": "Type", "iuphar_type_index": None},
        {"iuphar_type_index": ""},
    ],
)
def test_scalar_pairs_reject_invalid_values(
    schema_cls: type[pa.DataFrameModel],
    builder: Callable[..., dict[str, object]],
    updates: dict[str, object],
) -> None:
    valid = _typed_frame(schema_cls, builder())
    schema_cls.validate(valid)
    invalid = _typed_frame(schema_cls, builder(**updates))
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(invalid)
