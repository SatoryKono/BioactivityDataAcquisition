"""Element sets, toolkit types and fragment rules for the normalization stage."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from types import ModuleType

__all__ = [
    "METAL_ELEMENTS",
    "PROTECTED_METAL_ELEMENTS",
    "Atom",
    "Molecule",
    "Toolkit",
    "has_organic_component",
    "metal_atoms",
    "metal_separated",
    "protection_reasons",
]

# Metals whose disconnection is chemically wrong or ambiguous: they form
# coordination and organometallic structures where the metal-ligand bonds
# carry the chemistry. The parent-extraction task names Pt, Ru, Au and Fe.
PROTECTED_METAL_ELEMENTS = frozenset({"Pt", "Ru", "Au", "Fe"})

# Every element treated as a metal by the salt-confirmation rule. The
# protected set above is a subset of it: a metal that is never scanned
# cannot be protected from the disconnector.
METAL_ELEMENTS = frozenset(
    {
        "Al",
        "Au",
        "Ba",
        "Be",
        "Bi",
        "Ca",
        "Cd",
        "Ce",
        "Co",
        "Cr",
        "Cs",
        "Cu",
        "Fe",
        "Ga",
        "Gd",
        "Hg",
        "In",
        "Ir",
        "K",
        "La",
        "Li",
        "Mg",
        "Mn",
        "Mo",
        "Na",
        "Nb",
        "Nd",
        "Ni",
        "Os",
        "Pb",
        "Pd",
        "Pr",
        "Pt",
        "Rb",
        "Re",
        "Rh",
        "Ru",
        "Sb",
        "Sc",
        "Sm",
        "Sn",
        "Sr",
        "Ta",
        "Ti",
        "Tl",
        "V",
        "W",
        "Y",
        "Yb",
        "Zn",
        "Zr",
    }
)

_CARBON_ATOMIC_NUMBER = 6
_HEAVY_ATOMIC_NUMBER = 2


class Atom(Protocol):
    """The atom surface the stage needs from a toolkit molecule."""

    def GetAtomicNum(self) -> int:
        """Return the atomic number of the atom."""
        ...

    def GetSymbol(self) -> str:
        """Return the element symbol of the atom."""
        ...

    def GetNeighbors(self) -> list[Atom]:
        """Return the atoms bonded to this atom."""
        ...


class Molecule(Protocol):
    """The molecule surface the stage needs from a toolkit molecule."""

    def GetAtoms(self) -> Iterable[Atom]:
        """Return the atoms of the molecule."""
        ...

    def GetNumAtoms(self) -> int:
        """Return the number of atoms in the molecule."""
        ...

    def GetStereoGroups(self) -> Iterable[object]:
        """Return the enhanced stereo groups of the molecule."""
        ...


@dataclass(frozen=True, slots=True)
class Toolkit:
    """The lazily imported RDKit modules the stage needs."""

    chem: ModuleType
    standardize: ModuleType
    version: str


def heavy_neighbours(metal: Atom) -> list[Atom]:
    """Return the non-hydrogen neighbours of one metal atom."""
    return [
        atom
        for atom in metal.GetNeighbors()
        if atom.GetAtomicNum() >= _HEAVY_ATOMIC_NUMBER
    ]


def metal_atoms(molecule: Molecule) -> list[Atom]:
    """Return the metal atoms of one molecule."""
    return [atom for atom in molecule.GetAtoms() if atom.GetSymbol() in METAL_ELEMENTS]


def protection_reasons(metal: Atom) -> tuple[str, ...]:
    """Return the reasons a metal must keep its ligands."""
    if metal.GetSymbol() in PROTECTED_METAL_ELEMENTS:
        return ("coordination_complex_protected",)
    neighbours = heavy_neighbours(metal)
    if len(neighbours) > 1:
        return ("coordination_complex_protected",)
    if any(atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in neighbours):
        return ("organometallic_bond_protected",)
    return ()


def has_organic_component(kit: Toolkit, molecule: Molecule) -> bool:
    """Return whether the molecule keeps at least one carbon-bearing fragment."""
    for fragment in kit.chem.GetMolFrags(molecule, asMols=True):
        if any(
            atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in fragment.GetAtoms()
        ):
            return True
    return False


def metal_separated(kit: Toolkit, molecule: Molecule) -> bool:
    """Return whether a metal ended up in its own carbon-free fragment."""
    for fragment in kit.chem.GetMolFrags(molecule, asMols=True):
        atoms = list(fragment.GetAtoms())
        if not any(atom.GetSymbol() in METAL_ELEMENTS for atom in atoms):
            continue
        if not any(atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in atoms):
            return True
    return False
