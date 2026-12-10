"""RDKit molecule parsing and stereochemistry validation for the adapter."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from bioetl.domain.normalization.chemical_standardization_contract import (
    StereochemistryStatus,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType


# Neighboring double bonds can conceal stereochemistry absent from perception.
# A terminal neutral oxo group cannot supply distinct axial substituents.
POTENTIAL_CUMULENE_STEREO = "[!$([#8;D1;H0;+0])]=*=[!$([#8;D1;H0;+0])]"


class _Atom(Protocol):
    def GetChiralTag(self) -> object: ...

    def GetAtomicNum(self) -> int: ...

    def SetAtomMapNum(self, atom_map: int) -> None: ...

    def InvertChirality(self) -> object: ...


class _Bond(Protocol):
    def GetStereo(self) -> object: ...


class _StereoGroup(Protocol):
    def GetGroupType(self) -> object: ...


class Molecule(Protocol):
    def GetAtoms(self) -> Iterable[_Atom]: ...

    def GetBonds(self) -> Iterable[_Bond]: ...

    def HasSubstructMatch(self, query: Molecule) -> bool: ...

    def GetStereoGroups(self) -> Iterable[_StereoGroup]: ...

    def GetNumAtoms(self) -> int: ...

    def GetNumBonds(self) -> int: ...


class StereoInfo(Protocol):
    @property
    def type(self) -> object: ...

    @property
    def specified(self) -> object: ...

    @property
    def controllingAtoms(self) -> Sequence[int]: ...


@dataclass(frozen=True, slots=True)
class Toolkit:
    chem: ModuleType
    enumeration: ModuleType
    geometry: ModuleType
    version: str
    cumulene_query: Molecule

    def uses_legacy_perception(self) -> bool:
        return bool(self.chem.GetUseLegacyStereoPerception())


class RejectedCalculation(ValueError):
    def __init__(
        self,
        reason: str,
        *,
        status: StereochemistryStatus = StereochemistryStatus.INVALID_SMILES,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


def parse(kit: Toolkit, smiles: str) -> Molecule:
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = False
    params.removeHs = False
    molecule: Molecule | None = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise RejectedCalculation("smiles_parse_failed")
    # Atom maps are annotations and must not break molecular symmetry.
    for atom in molecule.GetAtoms():
        atom.SetAtomMapNum(0)
    kit.chem.SanitizeMol(molecule)
    kit.chem.SetBondStereoFromDirections(molecule)
    if not any(atom.GetAtomicNum() == 1 for atom in molecule.GetAtoms()):
        return molecule

    hydrogen = kit.chem.RemoveHsParameters()
    hydrogen.removeIsotopes = False
    hydrogen.removeHydrides = False
    normalized: Molecule = kit.chem.RemoveHs(molecule, hydrogen, sanitize=True)
    return normalized


def isomeric_key(kit: Toolkit, molecule: Molecule) -> str:
    key: str = kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
    return key


def tetrahedral_tags(kit: Toolkit) -> tuple[object, object]:
    tags = kit.chem.ChiralType
    return tags.CHI_TETRAHEDRAL_CW, tags.CHI_TETRAHEDRAL_CCW


def _check_declared_stereo(kit: Toolkit, molecule: Molecule) -> int:
    tetrahedral = tetrahedral_tags(kit)
    allowed_tags = (*tetrahedral, kit.chem.ChiralType.CHI_UNSPECIFIED)
    tags = tuple(atom.GetChiralTag() for atom in molecule.GetAtoms())
    if any(tag not in allowed_tags for tag in tags):
        raise RejectedCalculation("unsupported_stereochemistry")
    bond = kit.chem.BondStereo
    allowed_bond_stereo = (
        bond.STEREONONE,
        bond.STEREOANY,
        bond.STEREOZ,
        bond.STEREOE,
        bond.STEREOCIS,
        bond.STEREOTRANS,
    )
    if any(item.GetStereo() not in allowed_bond_stereo for item in molecule.GetBonds()):
        raise RejectedCalculation("unsupported_stereochemistry")
    if any(item.GetStereo() == bond.STEREOANY for item in molecule.GetBonds()):
        raise RejectedCalculation("ambiguous_stereochemistry")
    return sum(tag in tetrahedral for tag in tags)


def stereo_info(kit: Toolkit, molecule: Molecule) -> tuple[StereoInfo, ...]:
    kind = kit.chem.StereoType
    status = kit.chem.StereoSpecified
    declared = _check_declared_stereo(kit, molecule)
    entries: tuple[StereoInfo, ...] = tuple(
        kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    )
    if any(
        entry.type not in (kind.Atom_Tetrahedral, kind.Bond_Double) for entry in entries
    ):
        raise RejectedCalculation("unsupported_stereochemistry")
    if any(entry.specified == status.Unknown for entry in entries):
        raise RejectedCalculation("ambiguous_stereochemistry")
    specified_atoms = sum(
        entry.type == kind.Atom_Tetrahedral and entry.specified == status.Specified
        for entry in entries
    )
    if declared != specified_atoms:
        raise RejectedCalculation("ambiguous_stereochemistry")
    return entries


def check_source_structure(kit: Toolkit, molecule: Molecule) -> None:
    if len(kit.chem.GetMolFrags(molecule)) != 1:
        raise RejectedCalculation("multicomponent_input")
    absolute = kit.chem.StereoGroupType.STEREO_ABSOLUTE
    if any(group.GetGroupType() != absolute for group in molecule.GetStereoGroups()):
        raise RejectedCalculation("unsupported_enhanced_stereo")
    if any(atom.GetAtomicNum() == 0 for atom in molecule.GetAtoms()):
        raise RejectedCalculation("unsupported_query_structure")
    if molecule.HasSubstructMatch(kit.cumulene_query):
        raise RejectedCalculation("unsupported_stereochemistry")


def _tie_in_ligands(
    entry: StereoInfo, ranks: Sequence[int], *, tetrahedral: bool, no_atom: int
) -> bool:
    groups = (
        (entry.controllingAtoms,)
        if tetrahedral
        else (entry.controllingAtoms[:2], entry.controllingAtoms[2:])
    )
    for group in groups:
        values = [ranks[index] for index in group if index != no_atom]
        if len(values) != len(set(values)):
            return True
    return False


def check_legacy_dependence(
    kit: Toolkit, molecule: Molecule, entries: tuple[StereoInfo, ...]
) -> None:
    if not any(
        entry.specified == kit.chem.StereoSpecified.Unspecified for entry in entries
    ):
        return
    ranks: tuple[int, ...] = tuple(
        kit.chem.CanonicalRankAtoms(molecule, breakTies=False, includeChirality=False)
    )
    atom_stereo = kit.chem.StereoType.Atom_Tetrahedral
    if any(
        _tie_in_ligands(
            entry,
            ranks,
            tetrahedral=entry.type == atom_stereo,
            no_atom=kit.chem.Atom.NOATOM,
        )
        for entry in entries
    ):
        raise RejectedCalculation("legacy_dependent_stereo")


def configuration_signature(
    entries: Iterable[StereoInfo],
) -> tuple[tuple[str, str, int], ...]:
    counts = Counter((str(entry.type), str(entry.specified)) for entry in entries)
    return tuple(
        sorted((kind, status, count) for (kind, status), count in counts.items())
    )
