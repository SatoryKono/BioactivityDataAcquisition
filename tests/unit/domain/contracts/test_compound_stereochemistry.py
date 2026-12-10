"""Owner tests for additive compound stereochemistry Pandera contracts."""

from __future__ import annotations

import pandas as pd
import pandera.errors as pa_errors
import pytest

from bioetl.domain.contracts.compound_stereochemistry import (
    ChEMBLMoleculeStereoGoldSchema,
    MoleculeStereoSchema,
    PubChemCompoundStereoGoldSchema,
    PubchemMoleculeStereoSchema,
)
from bioetl.domain.contracts.gold.chembl import ChEMBLMoleculeGoldSchema
from bioetl.domain.contracts.gold.pubchem import PubChemCompoundGoldSchema
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
    STEREOCHEMISTRY_COUNT_COLUMNS,
    StereochemistryStatus,
)
from bioetl.domain.schemas.chembl.molecule import MoleculeSchema
from bioetl.domain.schemas.pubchem.compound import PubchemMoleculeSchema

pytestmark = pytest.mark.unit

_SCHEMA_PAIRS = (
    (MoleculeSchema, MoleculeStereoSchema),
    (PubchemMoleculeSchema, PubchemMoleculeStereoSchema),
    (ChEMBLMoleculeGoldSchema, ChEMBLMoleculeStereoGoldSchema),
    (PubChemCompoundGoldSchema, PubChemCompoundStereoGoldSchema),
)


@pytest.mark.parametrize(("base_schema", "stereo_schema"), _SCHEMA_PAIRS)
def test_stereo_contract_extends_base_with_nullable_stereochemistry_columns(
    base_schema: type[object],
    stereo_schema: type[object],
) -> None:
    """Each additive contract preserves every base column and appends 6 nullable fields."""
    base_compiled = base_schema.to_schema()  # type: ignore[attr-defined]
    stereo_compiled = stereo_schema.to_schema()  # type: ignore[attr-defined]
    base_columns = set(base_compiled.columns)
    stereo_columns = set(stereo_compiled.columns)
    assert stereo_compiled.strict == base_compiled.strict

    assert base_columns.issubset(stereo_columns)
    assert stereo_columns - base_columns == set(STEREOCHEMISTRY_COLUMNS)

    for column_name in STEREOCHEMISTRY_COLUMNS:
        column = stereo_compiled.columns[column_name]
        assert column.nullable is True
        assert column.required is False

    for column_name in STEREOCHEMISTRY_COUNT_COLUMNS:
        assert str(stereo_compiled.columns[column_name].dtype) == "Int64"


@pytest.mark.parametrize("stereo_schema", tuple(pair[1] for pair in _SCHEMA_PAIRS))
def test_stereo_contract_validates_count_and_status_constraints(
    stereo_schema: type[object],
) -> None:
    """Counts accept zero and null separately while rejecting negatives and unknown status."""
    compiled = stereo_schema.to_schema()  # type: ignore[attr-defined]
    pairs_col = compiled.columns["enantiomer_pairs"]
    status_col = compiled.columns["stereochemistry_status"]

    # Zero is distinct from null and both are valid for nullable integer counts.
    validated_counts = pairs_col.validate(
        pd.DataFrame({"enantiomer_pairs": pd.Series([0, 2, None], dtype="Int64")})
    )["enantiomer_pairs"]
    assert validated_counts.iloc[0] == 0
    assert pd.isna(validated_counts.iloc[2])

    with pytest.raises(pa_errors.SchemaError):
        pairs_col.validate(
            pd.DataFrame({"enantiomer_pairs": pd.Series([-1], dtype="Int64")})
        )

    valid_statuses = [status.value for status in StereochemistryStatus]
    status_col.validate(
        pd.DataFrame(
            {
                "stereochemistry_status": pd.Series(
                    [*valid_statuses, None], dtype="object"
                )
            }
        )
    )

    with pytest.raises(pa_errors.SchemaError):
        status_col.validate(
            pd.DataFrame(
                {
                    "stereochemistry_status": pd.Series(
                        ["unexpected_status"], dtype="object"
                    )
                }
            )
        )
