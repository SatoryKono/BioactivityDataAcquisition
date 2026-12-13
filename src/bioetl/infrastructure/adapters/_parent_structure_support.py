"""Toolkit access and chemical manipulation for parent-structure extraction.

The perception layer parses one candidate, neutralizes it with a managed
Uncharger and serializes its identifiers. It never tautomerizes, it never
resets isotopes, and it keeps the permanent charge of quaternary ammonium and
N-substituted pyridinium centers. The identifier serialization lives in the
private identifier module. The decision itself lives in the domain layer and
never sees a toolkit object.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from bioetl.domain.normalization.parent_structure_decision import NeutralizedParent
from bioetl.infrastructure.adapters._parent_structure_identifiers import (
    canonical_smiles,
    inchi_identifiers,
    isomeric_smiles,
    specified_stereo_count,
    stereo_group_count,
)

if TYPE_CHECKING:
    from types import ModuleType

__all__ = [
    "Atom",
    "Molecule",
    "RejectedParentStructure",
    "StructureKit",
    "load_structure_kit",
    "neutralize_candidate",
]

_NITROGEN = 7


class Atom(Protocol):
    """The atom surface the extraction needs from a toolkit molecule."""

    def GetAtomicNum(self) -> int:
        """Return the atomic number of the atom."""
        ...

    def GetFormalCharge(self) -> int:
        """Return the formal charge of the atom."""
        ...

    def GetTotalNumHs(self) -> int:
        """Return the number of hydrogens bound to the atom."""
        ...


class Molecule(Protocol):
    """The molecule surface the extraction needs from a toolkit molecule."""

    def GetAtoms(self) -> Iterable[Atom]:
        """Return the atoms of the molecule."""
        ...

    def GetNumAtoms(self) -> int:
        """Return the number of atoms in the molecule."""
        ...

    def GetStereoGroups(self) -> Iterable[object]:
        """Return the enhanced stereo groups of the molecule."""
        ...

    def GetAtomWithIdx(self, index: int) -> Atom:
        """Return the atom at the given index."""
        ...


@dataclass(frozen=True, slots=True)
class StructureKit:
    """The lazily imported RDKit modules the extraction needs."""

    chem: ModuleType
    standardize: ModuleType
    inchi: ModuleType | None
    version: str


class RejectedParentStructure(ValueError):
    """A parent candidate the toolkit refused to serialize."""


@lru_cache(maxsize=1)
def load_structure_kit() -> StructureKit:
    """Import RDKit on first use and fail closed when it is unavailable."""
    root = import_module("rdkit.rdBase")
    version = getattr(root, "rdkitVersion", None)
    if not isinstance(version, str) or not version.strip():
        raise ImportError("RDKit version unavailable")
    chem = import_module("rdkit.Chem")
    standardize = import_module("rdkit.Chem.MolStandardize.rdMolStandardize")
    if standardize.Uncharger is None:
        raise ImportError("RDKit uncharger unavailable")
    try:
        inchi = import_module("rdkit.Chem.inchi")
    except ImportError:
        inchi = None
    return StructureKit(
        chem=chem, standardize=standardize, inchi=inchi, version=version
    )


def neutralize_candidate(kit: StructureKit, smiles: str) -> NeutralizedParent:
    """Neutralize one parent candidate without losing protected chemistry."""
    molecule = _parse(kit, smiles)
    before = specified_stereo_count(kit, molecule)
    groups_before = stereo_group_count(molecule)
    permanent = _permanent_charges(molecule)
    uncharged = kit.standardize.Uncharger().uncharge(molecule)
    if specified_stereo_count(kit, uncharged) < before:
        return _unneutralized(kit, molecule, "stereo_lost_during_neutralization")
    for index, charge in permanent.items():
        if uncharged.GetAtomWithIdx(index).GetFormalCharge() != charge:
            return _unneutralized(kit, molecule, "permanent_charge_protected")
    isomeric, groups = isomeric_smiles(kit, uncharged)
    if groups != groups_before or not _round_trip_preserved(
        kit, isomeric, specified=before, groups=groups_before
    ):
        return _unneutralized(kit, molecule, "stereo_lost_during_neutralization")
    canonical = canonical_smiles(kit, uncharged)
    neutralized = isomeric != smiles
    inchi, inchi_key, warnings = inchi_identifiers(kit, uncharged)
    return NeutralizedParent(
        isomeric_smiles=isomeric,
        canonical_smiles=canonical,
        inchi=inchi,
        inchi_key=inchi_key,
        was_neutralized=neutralized,
        warnings=warnings,
    )


def _parse(kit: StructureKit, smiles: str) -> Molecule:
    """Parse one SMILES with an explicit result and full sanitization."""
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = True
    params.removeHs = True
    molecule = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise RejectedParentStructure("parent_parse_failed")
    return cast("Molecule", molecule)


def _permanent_charges(molecule: Molecule) -> dict[int, int]:
    """Snapshot the charges no neutralization may remove.

    A quaternary ammonium or N-substituted pyridinium nitrogen carries its
    positive charge without a removable hydrogen; the Uncharger must keep it.
    A negatively charged nitrogen is neutralizable and stays unprotected.
    """
    snapshot: dict[int, int] = {}
    for index, atom in enumerate(molecule.GetAtoms()):
        if atom.GetAtomicNum() != _NITROGEN:
            continue
        if atom.GetFormalCharge() <= 0:
            continue
        if atom.GetTotalNumHs() == 0:
            snapshot[index] = atom.GetFormalCharge()
    return snapshot


def _unneutralized(
    kit: StructureKit, molecule: Molecule, reason: str
) -> NeutralizedParent:
    """Keep the candidate structure when neutralization would lose chemistry.

    The isomeric identifier keeps the original stereochemistry and the
    canonical identifier is serialized without it, as in the neutral branch.
    """
    isomeric, _ = isomeric_smiles(kit, molecule)
    canonical = canonical_smiles(kit, molecule)
    return NeutralizedParent(
        isomeric_smiles=isomeric,
        canonical_smiles=canonical,
        was_neutralized=False,
        warnings=(reason,),
    )


def _round_trip_preserved(
    kit: StructureKit, isomeric: str, *, specified: int, groups: int
) -> bool:
    """Return whether the serialized structure keeps its stereochemistry."""
    try:
        molecule = _parse(kit, isomeric)
    except RejectedParentStructure:
        return False
    if stereo_group_count(molecule) != groups:
        return False
    return specified_stereo_count(kit, molecule) >= specified
