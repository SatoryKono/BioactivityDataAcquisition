"""Optional RDKit implementation of parent-structure extraction (PARENT-05).

The adapter chains the confirmed stages: normalization, fragment resolution
with the pinned whitelist, a managed Uncharger and identifier serialization.
It never tautomerizes, it never resets isotopes, and it keeps the permanent
charge of quaternary ammonium and N-substituted pyridinium centers.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, Any

from bioetl.domain.normalization.parent_fragment_contract import (
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import ParentFragmentResult
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
    ParentNormalizationStatus,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
)
from bioetl.domain.normalization.parent_structure_decision import (
    EXTRACTION_AUDIT_SOURCE,
    NeutralizedParent,
    assemble_parent_structure,
    only_protected_company,
    single_unambiguous_candidate,
)
from bioetl.infrastructure.adapters.parent_fragment_resolution import (
    RdkitParentFragmentResolution,
)
from bioetl.infrastructure.adapters.parent_normalization import (
    RdkitParentNormalization,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["RdkitParentStructure"]


@dataclass(frozen=True, slots=True)
class _StructureKit:
    """The lazily imported RDKit modules the extraction needs."""

    chem: Any
    standardize: Any
    inchi: Any | None
    version: str


class _RejectedParent(ValueError):
    """A parent candidate the toolkit refused to serialize."""


@lru_cache(maxsize=1)
def _load_kit() -> _StructureKit:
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
    return _StructureKit(
        chem=chem, standardize=standardize, inchi=inchi, version=version
    )


def _parse(kit: _StructureKit, smiles: str) -> Any:
    """Parse one SMILES with an explicit result and full sanitization."""
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = True
    params.removeHs = True
    molecule = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise _RejectedParent("parent_parse_failed")
    return molecule


def _specified_stereo(kit: _StructureKit, molecule: Any) -> int:
    """Count the explicitly specified stereo elements of one molecule."""
    specified = kit.chem.StereoSpecified.Specified
    entries = kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    return sum(1 for entry in entries if entry.specified == specified)


def _permanent_charges(molecule: Any) -> dict[int, int]:
    """Snapshot the charges no neutralization may remove.

    A quaternary ammonium or N-substituted pyridinium nitrogen carries its
    positive charge without a removable hydrogen; the Uncharger must keep it.
    """
    snapshot: dict[int, int] = {}
    for index, atom in enumerate(molecule.GetAtoms()):
        if atom.GetAtomicNum() != 7:
            continue
        if atom.GetFormalCharge() == 0:
            continue
        if atom.GetTotalNumHs() == 0:
            snapshot[index] = atom.GetFormalCharge()
    return snapshot


def _neutralize(kit: _StructureKit, smiles: str) -> NeutralizedParent:
    """Neutralize one parent candidate without losing protected chemistry."""
    molecule = _parse(kit, smiles)
    before = _specified_stereo(kit, molecule)
    groups_before = _stereo_group_count(molecule)
    permanent = _permanent_charges(molecule)
    uncharged = kit.standardize.Uncharger().uncharge(molecule)
    if _specified_stereo(kit, uncharged) < before:
        return _unneutralized(smiles, "stereo_lost_during_neutralization")
    for index, charge in permanent.items():
        if uncharged.GetAtomWithIdx(index).GetFormalCharge() != charge:
            return _unneutralized(smiles, "permanent_charge_protected")
    isomeric, groups = _isomeric_smiles(kit, uncharged)
    if groups != groups_before or not _round_trip_preserved(
        kit, isomeric, specified=before, groups=groups_before
    ):
        return _unneutralized(smiles, "stereo_lost_during_neutralization")
    canonical = str(
        kit.chem.MolToSmiles(uncharged, canonical=True, isomericSmiles=False)
    )
    neutralized = isomeric != smiles
    inchi, inchi_key, warnings = _identifiers(kit, uncharged)
    return NeutralizedParent(
        isomeric_smiles=isomeric,
        canonical_smiles=canonical,
        inchi=inchi,
        inchi_key=inchi_key,
        was_neutralized=neutralized,
        warnings=warnings,
    )


def _unneutralized(smiles: str, reason: str) -> NeutralizedParent:
    """Keep the candidate structure when neutralization would lose chemistry."""
    return NeutralizedParent(
        isomeric_smiles=smiles,
        canonical_smiles=smiles,
        was_neutralized=False,
        warnings=(reason,),
    )


def _stereo_group_count(molecule: Any) -> int:
    """Return the number of enhanced stereo groups of one molecule."""
    try:
        return len(tuple(molecule.GetStereoGroups()))
    except AttributeError:
        return 0


def _isomeric_smiles(kit: _StructureKit, molecule: Any) -> tuple[str, int]:
    """Serialize the isomeric structure, preserving enhanced stereo groups."""
    writer = getattr(kit.chem, "MolToCXSmiles", None)
    groups = _stereo_group_count(molecule)
    if writer is not None and groups:
        return (
            str(writer(molecule, canonical=True, isomericSmiles=True)),
            groups,
        )
    return (
        str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)),
        groups,
    )


def _round_trip_preserved(
    kit: _StructureKit, isomeric: str, *, specified: int, groups: int
) -> bool:
    """Return whether the serialized structure keeps its stereochemistry."""
    try:
        molecule = _parse(kit, isomeric)
    except _RejectedParent:
        return False
    if _stereo_group_count(molecule) != groups:
        return False
    return _specified_stereo(kit, molecule) >= specified


def _identifiers(
    kit: _StructureKit, molecule: Any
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


class RdkitParentStructure:
    """Extract a confirmed parent without losing unverified fragments."""

    def __init__(self, catalog: ParentFragmentCatalog) -> None:
        """Store the pinned whitelist that authorizes fragment removal."""
        self._catalog = catalog
        self._normalization = RdkitParentNormalization()
        self._fragments = RdkitParentFragmentResolution(catalog)

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Extract the parent structure for one source structure."""
        text = smiles.strip() if isinstance(smiles, str) else ""
        if not text:
            return _refused(
                policy, ParentStructureStatus.MISSING_STRUCTURE, "missing_structure"
            )
        if not policy.enabled:
            return ParentStructureResult(
                status=ParentStructureStatus.UNCHANGED,
                policy_version=policy.policy_version,
                warnings=("parent_extraction_disabled",),
            )
        try:
            kit = _load_kit()
        except (ImportError, OSError):
            return _refused(
                policy,
                ParentStructureStatus.TOOLKIT_UNAVAILABLE,
                "toolkit_unavailable",
            )
        try:
            return self._extract(kit, text, policy)
        except _RejectedParent as error:
            return ParentStructureResult(
                status=ParentStructureStatus.INVALID_IDENTIFIER,
                policy_version=policy.policy_version,
                warnings=(str(error),),
                dictionary_version=self._catalog.version,
                audit_source=EXTRACTION_AUDIT_SOURCE,
            )
        except (RuntimeError, ValueError, OverflowError) as error:
            return _refused(
                policy,
                ParentStructureStatus.INVALID_SMILES,
                f"toolkit_calculation_error:{type(error).__name__}",
            )

    def _extract(
        self,
        kit: _StructureKit,
        text: str,
        policy: ParentStructurePolicy,
    ) -> ParentStructureResult:
        """Normalize, resolve, neutralize and assemble one parent decision."""
        normalized = self._normalization.normalize(text, policy=policy)
        if normalized.status is ParentNormalizationStatus.TOOLKIT_UNAVAILABLE:
            return _from_normalization(normalized, policy)
        if normalized.status in (
            ParentNormalizationStatus.INVALID_SMILES,
            ParentNormalizationStatus.MISSING_STRUCTURE,
        ):
            return _from_normalization(normalized, policy)
        resolved = self._fragments.resolve_fragments(
            normalized.normalized_smiles or text, policy=policy
        )
        neutralized = self._neutralize_candidate(kit, resolved)
        return assemble_parent_structure(
            resolved,
            neutralized=neutralized,
            policy_version=policy.policy_version,
        )

    def _neutralize_candidate(
        self, kit: _StructureKit, resolved: ParentFragmentResult
    ) -> NeutralizedParent | None:
        """Neutralize the single unambiguous parent candidate, if there is one."""
        if resolved.parent_smiles is not None:
            return _neutralize(kit, resolved.parent_smiles)
        if resolved.status is not ParentFragmentStatus.AMBIGUOUS_RETAINED:
            return None
        candidate = single_unambiguous_candidate(resolved)
        if candidate is None or not only_protected_company(resolved, candidate):
            return None
        return _neutralize(kit, candidate.smiles)


def _from_normalization(
    normalized: ParentNormalizationResult,
    policy: ParentStructurePolicy,
) -> ParentStructureResult:
    """Map a refused normalization to the parent-structure vocabulary."""
    status = {
        ParentNormalizationStatus.TOOLKIT_UNAVAILABLE: (
            ParentStructureStatus.TOOLKIT_UNAVAILABLE
        ),
        ParentNormalizationStatus.INVALID_SMILES: ParentStructureStatus.INVALID_SMILES,
        ParentNormalizationStatus.MISSING_STRUCTURE: (
            ParentStructureStatus.MISSING_STRUCTURE
        ),
    }[normalized.status]
    return ParentStructureResult(
        status=status,
        policy_version=policy.policy_version,
        warnings=normalized.warnings,
        toolkit_available=normalized.toolkit_available,
    )


def _refused(
    policy: ParentStructurePolicy,
    status: ParentStructureStatus,
    reason: str,
) -> ParentStructureResult:
    """Build a refusal that publishes no parent structure."""
    return ParentStructureResult(
        status=status,
        policy_version=policy.policy_version,
        warnings=(reason,),
        toolkit_available=status is not ParentStructureStatus.TOOLKIT_UNAVAILABLE,
    )
