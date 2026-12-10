"""Optional RDKit implementation of the stereochemistry port."""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, Protocol

from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.types import StereoEmbeddingMode
from bioetl.infrastructure.adapters._stereochemistry_input import (
    POTENTIAL_CUMULENE_STEREO,
    RejectedCalculation,
    Toolkit,
    check_legacy_dependence,
    check_source_structure,
    configuration_signature,
    isomeric_key,
    parse,
    stereo_info,
    tetrahedral_tags,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.infrastructure.adapters._stereochemistry_input import (
        Molecule,
        StereoInfo,
    )

__all__ = ["RdkitStereochemistry"]

_CACHE_SIZE = 256
# The wheel exposes GetStereoisomerCount as an unsigned int.
_NATIVE_COUNT_BITS = 32


class _Enumerator(Protocol):
    def GetStereoisomerCount(self) -> int: ...

    def __iter__(self) -> Iterator[Molecule]: ...


@lru_cache(maxsize=1)
def _load_rdkit() -> Toolkit:
    root = import_module("rdkit.rdBase")
    version = getattr(root, "rdkitVersion", None)
    if not isinstance(version, str) or not version.strip():
        raise ImportError("RDKit version unavailable")
    chem = import_module("rdkit.Chem")
    cumulene_query = chem.MolFromSmarts(POTENTIAL_CUMULENE_STEREO)
    if cumulene_query is None:
        raise ImportError("RDKit cumulene guard unavailable")
    return Toolkit(
        chem=chem,
        enumeration=import_module("rdkit.Chem.rdEnumerateStereoisomers"),
        geometry=import_module("rdkit.Chem.rdDistGeom"),
        version=version,
        cumulene_query=cumulene_query,
    )


def _bounded_enumerator(
    kit: Toolkit,
    molecule: Molecule,
    entries: tuple[StereoInfo, ...],
    policy: StereoPolicy,
) -> _Enumerator:
    unassigned = sum(
        entry.specified == kit.chem.StereoSpecified.Unspecified for entry in entries
    )
    if unassigned >= _NATIVE_COUNT_BITS:
        raise RejectedCalculation(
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
        raise RejectedCalculation("enumeration_inconclusive")
    if bound > policy.max_isomers_limit:
        raise RejectedCalculation(
            "enumeration_upper_bound", status=StereochemistryStatus.LIMIT_EXCEEDED
        )
    return enumerator


def _must_embed(molecule: Molecule, policy: StereoPolicy) -> bool:
    """Polycyclic means at least two independent cycles in the connected graph."""
    if policy.try_embedding_mode is StereoEmbeddingMode.ALWAYS:
        return True
    return (
        policy.try_embedding_mode is StereoEmbeddingMode.POLYCYCLIC
        and molecule.GetNumBonds() - molecule.GetNumAtoms() + 1 >= 2
    )


def _confirm_embedding(kit: Toolkit, molecule: Molecule, seed: int) -> None:
    params = kit.geometry.ETKDGv3()
    params.randomSeed = seed
    params.numThreads = 1
    try:
        conformer = kit.geometry.EmbedMolecule(kit.chem.AddHs(molecule), params)
    except (RuntimeError, ValueError) as error:
        raise RejectedCalculation("embedding_inconclusive") from error
    if conformer < 0:
        raise RejectedCalculation("embedding_inconclusive")


def _mirror_key(kit: Toolkit, molecule: Molecule) -> str:
    mirrored: Molecule = kit.chem.Mol(molecule)
    tetrahedral = tetrahedral_tags(kit)
    for atom in mirrored.GetAtoms():
        if atom.GetChiralTag() in tetrahedral:
            atom.InvertChirality()
    return isomeric_key(kit, mirrored)


def _collect_isomers(
    kit: Toolkit,
    molecule: Molecule,
    enumerator: _Enumerator,
    policy: StereoPolicy,
) -> dict[str, Molecule]:
    isomers: dict[str, Molecule] = {}
    for index, isomer in enumerate(enumerator, start=1):
        if index > policy.max_isomers_limit:
            raise RejectedCalculation(
                "enumeration_limit", status=StereochemistryStatus.LIMIT_EXCEEDED
            )
        if any(
            entry.specified != kit.chem.StereoSpecified.Specified
            for entry in stereo_info(kit, isomer)
        ):
            raise RejectedCalculation("enumeration_inconclusive")
        isomers[isomeric_key(kit, isomer)] = isomer
    if not isomers:
        raise RejectedCalculation("enumeration_inconclusive")
    if _must_embed(molecule, policy):
        for key in sorted(isomers):
            _confirm_embedding(kit, isomers[key], policy.random_seed)
    return isomers


def _count_mirrors(
    kit: Toolkit, isomers: dict[str, Molecule], policy: StereoPolicy
) -> EnantiomerCountResult:
    mirrors = {key: _mirror_key(kit, isomers[key]) for key in sorted(isomers)}
    if any(
        mirror in mirrors and mirrors[mirror] != key for key, mirror in mirrors.items()
    ):
        raise RejectedCalculation("mirror_inconclusive")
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
    kit: Toolkit,
    canonical: str,
    signature: tuple[tuple[str, str, int], ...],
    policy: StereoPolicy,
    legacy_perception: bool,
) -> EnantiomerCountResult:
    molecule = parse(kit, canonical)
    entries = stereo_info(kit, molecule)
    if configuration_signature(entries) != signature:
        raise RejectedCalculation("isomeric_key_inconclusive")
    enumerator = _bounded_enumerator(kit, molecule, entries, policy)
    result = _count_mirrors(
        kit, _collect_isomers(kit, molecule, enumerator, policy), policy
    )
    if kit.uses_legacy_perception() != legacy_perception:
        raise RejectedCalculation("stereo_perception_changed")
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
            molecule = parse(kit, text)
            check_source_structure(kit, molecule)
            entries = stereo_info(kit, molecule)
            if legacy:
                check_legacy_dependence(kit, molecule, entries)
            result = _count_cached(
                kit,
                isomeric_key(kit, molecule),
                configuration_signature(entries),
                policy,
                legacy,
            )
            if kit.uses_legacy_perception() != legacy:
                raise RejectedCalculation("stereo_perception_changed")
            return result
        except RejectedCalculation as error:
            return _unavailable(policy, error.status, error.reason)
        except (RuntimeError, ValueError, OverflowError):
            return _unavailable(
                policy,
                StereochemistryStatus.INVALID_SMILES,
                "toolkit_calculation_error",
            )
