"""Additive Silver and Gold validation contracts for parent-structure extraction."""

from __future__ import annotations

from bioetl.domain.contracts.gold.chembl import ChEMBLMoleculeGoldSchema
from bioetl.domain.contracts.gold.pubchem import PubChemCompoundGoldSchema
from bioetl.domain.schemas.chembl.molecule import MoleculeSchema
from bioetl.domain.schemas.common.molecule_base import ParentStructureColumns
from bioetl.domain.schemas.pubchem.compound import PubchemMoleculeSchema

__all__ = [
    "ChEMBLMoleculeParentGoldSchema",
    "MoleculeParentSchema",
    "PubChemCompoundParentGoldSchema",
    "PubchemMoleculeParentSchema",
]


class MoleculeParentSchema(MoleculeSchema, ParentStructureColumns):
    """Preserve the base contract and accept optional parent-structure columns."""


class PubchemMoleculeParentSchema(PubchemMoleculeSchema, ParentStructureColumns):
    """Preserve the base contract and accept optional parent-structure columns."""


class ChEMBLMoleculeParentGoldSchema(ChEMBLMoleculeGoldSchema, ParentStructureColumns):
    """Preserve the base contract and accept optional parent-structure columns."""


class PubChemCompoundParentGoldSchema(
    PubChemCompoundGoldSchema, ParentStructureColumns
):
    """Preserve the base contract and accept optional parent-structure columns."""
