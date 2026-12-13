"""Owner tests for additive parent-structure Pandera contracts (PARENT-06)."""

from __future__ import annotations

import pytest

from bioetl.domain.contracts.compound_parent_structure import (
    ChEMBLMoleculeParentGoldSchema,
    MoleculeParentSchema,
    PubChemCompoundParentGoldSchema,
    PubchemMoleculeParentSchema,
)
from bioetl.domain.contracts.gold.chembl import ChEMBLMoleculeGoldSchema
from bioetl.domain.contracts.gold.pubchem import PubChemCompoundGoldSchema
from bioetl.domain.normalization.parent_structure_columns import (
    PARENT_STRUCTURE_COLUMNS,
    PARENT_STRUCTURE_COUNT_COLUMNS,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureStatus,
)
from bioetl.domain.schemas.chembl.molecule import MoleculeSchema
from bioetl.domain.schemas.pubchem.compound import PubchemMoleculeSchema

pytestmark = pytest.mark.unit

_SCHEMA_PAIRS = (
    (MoleculeSchema, MoleculeParentSchema),
    (PubchemMoleculeSchema, PubchemMoleculeParentSchema),
    (ChEMBLMoleculeGoldSchema, ChEMBLMoleculeParentGoldSchema),
    (PubChemCompoundGoldSchema, PubChemCompoundParentGoldSchema),
)


@pytest.mark.parametrize(("base_schema", "parent_schema"), _SCHEMA_PAIRS)
def test_parent_contract_extends_base_with_nullable_parent_columns(
    base_schema: type[object],
    parent_schema: type[object],
) -> None:
    """Each additive contract preserves every base column and appends nullable fields."""
    base_compiled = base_schema.to_schema()  # type: ignore[attr-defined]
    parent_compiled = parent_schema.to_schema()  # type: ignore[attr-defined]
    base_columns = set(base_compiled.columns)
    parent_columns = set(parent_compiled.columns)
    assert parent_compiled.strict == base_compiled.strict

    assert base_columns.issubset(parent_columns)
    assert parent_columns - base_columns == set(PARENT_STRUCTURE_COLUMNS)

    for column_name in PARENT_STRUCTURE_COLUMNS:
        column = parent_compiled.columns[column_name]
        assert column.nullable is True
        assert column.required is False

    for column_name in PARENT_STRUCTURE_COUNT_COLUMNS:
        assert str(parent_compiled.columns[column_name].dtype) == "Int64"


@pytest.mark.parametrize("parent_schema", tuple(pair[1] for pair in _SCHEMA_PAIRS))
def test_parent_contract_keeps_the_neutralization_flag_nullable(
    parent_schema: type[object],
) -> None:
    """The neutralization flag keeps true, false and an unknown value distinct."""
    import pandas as pd

    compiled = parent_schema.to_schema()  # type: ignore[attr-defined]
    column = compiled.columns["parent_was_neutralized"]
    assert str(column.dtype) == "boolean"

    validated = column.validate(
        pd.DataFrame(
            {"parent_was_neutralized": pd.Series([True, False, None], dtype="boolean")}
        )
    )
    flag = validated["parent_was_neutralized"]
    assert flag.tolist()[:2] == [True, False]
    assert flag.isna().tolist() == [False, False, True]
    assert column.required is False


@pytest.mark.parametrize("parent_schema", tuple(pair[1] for pair in _SCHEMA_PAIRS))
def test_parent_contract_validates_status_and_inchikey(
    parent_schema: type[object],
) -> None:
    """Parent statuses stay in-vocabulary and InChIKeys keep their shape."""
    import pandas as pd

    compiled = parent_schema.to_schema()  # type: ignore[attr-defined]
    valid_statuses = [status.value for status in ParentStructureStatus]
    status_col = compiled.columns["parent_status"]
    status_col.validate(
        pd.DataFrame(
            {
                "parent_status": pd.Series(
                    ["cleaned", "mixture_preserved", None], dtype="string"
                )
            }
        )
    )

    import pandera.errors as pa_errors

    with pytest.raises(pa_errors.SchemaError):
        status_col.validate(
            pd.DataFrame({"parent_status": pd.Series(["dedup_key"], dtype="string")})
        )

    key_col = compiled.columns["parent_inchi_key"]
    key_col.validate(
        pd.DataFrame(
            {
                "parent_inchi_key": pd.Series(
                    ["QTBSBXVTEAMEQO-UHFFFAOYSA-N", None], dtype="string"
                )
            }
        )
    )
    with pytest.raises(pa_errors.SchemaError):
        key_col.validate(
            pd.DataFrame({"parent_inchi_key": pd.Series(["not-a-key"], dtype="string")})
        )

    assert set(valid_statuses) == {
        "unchanged",
        "cleaned",
        "mixture_preserved",
        "non_pharmaceutical_counterion",
        "invalid_smiles",
        "missing_structure",
        "toolkit_unavailable",
        "invalid_identifier",
    }
