"""Optional RDKit implementation of the stereochemistry port."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING, Protocol

from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.types import StereoEmbeddingMode

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from bioetl.domain.config.runtime import StereoPolicy

__all__ = ["RdkitStereochemistry"]

_CACHE_SIZE = 256
# The wheel exposes GetStereoisomerCount as an unsigned int.
_NATIVE_COUNT_BITS = 32


class _Atom(Protocol):
    def GetChiralTag(self) -> object: ...

    def GetAtomicNum(self) -> int: ...

    def InvertChirality(self) -> object: ...


class _Bond(Protocol):
    def GetStereo(self) -> object: ...


class _StereoGroup(Protocol):
    def GetGroupType(self) -> object: ...


class _Molecule(Protocol):
    def GetAtoms(self) -> Iterable[_Atom]: ...

    def GetBonds(self) -> Iterable[_Bond]: ...

    def GetStereoGroups(self) -> Iterable[_StereoGroup]: ...

    def GetNumAtoms(self) -> int: ...

    def GetNumBonds(self) -> int: ...


class _StereoInfo(Protocol):
    @property
    def type(self) -> object: ...

    @property
    def specified(self) -> object: ...

    @property
    def controllingAtoms(self) -> Sequence[int]: ...


class _Enumerator(Protocol):
    def GetStereoisomerCount(self) -> int: ...

    def __iter__(self) -> Iterator[_Molecule]: ...


@dataclass(frozen=True, slots=True)
class _Toolkit:
    chem: ModuleType
    enumeration: ModuleType
    geometry: ModuleType
    version: str

    def uses_legacy_perception(self) -> bool:
        return bool(self.chem.GetUseLegacyStereoPerception())


class _RejectedCalculation(ValueError):
    def __init__(
        self,
        reason: str,
        *,
        status: StereochemistryStatus = StereochemistryStatus.INVALID_SMILES,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


@lru_cache(maxsize=1)
def _load_rdkit() -> _Toolkit:
    root = import_module("rdkit.rdBase")
    version = getattr(root, "rdkitVersion", None)
    if not isinstance(version, str) or not version.strip():
        raise ImportError("RDKit version unavailable")
    return _Toolkit(
        chem=import_module("rdkit.Chem"),
        enumeration=import_module("rdkit.Chem.rdEnumerateStereoisomers"),
        geometry=import_module("rdkit.Chem.rdDistGeom"),
        version=version,
    )


def _parse(kit: _Toolkit, smiles: str) -> _Molecule:
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = False
    params.removeHs = False
    molecule: _Molecule | None = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise _RejectedCalculation("smiles_parse_failed")
    kit.chem.SanitizeMol(molecule)
    kit.chem.SetBondStereoFromDirections(molecule)
    return molecule


def _isomeric_key(kit: _Toolkit, molecule: _Molecule) -> str:
    key: str = kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
    return key


def _tetrahedral_tags(kit: _Toolkit) -> tuple[object, object]:
    tags = kit.chem.ChiralType
    return tags.CHI_TETRAHEDRAL_CW, tags.CHI_TETRAHEDRAL_CCW


def _check_declared_stereo(kit: _Toolkit, molecule: _Molecule) -> int:
    tetrahedral = _tetrahedral_tags(kit)
    allowed_tags = (*tetrahedral, kit.chem.ChiralType.CHI_UNSPECIFIED)
    tags = tuple(atom.GetChiralTag() for atom in molecule.GetAtoms())
    if any(tag not in allowed_tags for tag in tags):
        raise _RejectedCalculation("unsupported_stereochemistry")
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
        raise _RejectedCalculation("unsupported_stereochemistry")
    if any(item.GetStereo() == bond.STEREOANY for item in molecule.GetBonds()):
        raise _RejectedCalculation("ambiguous_stereochemistry")
    return sum(tag in tetrahedral for tag in tags)


def _stereo_info(kit: _Toolkit, molecule: _Molecule) -> tuple[_StereoInfo, ...]:
    kind = kit.chem.StereoType
    status = kit.chem.StereoSpecified
    declared = _check_declared_stereo(kit, molecule)
    entries: tuple[_StereoInfo, ...] = tuple(
        kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    )
    if any(
        entry.type not in (kind.Atom_Tetrahedral, kind.Bond_Double) for entry in entries
    ):
        raise _RejectedCalculation("unsupported_stereochemistry")
    if any(entry.specified == status.Unknown for entry in entries):
        raise _RejectedCalculation("ambiguous_stereochemistry")
    specified_atoms = sum(
        entry.type == kind.Atom_Tetrahedral and entry.specified == status.Specified
        for entry in entries
    )
    if declared != specified_atoms:
        raise _RejectedCalculation("ambiguous_stereochemistry")
    return entries


def _check_source_structure(kit: _Toolkit, molecule: _Molecule) -> None:
    if len(kit.chem.GetMolFrags(molecule)) != 1:
        raise _RejectedCalculation("multicomponent_input")
    absolute = kit.chem.StereoGroupType.STEREO_ABSOLUTE
    if any(group.GetGroupType() != absolute for group in molecule.GetStereoGroups()):
        raise _RejectedCalculation("unsupported_enhanced_stereo")
    if any(atom.GetAtomicNum() == 0 for atom in molecule.GetAtoms()):
        raise _RejectedCalculation("unsupported_query_structure")


def _tie_in_ligands(
    entry: _StereoInfo, ranks: Sequence[int], *, tetrahedral: bool, no_atom: int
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


def _check_legacy_dependence(
    kit: _Toolkit, molecule: _Molecule, entries: tuple[_StereoInfo, ...]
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
        raise _RejectedCalculation("legacy_dependent_stereo")


def _configuration_signature(
    entries: Iterable[_StereoInfo],
) -> tuple[tuple[str, str, int], ...]:
    counts = Counter((str(entry.type), str(entry.specified)) for entry in entries)
    return tuple(
        sorted((kind, status, count) for (kind, status), count in counts.items())
    )


def _bounded_enumerator(
    kit: _Toolkit,
    molecule: _Molecule,
    entries: tuple[_StereoInfo, ...],
    policy: StereoPolicy,
) -> _Enumerator:
    unassigned = sum(
        entry.specified == kit.chem.StereoSpecified.Unspecified for entry in entries
    )
    if unassigned >= _NATIVE_COUNT_BITS:
        raise _RejectedCalculation(
            "enumeration_upper_bound", status=StereochemistryStatus.LIMIT_EXCEEDED
        )
    options = kit.enumeration.StereoEnumerationOptions(
        onlyUnassigned=True,
        unique=True,
        maxIsomers=0,
        tryEmbedding=False,
        randomSeed=policy.random_seed,
    )
    enumerator: _Enumerator = kit.enumeration.StereoisomerEnumerator(molecule, options)
    bound = enumerator.GetStereoisomerCount()
    if bound < 1:
        raise _RejectedCalculation("enumeration_inconclusive")
    if bound > policy.max_isomers_limit:
        raise _RejectedCalculation(
            "enumeration_upper_bound", status=StereochemistryStatus.LIMIT_EXCEEDED
        )
    return enumerator


def _must_embed(molecule: _Molecule, policy: StereoPolicy) -> bool:
    """Polycyclic means at least two independent cycles in the connected graph."""
    if policy.try_embedding_mode is StereoEmbeddingMode.ALWAYS:
        return True
    return (
        policy.try_embedding_mode is StereoEmbeddingMode.POLYCYCLIC
        and molecule.GetNumBonds() - molecule.GetNumAtoms() + 1 >= 2
    )


def _confirm_embedding(kit: _Toolkit, molecule: _Molecule, seed: int) -> None:
    params = kit.geometry.ETKDGv3()
    params.randomSeed = seed
    params.numThreads = 1
    try:
        conformer = kit.geometry.EmbedMolecule(kit.chem.AddHs(molecule), params)
    except (RuntimeError, ValueError) as error:
        raise _RejectedCalculation("embedding_inconclusive") from error
    if conformer < 0:
        raise _RejectedCalculation("embedding_inconclusive")


def _mirror_key(kit: _Toolkit, molecule: _Molecule) -> str:
    mirrored: _Molecule = kit.chem.Mol(molecule)
    tetrahedral = _tetrahedral_tags(kit)
    for atom in mirrored.GetAtoms():
        if atom.GetChiralTag() in tetrahedral:
            atom.InvertChirality()
    return _isomeric_key(kit, mirrored)


def _collect_isomers(
    kit: _Toolkit,
    molecule: _Molecule,
    enumerator: _Enumerator,
    policy: StereoPolicy,
) -> dict[str, _Molecule]:
    isomers: dict[str, _Molecule] = {}
    for index, isomer in enumerate(enumerator, start=1):
        if index > policy.max_isomers_limit:
            raise _RejectedCalculation(
                "enumeration_limit", status=StereochemistryStatus.LIMIT_EXCEEDED
            )
        if any(
            entry.specified != kit.chem.StereoSpecified.Specified
            for entry in _stereo_info(kit, isomer)
        ):
            raise _RejectedCalculation("enumeration_inconclusive")
        isomers[_isomeric_key(kit, isomer)] = isomer
    if not isomers:
        raise _RejectedCalculation("enumeration_inconclusive")
    if _must_embed(molecule, policy):
        for key in sorted(isomers):
            _confirm_embedding(kit, isomers[key], policy.random_seed)
    return isomers


def _count_mirrors(
    kit: _Toolkit, isomers: dict[str, _Molecule], policy: StereoPolicy
) -> EnantiomerCountResult:
    mirrors = {key: _mirror_key(kit, isomers[key]) for key in sorted(isomers)}
    if any(
        mirror in mirrors and mirrors[mirror] != key for key, mirror in mirrors.items()
    ):
        raise _RejectedCalculation("mirror_inconclusive")
    chiral = sum(key != mirror for key, mirror in mirrors.items())
    pairs = sum(key < mirror and mirror in mirrors for key, mirror in mirrors.items())
    return EnantiomerCountResult(
        status=StereochemistryStatus.COMPUTED
        if chiral
        else StereochemistryStatus.ACHIRAL,
        policy_version=policy.policy_version,
        enantiomer_pairs=pairs,
        chiral_isomers=chiral,
        achiral_isomers=len(isomers) - chiral,
    )


@lru_cache(maxsize=_CACHE_SIZE)
def _count_cached(
    kit: _Toolkit,
    canonical: str,
    signature: tuple[tuple[str, str, int], ...],
    policy: StereoPolicy,
    legacy_perception: bool,
) -> EnantiomerCountResult:
    molecule = _parse(kit, canonical)
    entries = _stereo_info(kit, molecule)
    if _configuration_signature(entries) != signature:
        raise _RejectedCalculation("isomeric_key_inconclusive")
    enumerator = _bounded_enumerator(kit, molecule, entries, policy)
    result = _count_mirrors(
        kit, _collect_isomers(kit, molecule, enumerator, policy), policy
    )
    if kit.uses_legacy_perception() != legacy_perception:
        raise _RejectedCalculation("stereo_perception_changed")
    return result


def _unavailable(
    policy: StereoPolicy, status: StereochemistryStatus, reason: str
) -> EnantiomerCountResult:
    return EnantiomerCountResult(
        status=status, policy_version=policy.policy_version, warnings=(reason,)
    )


class RdkitStereochemistry:
    """Count complete stereo sets with no mutation of process-wide RDKit settings."""

    def count_enantiomers(
        self, smiles: str | None, /, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        """Count supported stereoisomers or report a machine-readable refusal."""
        text = smiles.strip() if smiles is not None else ""
        if not text:
            return _unavailable(
                policy, StereochemistryStatus.MISSING_STRUCTURE, "missing_structure"
            )
        try:
            kit = _load_rdkit()
        except (ImportError, OSError):
            return _unavailable(
                policy, StereochemistryStatus.TOOLKIT_UNAVAILABLE, "toolkit_unavailable"
            )
        try:
            legacy = kit.uses_legacy_perception()
            molecule = _parse(kit, text)
            _check_source_structure(kit, molecule)
            entries = _stereo_info(kit, molecule)
            if legacy:
                _check_legacy_dependence(kit, molecule, entries)
            result = _count_cached(
                kit,
                _isomeric_key(kit, molecule),
                _configuration_signature(entries),
                policy,
                legacy,
            )
            if kit.uses_legacy_perception() != legacy:
                raise _RejectedCalculation("stereo_perception_changed")
            return result
        except _RejectedCalculation as error:
            return _unavailable(policy, error.status, error.reason)
        except (RuntimeError, ValueError, OverflowError):
            return _unavailable(
                policy,
                StereochemistryStatus.INVALID_SMILES,
                "toolkit_calculation_error",
            )
