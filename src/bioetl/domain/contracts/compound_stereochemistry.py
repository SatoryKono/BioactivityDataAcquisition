"""Additive Silver and Gold validation contracts for compound stereochemistry."""

from __future__ import annotations

from bioetl.domain.contracts.gold.chembl import ChEMBLMoleculeGoldSchema
from bioetl.domain.contracts.gold.pubchem import PubChemCompoundGoldSchema
from bioetl.domain.schemas.chembl.molecule import MoleculeSchema
from bioetl.domain.schemas.common.molecule_base import StereochemistryColumns
from bioetl.domain.schemas.pubchem.compound import PubchemMoleculeSchema

__all__ = [
    "ChEMBLMoleculeStereoGoldSchema",
    "MoleculeStereoSchema",
    "PubChemCompoundStereoGoldSchema",
    "PubchemMoleculeStereoSchema",
]


class MoleculeStereoSchema(MoleculeSchema, StereochemistryColumns):
    """Preserve the base contract and accept optional stereochemistry columns."""


class PubchemMoleculeStereoSchema(PubchemMoleculeSchema, StereochemistryColumns):
    """Preserve the base contract and accept optional stereochemistry columns."""


class ChEMBLMoleculeStereoGoldSchema(ChEMBLMoleculeGoldSchema, StereochemistryColumns):
    """Preserve the base contract and accept optional stereochemistry columns."""


class PubChemCompoundStereoGoldSchema(
    PubChemCompoundGoldSchema, StereochemistryColumns
):
    """Preserve the base contract and accept optional stereochemistry columns."""
