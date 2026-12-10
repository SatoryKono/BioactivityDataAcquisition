# mypy: disable-error-code="misc"
"""Additive stereochemistry columns shared by the Silver and Gold contracts."""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
from pandera.typing import Series

from bioetl.domain.normalization.chemical_standardization_contract import (
    StereochemistryStatus,
)


class StereochemistryColumns(pa.DataFrameModel):
    """Declared integer counts and provenance; earlier records may omit the columns."""

    enantiomer_pairs: Series[pd.Int64Dtype] | None = pa.Field(
        nullable=True, coerce=True, ge=0
    )
    chiral_isomers: Series[pd.Int64Dtype] | None = pa.Field(
        nullable=True, coerce=True, ge=0
    )
    achiral_isomers: Series[pd.Int64Dtype] | None = pa.Field(
        nullable=True, coerce=True, ge=0
    )
    stereochemistry_status: Series[str] | None = pa.Field(
        nullable=True,
        isin=[status.value for status in StereochemistryStatus],
    )
    stereochemistry_policy_version: Series[str] | None = pa.Field(nullable=True)
    stereochemistry_input_source: Series[str] | None = pa.Field(
        nullable=True,
        isin=["standardized_isomeric_smiles", "isomeric_smiles", "canonical_smiles"],
    )
