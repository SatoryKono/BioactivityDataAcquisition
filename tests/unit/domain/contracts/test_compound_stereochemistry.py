"""Contracts for the opt-in Silver and Gold compound stereochemistry layout."""

from __future__ import annotations

import pandas as pd
import pytest
from pandera.errors import SchemaError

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
)
from bioetl.domain.schemas.chembl.molecule import MoleculeSchema
from bioetl.domain.schemas.pubchem.compound import PubchemMoleculeSchema

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("legacy_contract", "current_contract"),
    [
        (MoleculeSchema, MoleculeStereoSchema),
        (PubchemMoleculeSchema, PubchemMoleculeStereoSchema),
        (ChEMBLMoleculeGoldSchema, ChEMBLMoleculeStereoGoldSchema),
        (PubChemCompoundGoldSchema, PubChemCompoundStereoGoldSchema),
    ],
)
def test_compound_contract_extends_legacy_schema_with_nullable_stereo_fields(
    legacy_contract, current_contract
) -> None:
    legacy = legacy_contract.to_schema()
    current = current_contract.to_schema()
    assert current.strict == legacy.strict
    assert set(current.columns).difference(legacy.columns) == set(
        STEREOCHEMISTRY_COLUMNS
    )
    stereo = current.select_columns(list(STEREOCHEMISTRY_COLUMNS))
    for name in STEREOCHEMISTRY_COLUMNS:
        assert stereo.columns[name].nullable
        assert not stereo.columns[name].required

    projected = stereo.validate(
        pd.DataFrame(
            {
                "enantiomer_pairs": [0, None],
                "stereochemistry_status": ["achiral", "missing_structure"],
            }
        )
    )
    for name in STEREOCHEMISTRY_COUNT_COLUMNS:
        assert str(stereo.columns[name].dtype) == "Int64"
    assert projected["enantiomer_pairs"].iloc[0] == 0
    assert pd.isna(projected["enantiomer_pairs"].iloc[1])
    with pytest.raises(SchemaError):
        stereo.validate(pd.DataFrame({"enantiomer_pairs": [-1]}))
