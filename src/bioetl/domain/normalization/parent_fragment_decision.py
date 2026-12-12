"""Pure decision logic for parent-fragment resolution.

The decision works on chemical evidence, never on toolkit objects. It keeps
every fragment whose spectator role could not be proven, it never publishes
an empty parent and it never selects the active component by size. A fragment
leaves the structure only when the whitelist names it and the charges of the
active component confirm the spectator role.
"""

from __future__ import annotations

from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentDisposition,
    FragmentEvidence,
    ParentFragment,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import ParentFragmentResult
from bioetl.domain.normalization.parent_fragment_rules import (
    api_candidate_indices,
    charge_confirmed_index,
    removable_indices,
    retained_reason,
)
from bioetl.domain.types.parent_fragments import FragmentCategory

__all__ = ["resolve_fragment_evidence"]


def resolve_fragment_evidence(
    evidence: tuple[FragmentEvidence, ...],
    *,
    source_smiles: str,
    policy_version: str,
    dictionary_version: str | None = None,
) -> ParentFragmentResult:
    """Resolve the fragments of one source structure.

    Args:
        evidence: Chemical evidence for every component of the structure.
        source_smiles: The source structure, kept verbatim.
        policy_version: The resolved fragment-extraction policy version.
        dictionary_version: The version of the whitelist that was applied.
    Returns:
        The fragment decision with an exact removal balance and a documented
        reason for every removed and every retained fragment.
    """
    if not evidence:
        return _no_component_result(source_smiles, policy_version, dictionary_version)
    if len(evidence) == 1:
        return _single_component_result(
            evidence[0], source_smiles, policy_version, dictionary_version
        )
    return _multi_component_result(
        evidence, source_smiles, policy_version, dictionary_version
    )


def _no_component_result(
    source_smiles: str, policy_version: str, dictionary_version: str | None
) -> ParentFragmentResult:
    """Report a structure that has no component at all."""
    return ParentFragmentResult(
        status=ParentFragmentStatus.MISSING_STRUCTURE,
        policy_version=policy_version,
        source_smiles=source_smiles,
        input_component_count=0,
        warnings=("no_components_detected",),
        dictionary_version=dictionary_version,
    )


def _single_component_result(
    item: FragmentEvidence,
    source_smiles: str,
    policy_version: str,
    dictionary_version: str | None,
) -> ParentFragmentResult:
    """Keep a single-component structure without splitting it."""
    fragment = _fragment(
        item, FragmentDisposition.RETAINED_API, "single_component_structure_not_split"
    )
    return ParentFragmentResult(
        status=ParentFragmentStatus.UNCHANGED,
        policy_version=policy_version,
        source_smiles=source_smiles,
        input_component_count=1,
        fragments=(fragment,),
        parent_smiles=item.smiles,
        warnings=item.dictionary_warnings,
        dictionary_version=dictionary_version,
    )


def _multi_component_result(
    evidence: tuple[FragmentEvidence, ...],
    source_smiles: str,
    policy_version: str,
    dictionary_version: str | None,
) -> ParentFragmentResult:
    """Resolve a structure that has more than one component."""
    candidates = api_candidate_indices(evidence)
    if len(candidates) > 1:
        return _preserved_result(
            evidence,
            source_smiles,
            policy_version,
            dictionary_version,
            ParentFragmentStatus.MIXTURE_PRESERVED,
            "multiple_api_candidates_preserved",
        )
    if not candidates:
        return _preserved_result(
            evidence,
            source_smiles,
            policy_version,
            dictionary_version,
            ParentFragmentStatus.AMBIGUOUS_RETAINED,
            "no_api_candidate_confirmed",
            confirmed=charge_confirmed_index(evidence),
        )
    return _resolved_result(
        evidence, candidates[0], source_smiles, policy_version, dictionary_version
    )


def _resolved_result(
    evidence: tuple[FragmentEvidence, ...],
    api_index: int,
    source_smiles: str,
    policy_version: str,
    dictionary_version: str | None,
) -> ParentFragmentResult:
    """Resolve a structure with exactly one candidate active component."""
    removed = removable_indices(evidence, api_index)
    fragments = _resolved_fragments(evidence, removed, api_index)
    retained = sum(
        fragment.multiplicity for fragment in fragments if not fragment.is_removed
    )
    status = (
        ParentFragmentStatus.RESOLVED
        if retained == 1
        else ParentFragmentStatus.AMBIGUOUS_RETAINED
    )
    parent = (
        evidence[api_index].smiles if status is ParentFragmentStatus.RESOLVED else None
    )
    return ParentFragmentResult(
        status=status,
        policy_version=policy_version,
        source_smiles=source_smiles,
        input_component_count=len(evidence),
        fragments=fragments,
        parent_smiles=parent,
        warnings=_resolved_warnings(fragments, status),
        dictionary_version=dictionary_version,
    )


