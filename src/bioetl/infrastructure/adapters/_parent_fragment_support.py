"""Toolkit access and chemical perception for parent-fragment resolution.

The perception layer answers three questions about one component: how it is
written, how much charge it carries and which ionizable centers it holds. The
decision itself lives in the domain layer and never sees a toolkit object.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from types import ModuleType

__all__ = [
    "Atom",
    "Bond",
    "FragmentToolkit",
    "Molecule",
    "anion_capable",
    "anion_sites",
    "canonical_smiles",
    "carbon_atoms",
    "cation_capable",
    "cation_sites",
    "formal_charge",
    "load_fragment_toolkit",
]

_CARBON = 6
_NITROGEN = 7
_OXYGEN = 8
_SULFUR = 16
_DOUBLE_BOND = 2.0
_TRIPLE_BOND = 3.0


@dataclass(frozen=True, slots=True)
class FragmentToolkit:
    """The lazily imported RDKit chemistry module."""

    chem: ModuleType
    version: str


@lru_cache(maxsize=1)
def load_fragment_toolkit() -> FragmentToolkit:
    """Import the RDKit chemistry module on first use and fail closed."""
    chem = import_module("rdkit.Chem")
    if getattr(chem, "MolFromSmiles", None) is None:
        raise ImportError("RDKit chemistry module is unavailable")
    version = getattr(import_module("rdkit.rdBase"), "rdkitVersion", "")
    return FragmentToolkit(chem=chem, version=str(version))


class Bond(Protocol):
    """The bond surface the perception needs from a toolkit molecule."""

    def GetBondTypeAsDouble(self) -> float:
        """Return the bond order as a float."""
        ...

    def GetOtherAtom(self, atom: Atom) -> Atom:
        """Return the atom at the other end of the bond."""
        ...


class Atom(Protocol):
    """The atom surface the perception needs from a toolkit molecule."""

    def GetAtomicNum(self) -> int:
        """Return the atomic number of the atom."""
        ...

    def GetFormalCharge(self) -> int:
        """Return the formal charge of the atom."""
        ...

    def GetDegree(self) -> int:
        """Return the number of heavy-atom neighbours."""
        ...

    def GetTotalNumHs(self) -> int:
        """Return the number of hydrogens bound to the atom."""
        ...

    def GetIsAromatic(self) -> bool:
        """Return whether the atom belongs to an aromatic ring."""
        ...

    def GetNeighbors(self) -> list[Atom]:
        """Return the atoms bonded to this atom."""
        ...

    def GetBonds(self) -> list[Bond]:
        """Return the bonds of this atom."""
        ...


class Molecule(Protocol):
    """The molecule surface the perception needs from a toolkit molecule."""

    def GetAtoms(self) -> Iterable[Atom]:
        """Return the atoms of the molecule."""
        ...

    def GetStereoGroups(self) -> Iterable[object]:
        """Return the enhanced stereo groups of the molecule."""
        ...


def canonical_smiles(kit: FragmentToolkit, molecule: Molecule) -> str:
    """Return the canonical SMILES of one component.

    Enhanced stereo groups (such as AND/OR) are preserved with CXSMILES so a
    relative configuration is never dropped silently during perception.
    """
    writer = getattr(kit.chem, "MolToCXSmiles", None)
    try:
        grouped = tuple(molecule.GetStereoGroups())
    except AttributeError:
        grouped = ()
    if writer is not None and grouped:
        return str(writer(molecule, canonical=True, isomericSmiles=True))
    return str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True))


def formal_charge(molecule: Molecule) -> int:
    """Return the total formal charge of one component."""
    return sum(atom.GetFormalCharge() for atom in molecule.GetAtoms())


def carbon_atoms(molecule: Molecule) -> int:
    """Return the number of carbon atoms of one component."""
    return sum(1 for atom in molecule.GetAtoms() if atom.GetAtomicNum() == _CARBON)


def cation_sites(molecule: Molecule) -> int:
    """Return the number of nitrogens a component can protonate."""
    return sum(1 for atom in molecule.GetAtoms() if _is_basic_nitrogen(atom))


def anion_sites(molecule: Molecule) -> int:
    """Return the number of acidic protons a component carries."""
    return sum(1 for atom in molecule.GetAtoms() if _is_acidic_oxygen(atom))


def cation_capable(molecule: Molecule) -> bool:
    """Return whether a component carries a nitrogen that can be protonated."""
    return cation_sites(molecule) > 0


def anion_capable(molecule: Molecule) -> bool:
    """Return whether a component carries an acid that can lose a proton."""
    return anion_sites(molecule) > 0


def _is_basic_nitrogen(atom: Atom) -> bool:
    """Return whether one atom is a nitrogen with an available lone pair."""
    if atom.GetAtomicNum() != _NITROGEN:
        return False
    if atom.GetFormalCharge() > 0:
        return False
    if atom.GetDegree() >= 4:
        return False
    if atom.GetIsAromatic() and atom.GetTotalNumHs() > 0:
        return False
    return not _is_deactivated_nitrogen(atom)


def _is_deactivated_nitrogen(atom: Atom) -> bool:
    """Return whether a carbonyl or a sulfonyl deactivates a nitrogen."""
    for neighbour in atom.GetNeighbors():
        if neighbour.GetAtomicNum() == _CARBON and _deactivates_nitrogen(neighbour):
            return True
        if neighbour.GetAtomicNum() == _SULFUR and _has_sulfonyl(neighbour):
            return True
    return False


def _deactivates_nitrogen(carbon: Atom) -> bool:
    """Return whether a carbon withdraws the lone pair of an adjacent nitrogen."""
    for bond in carbon.GetBonds():
        if bond.GetBondTypeAsDouble() == _TRIPLE_BOND:
            return True
        other = bond.GetOtherAtom(carbon)
        if bond.GetBondTypeAsDouble() == _DOUBLE_BOND and other.GetAtomicNum() in (
            _OXYGEN,
            _NITROGEN,
        ):
            return True
    return False


def _has_sulfonyl(sulfur: Atom) -> bool:
    """Return whether a sulfur carries two double-bonded oxygens."""
    double_bonded = sum(
        1
        for bond in sulfur.GetBonds()
        if bond.GetBondTypeAsDouble() == _DOUBLE_BOND
        and bond.GetOtherAtom(sulfur).GetAtomicNum() == _OXYGEN
    )
    return double_bonded >= 2


def _is_acidic_oxygen(atom: Atom) -> bool:
    """Return whether one atom is a protonated acid oxygen."""
    if atom.GetAtomicNum() not in (_OXYGEN, _SULFUR):
        return False
    if atom.GetTotalNumHs() == 0:
        return False
    return any(_is_acidic_center(neighbour) for neighbour in atom.GetNeighbors())


def _is_acidic_center(neighbour: Atom) -> bool:
    """Return whether the neighbour of a protonated heteroatom is an acid."""
    if neighbour.GetAtomicNum() == _CARBON:
        return _has_carbonyl(neighbour)
    if neighbour.GetAtomicNum() == _SULFUR:
        return _has_sulfonyl(neighbour)
    return False


def _has_carbonyl(carbon: Atom) -> bool:
    """Return whether a carbon carries a double-bonded oxygen."""
    return any(
        bond.GetBondTypeAsDouble() == _DOUBLE_BOND
        and bond.GetOtherAtom(carbon).GetAtomicNum() == _OXYGEN
        for bond in carbon.GetBonds()
    )
