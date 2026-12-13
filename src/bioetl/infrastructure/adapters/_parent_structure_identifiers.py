"""Identifier serialization for parent-structure extraction (PARENT-05).

The module keeps the toolkit-facing serialization of one candidate: the
isomeric and the canonical SMILES, the specified stereo count, the enhanced
stereo groups and the InChI identifiers. It never decides anything; the
decision lives in the domain layer and never sees a toolkit object.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters._parent_structure_support import (
        Molecule,
        StructureKit,
    )

__all__ = [
    "canonical_smiles",
    "inchi_identifiers",
    "isomeric_smiles",
    "specified_stereo_count",
    "stereo_group_count",
]


def specified_stereo_count(kit: StructureKit, molecule: Molecule) -> int:
    """Count the explicitly specified stereo elements of one molecule."""
    specified = kit.chem.StereoSpecified.Specified
    entries = kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    return sum(1 for entry in entries if entry.specified == specified)


def stereo_group_count(molecule: Molecule) -> int:
    """Return the number of enhanced stereo groups of one molecule."""
    try:
        return len(tuple(molecule.GetStereoGroups()))
    except AttributeError:
        return 0


def isomeric_smiles(kit: StructureKit, molecule: Molecule) -> tuple[str, int]:
    """Serialize the isomeric structure, preserving enhanced stereo groups."""
    writer = getattr(kit.chem, "MolToCXSmiles", None)
    groups = stereo_group_count(molecule)
    if writer is not None and groups:
        return (
            str(writer(molecule, canonical=True, isomericSmiles=True)),
            groups,
        )
    return (
        str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)),
        groups,
    )


def canonical_smiles(kit: StructureKit, molecule: Molecule) -> str:
    """Serialize the canonical structure without stereochemistry."""
    return str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=False))


def inchi_identifiers(
    kit: StructureKit, molecule: Molecule
) -> tuple[str | None, str | None, tuple[str, ...]]:
    """Serialize InChI identifiers without ever inventing a false key."""
    if kit.inchi is None:
        return None, None, ("inchi_unavailable",)
    try:
        inchi = kit.inchi.MolToInchi(molecule)
    except (RuntimeError, ValueError, OverflowError):
        return None, None, ("inchi_generation_failed",)
    if not inchi:
        return None, None, ("inchi_generation_failed",)
    try:
        key = kit.inchi.InchiToInchiKey(inchi)
    except (RuntimeError, ValueError, OverflowError):
        return inchi, None, ("inchikey_generation_failed",)
    if not key:
        return inchi, None, ("inchikey_generation_failed",)
    return inchi, key, ()