def _preserved_result(
    evidence: tuple[FragmentEvidence, ...],
    source_smiles: str,
    policy_version: str,
    dictionary_version: str | None,
    status: ParentFragmentStatus,
    reason: str,
    confirmed: int | None = None,
) -> ParentFragmentResult:
    """Preserve every component of an ambiguous structure."""
    fragments = _preserved_fragments(evidence, confirmed)
    return ParentFragmentResult(
        status=status,
        policy_version=policy_version,
        source_smiles=source_smiles,
        input_component_count=len(evidence),
        fragments=fragments,
        warnings=(reason, *_fragment_warnings(fragments)),
        dictionary_version=dictionary_version,
    )


def _resolved_fragments(
    evidence: tuple[FragmentEvidence, ...],
    removed: frozenset[int],
    api_index: int,
) -> tuple[ParentFragment, ...]:
    """Build the fragment report of a resolved structure."""
    fragments = tuple(
        _fragment(item, *_disposition(index, item, removed, api_index))
        for index, item in enumerate(evidence)
    )
    return _aggregate(fragments)


def _preserved_fragments(
    evidence: tuple[FragmentEvidence, ...], confirmed: int | None
) -> tuple[ParentFragment, ...]:
    """Build the fragment report of a preserved structure."""
    fragments = tuple(
        _fragment(item, *_preserved_disposition(index, item, confirmed))
        for index, item in enumerate(evidence)
    )
    return _aggregate(fragments)


def _disposition(
    index: int,
    item: FragmentEvidence,
    removed: frozenset[int],
    api_index: int,
) -> tuple[FragmentDisposition, str]:
    """Return the disposition and the reason of one resolved component."""
    if index in removed:
        return _removed_disposition(item)
    if index == api_index:
        return FragmentDisposition.RETAINED_API, "active_component_retained"
    return FragmentDisposition.RETAINED_SPECTATOR, retained_reason(item)


def _removed_disposition(item: FragmentEvidence) -> tuple[FragmentDisposition, str]:
    """Return the disposition and the reason of a removed component."""
    if item.category is FragmentCategory.WATER:
        return FragmentDisposition.REMOVED_WATER, "water_removed_as_hydrate"
    if item.category is FragmentCategory.SOLVENTS:
        return FragmentDisposition.REMOVED_SOLVENT, "solvent_removed_as_spectator"
    return (
        FragmentDisposition.REMOVED_COUNTERION,
        "counterion_removed_after_charge_confirmation",
    )


def _preserved_disposition(
    index: int, item: FragmentEvidence, confirmed: int | None
) -> tuple[FragmentDisposition, str]:
    """Return the disposition and the reason of one preserved component."""
    if index == confirmed:
        return (
            FragmentDisposition.RETAINED_CANDIDATE,
            "charge_confirmed_candidate_retained",
        )
    if item.category is None:
        return FragmentDisposition.RETAINED_CANDIDATE, "api_candidate_preserved"
    return FragmentDisposition.RETAINED_SPECTATOR, retained_reason(item)


def _fragment(
    item: FragmentEvidence, disposition: FragmentDisposition, reason: str
) -> ParentFragment:
    """Build the fragment report of one component."""
    return ParentFragment(
        smiles=item.smiles,
        formal_charge=item.formal_charge,
        disposition=disposition,
        multiplicity=1,
        name=item.entry_name,
        role=item.role,
        reason=reason,
        warnings=item.dictionary_warnings,
    )


def _aggregate(fragments: tuple[ParentFragment, ...]) -> tuple[ParentFragment, ...]:
    """Merge identical fragments and keep their exact multiplicity."""
    grouped: dict[tuple[str, str, str], list[ParentFragment]] = {}
    for fragment in fragments:
        key = (fragment.smiles, fragment.disposition.value, fragment.name or "")
        grouped.setdefault(key, []).append(fragment)
    return tuple(_merge(items) for items in grouped.values())


def _merge(items: list[ParentFragment]) -> ParentFragment:
    """Merge identical fragments into one report with its multiplicity."""
    warnings = tuple(sorted({warning for item in items for warning in item.warnings}))
    first = items[0]
    return ParentFragment(
        smiles=first.smiles,
        formal_charge=first.formal_charge,
        disposition=first.disposition,
        multiplicity=len(items),
        name=first.name,
        role=first.role,
        reason=first.reason,
        warnings=warnings,
    )


def _resolved_warnings(
    fragments: tuple[ParentFragment, ...], status: ParentFragmentStatus
) -> tuple[str, ...]:
    """Return the warnings of a resolved decision."""
    warnings = set(_fragment_warnings(fragments))
    if status is ParentFragmentStatus.AMBIGUOUS_RETAINED:
        warnings.add("unproven_fragments_retained")
    return tuple(sorted(warnings))


def _fragment_warnings(fragments: tuple[ParentFragment, ...]) -> tuple[str, ...]:
    """Return the warnings carried by the reported fragments."""
    return tuple(
        sorted({warning for fragment in fragments for warning in fragment.warnings})
    )
