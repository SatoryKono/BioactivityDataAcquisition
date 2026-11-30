"""Physical V33 contract checks, independent of policy activation."""

import pandas as pd
import pandera.pandas as pa
import pytest
from pandera.typing import Series

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV33,
    target_v33_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v33_normalization_profile,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchemaV33,
    build_target_classification_scalar_model,
)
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


class _Base(pa.DataFrameModel):
    iuphar_source_completeness: Series[str] = pa.Field(nullable=True)


_Schema = build_target_classification_scalar_model(_Base, "TestScalarSchema", __name__)


def test_v33_columns_and_hash_coverage() -> None:
    profile = target_v33_normalization_profile()
    for name in FIELDS:
        assert TargetSchemaV33.to_schema().columns[name].nullable
        assert ChEMBLTargetGoldSchemaV33.to_schema().columns[name].nullable
        assert CHEMBL_TARGET_SCHEMA_V33.field(name).nullable
        assert profile.field_rules[name].include_in_hash
    assert target_v33_schema_hash() == target_v33_schema_hash()


@pytest.mark.parametrize(
    "updates",
    [
        {"iuphar_family_id": None},
        {"iuphar_type_index": ""},
    ],
)
def test_scalar_pairs_reject_invalid_values(updates: dict[str, object]) -> None:
    row = {
        "iuphar_family_name": "Family",
        "iuphar_family_id": "local:0320",
        "iuphar_type_name": "Type",
        "iuphar_type_index": "1-02",
        "iuphar_source_completeness": "typed",
    }
    _Schema.validate(pd.DataFrame([row]))
    row.update(updates)
    with pytest.raises(pa.errors.SchemaError):
        _Schema.validate(pd.DataFrame([row]))
