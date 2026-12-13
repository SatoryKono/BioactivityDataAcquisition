"""Pure assembly of parent-structure results (PARENT-05).

The assembler works on fragment decisions and neutralization evidence, never
on toolkit objects. It maps a confirmed fragment resolution to a publishable
parent with canonical identifiers, and it keeps every ambiguous mixture null:
no stereochemistry-free SMILES is ever substituted where stereochemistry
belongs, and no identifier is ever derived for a mixture.
"""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentDisposition,
    ParentFragment,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import ParentFragmentResult
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
    RemovedFragment,
)
from bioetl.domain.types.parent_fragments import FragmentRole

#: Audit source recorded when the whitelist and the Uncharger both ran.
EXTRACTION_AUDIT_SOURCE = "fragment-catalog+uncharger"

__all__ = [
    "EXTRACTION_AUDIT_SOURCE",
    "NeutralizedParent",
    "assemble_parent_structure",
    "only_protected_company",
    "single_unambiguous_candidate",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class NeutralizedParent:
    """Neutralization and identifiers for one unambiguous parent candidate."""

    isomeric_smiles: str
    canonical_smiles: str
    inchi: str | None = None
    inchi_key: str | None = None
    was_neutralized: bool = False
    warnings: tuple[str, ...] = ()


_NON_PHARMA_DISPOSITIONS: frozenset[FragmentDisposition] = frozenset(
    {
        FragmentDisposition.RETAINED_API,
        FragmentDisposition.RETAINED_CANDIDATE,
    }
)

_REFUSED_STATUSES: frozenset[ParentFragmentStatus] = frozenset(
    {
        ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
        ParentFragmentStatus.MISSING_STRUCTURE,
        ParentFragmentStatus.INVALID_SMILES,
    }
)


def assemble_parent_structure(
    fragment: ParentFragmentResult,
    *,
    neutralized: NeutralizedParent | None,
    policy_version: str,
    extra_warnings: tuple[str, ...] = (),
) -> ParentStructureResult:
    """Assemble the parent-structure result for one fragment decision.

    Args:
        fragment: The confirmed fragment resolution of one source structure.
        neutralized: Neutralization and identifiers of the single unambiguous
            parent candidate, or null when the structure stayed ambiguous.
        policy_version: The resolved parent-extraction policy version.
        extra_warnings: Warnings of the earlier normalization stage, kept in
            the published result so a preserved structure keeps its reason.
    Returns:
        The parent-structure decision with null identifiers whenever the input
        stays ambiguous.
    """
    if fragment.status in _REFUSED_STATUSES:
        return _refused(fragment, policy_version, extra_warnings)
    if fragment.status is ParentFragmentStatus.MIXTURE_PRESERVED:
        return _preserved_mixture(fragment, policy_version, extra_warnings)
    if fragment.status is ParentFragmentStatus.AMBIGUOUS_RETAINED:
        return _preserved_or_counterion(
            fragment, neutralized, policy_version, extra_warnings
        )
    return _published_parent(fragment, neutralized, policy_version, extra_warnings)


def _refused(
    fragment: ParentFragmentResult,
    policy_version: str,
    extra_warnings: tuple[str, ...],
) -> ParentStructureResult:
    """Pass a refused fragment resolution through to the parent vocabulary."""
    return ParentStructureResult(
        status=ParentStructureStatus(fragment.status.value),
        policy_version=policy_version,
        warnings=(*extra_warnings, *fragment.warnings),
        toolkit_available=fragment.toolkit_available,
    )


def _preserved_mixture(
    fragment: ParentFragmentResult,
    policy_version: str,
    extra_warnings: tuple[str, ...],
) -> ParentStructureResult:
    """Keep a mixture without publishing any identifier."""
    return ParentStructureResult(
        status=ParentStructureStatus.MIXTURE_PRESERVED,
        policy_version=policy_version,
        warnings=(*extra_warnings, *fragment.warnings),
        dictionary_version=fragment.dictionary_version,
        audit_source=EXTRACTION_AUDIT_SOURCE,
    )


def _preserved_or_counterion(
    fragment: ParentFragmentResult,
    neutralized: NeutralizedParent | None,
    policy_version: str,
    extra_warnings: tuple[str, ...],
) -> ParentStructureResult:
    """Publish a parent only for one unambiguous API with protected company."""
    candidate = single_unambiguous_candidate(fragment)
    if (
        candidate is None
        or neutralized is None
        or not only_protected_company(fragment, candidate)
    ):
        return ParentStructureResult(
            status=ParentStructureStatus.MIXTURE_PRESERVED,
            policy_version=policy_version,
            warnings=(
                *extra_warnings,
                *fragment.warnings,
                "unproven_fragments_retained",
            ),
            dictionary_version=fragment.dictionary_version,
            audit_source=EXTRACTION_AUDIT_SOURCE,
        )
    return ParentStructureResult(
        status=ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
        policy_version=policy_version,
        parent_isomeric_smiles=neutralized.isomeric_smiles,
        parent_canonical_smiles=neutralized.canonical_smiles,
        parent_inchi=neutralized.inchi,
        parent_inchi_key=neutralized.inchi_key,
        removed_counterions=_removed(fragment, FragmentDisposition.REMOVED_COUNTERION),
        removed_solvents=_removed(fragment, FragmentDisposition.REMOVED_SOLVENT),
        removed_water_count=sum(item.multiplicity for item in fragment.removed_water),
        was_neutralized=neutralized.was_neutralized,
        warnings=(*extra_warnings, *fragment.warnings, *neutralized.warnings),
        dictionary_version=fragment.dictionary_version,
        audit_source=EXTRACTION_AUDIT_SOURCE,
    )


def single_unambiguous_candidate(
    fragment: ParentFragmentResult,
) -> ParentFragment | None:
    """Return the only unambiguous API fragment, if there is exactly one."""
    candidates = tuple(
        item
        for item in fragment.retained_fragments
        if item.disposition in _NON_PHARMA_DISPOSITIONS
    )
    if len(candidates) != 1:
        return None
    return candidates[0]


def only_protected_company(
    fragment: ParentFragmentResult, candidate: ParentFragment
) -> bool:
    """Return whether every other retained fragment is policy-protected."""
    return all(
        item is candidate or item.role is FragmentRole.PROTECTED
        for item in fragment.retained_fragments
    )


def _published_parent(
    fragment: ParentFragmentResult,
    neutralized: NeutralizedParent | None,
    policy_version: str,
    extra_warnings: tuple[str, ...],
) -> ParentStructureResult:
    """Publish the neutralized parent with its removals and exact balance."""
    if fragment.parent_smiles is None:
        raise ValueError("A publishing fragment decision requires a parent SMILES")
    if neutralized is None:
        raise ValueError("A publishing parent decision requires neutralization")
    status = (
        ParentStructureStatus.CLEANED
        if fragment.removed_count
        else ParentStructureStatus.UNCHANGED
    )
    return ParentStructureResult(
        status=status,
        policy_version=policy_version,
        parent_isomeric_smiles=neutralized.isomeric_smiles,
        parent_canonical_smiles=neutralized.canonical_smiles,
        parent_inchi=neutralized.inchi,
        parent_inchi_key=neutralized.inchi_key,
        removed_counterions=_removed(fragment, FragmentDisposition.REMOVED_COUNTERION),
        removed_solvents=_removed(fragment, FragmentDisposition.REMOVED_SOLVENT),
        removed_water_count=sum(item.multiplicity for item in fragment.removed_water),
        was_neutralized=neutralized.was_neutralized,
        warnings=(*extra_warnings, *fragment.warnings, *neutralized.warnings),
        dictionary_version=fragment.dictionary_version,
        audit_source=EXTRACTION_AUDIT_SOURCE,
    )


def _removed(
    fragment: ParentFragmentResult, disposition: FragmentDisposition
) -> tuple[RemovedFragment, ...]:
    """Map the removed fragments of one disposition to the audit record."""
    return tuple(
        RemovedFragment(
            name=item.name if item.name else item.smiles,
            multiplicity=item.multiplicity,
        )
        for item in fragment.fragments
        if item.disposition is disposition
    )
