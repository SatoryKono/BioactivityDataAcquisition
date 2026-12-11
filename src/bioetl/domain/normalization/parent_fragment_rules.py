"""Chemical classification rules for parent-fragment resolution.

The rules work on chemical evidence, never on toolkit objects. They decide
which component may carry the activity, which component is a proven
spectator, and what reason belongs to a retained fragment. A rule never
selects the active component by size.
"""

from __future__ import annotations

from itertools import combinations

from bioetl.domain.normalization.parent_fragment_contract import FragmentEvidence
from bioetl.domain.types.parent_fragments import FragmentCategory, RemovalPolicy

__all__ = [
    "api_candidate_indices",
    "charge_confirmed_index",
    "confirmed_counterion_indices",
    "plausible_charges",
    "removable_indices",
    "retained_reason",
]


def api_candidate_indices(
    evidence: tuple[FragmentEvidence, ...],
) -> tuple[int, ...]:
    """Return the indices of the components that may carry the activity.

    An unknown component may be an active structure. An unreviewed entry may
    also be one, because its role was never proven: it is neither removed nor
    excluded. A protected entry and a declared counterion candidate never
    carry the active structure.
    """
    return tuple(
        index for index, item in enumerate(evidence) if _is_api_candidate(item)
    )


def removable_indices(
    evidence: tuple[FragmentEvidence, ...], api_index: int
) -> frozenset[int]:
    """Return the indices of the fragments that may leave the structure."""
    spectators = {
        index for index, item in enumerate(evidence) if _is_neutral_spectator(item)
    }
    return frozenset(spectators | confirmed_counterion_indices(evidence, api_index))


def confirmed_counterion_indices(
    evidence: tuple[FragmentEvidence, ...], api_index: int
) -> frozenset[int]:
    """Return the indices of the counterions the active component can balance."""
    candidates = _counterion_candidates(evidence)
    if not candidates:
        return frozenset()
    charges = tuple(item.effective_charge for _, item in candidates)
    chosen = _balancing_subset(charges, plausible_charges(evidence[api_index]))
    return frozenset(candidates[position][0] for position in chosen)


def plausible_charges(api: FragmentEvidence) -> frozenset[int]:
    """Return the charges the active component can carry.

    The written charge is always plausible. Every protonatable center adds
    one positive charge and every acidic center adds one negative charge, so
    a salt written with a neutral counterion or a neutral base is still
    recognized, and a dihydrochloride needs a base with two protonatable
    centers.
    """
    charges = {api.formal_charge}
    charges.update(
        api.formal_charge + delta for delta in range(1, api.cation_sites + 1)
    )
    charges.update(api.formal_charge - delta for delta in range(1, api.anion_sites + 1))
    return frozenset(charges)


def charge_confirmed_index(
    evidence: tuple[FragmentEvidence, ...],
) -> int | None:
    """Return the index of the component the charges identify."""
    cations = _cation_indices(evidence)
    anions = _anion_indices(evidence)
    if len(cations) == 1 and len(anions) == len(evidence) - 1:
        return _organic_index(cations[0], evidence)
    if len(anions) == 1 and len(cations) == len(evidence) - 1:
        return _organic_index(anions[0], evidence)
    return None


def retained_reason(item: FragmentEvidence) -> str:
    """Return the reason a component stayed in the structure."""
    if item.category is None:
        return "unknown_fragment_retained"
    return _dictionary_reason(item)


def _is_api_candidate(item: FragmentEvidence) -> bool:
    """Return whether a component may be the active structure."""
    if item.category is None:
        return True
    return item.category is FragmentCategory.UNREVIEWED_SALTS


def _is_neutral_spectator(item: FragmentEvidence) -> bool:
    """Return whether a component is a removable water or solvent."""
    if not _is_removable_form(item):
        return False
    return item.category in (FragmentCategory.WATER, FragmentCategory.SOLVENTS)


def _is_counterion_candidate(item: FragmentEvidence) -> bool:
    """Return whether a component is a removable counterion candidate."""
    if not _is_removable_form(item):
        return False
    return item.category is FragmentCategory.PHARMACEUTICAL_SALTS


def _is_removable_form(item: FragmentEvidence) -> bool:
    """Return whether the whitelist authorizes a removal of this component.

    A removal needs the exact allowed form of the entry and a policy that
    still asks for a role proof. A charge variant of a known form is not the
    known form, so it stays in the structure.
    """
    if not item.form_verified:
        return False
    return item.removal_policy is RemovalPolicy.REQUIRES_ROLE_PROOF


def _counterion_candidates(
    evidence: tuple[FragmentEvidence, ...],
) -> list[tuple[int, FragmentEvidence]]:
    """Return the counterion candidates with their component indices."""
    return [
        (index, item)
        for index, item in enumerate(evidence)
        if _is_counterion_candidate(item)
    ]


def _balancing_subset(
    charges: tuple[int, ...], plausible: frozenset[int]
) -> tuple[int, ...]:
    """Return the largest counterion subset the active component can balance."""
    for size in range(len(charges), 0, -1):
        subset = _first_balancing_subset(charges, size, plausible)
        if subset is not None:
            return subset
    return ()


def _first_balancing_subset(
    charges: tuple[int, ...], size: int, plausible: frozenset[int]
) -> tuple[int, ...] | None:
    """Return the first subset of the given size that balances the charges."""
    for subset in combinations(range(len(charges)), size):
        if -sum(charges[position] for position in subset) in plausible:
            return subset
    return None


def _cation_indices(evidence: tuple[FragmentEvidence, ...]) -> list[int]:
    """Return the indices of the components that can carry a positive charge."""
    return [index for index, item in enumerate(evidence) if _is_cation(item)]


def _anion_indices(evidence: tuple[FragmentEvidence, ...]) -> list[int]:
    """Return the indices of the components that can carry a negative charge."""
    return [index for index, item in enumerate(evidence) if _is_anion(item)]


def _is_cation(item: FragmentEvidence) -> bool:
    """Return whether a component carries the positive charge of a salt."""
    if item.formal_charge > 0:
        return True
    return item.formal_charge == 0 and item.cation_sites > 0


def _is_anion(item: FragmentEvidence) -> bool:
    """Return whether a component carries the negative charge of a salt."""
    if item.formal_charge < 0:
        return True
    return item.formal_charge == 0 and item.anion_sites > 0


def _organic_index(index: int, evidence: tuple[FragmentEvidence, ...]) -> int | None:
    """Return the index only when the component carries an organic skeleton."""
    if evidence[index].carbon_atoms == 0:
        return None
    return index


def _dictionary_reason(item: FragmentEvidence) -> str:
    """Return the reason a dictionary entry stayed in the structure."""
    if not item.form_verified:
        return "dictionary_form_charge_mismatch_retained"
    return _policy_reason(item)


def _policy_reason(item: FragmentEvidence) -> str:
    """Return the reason a matched dictionary entry stayed in the structure."""
    if item.category is FragmentCategory.WATER:
        return "water_retained_without_api_candidate"
    if item.category is FragmentCategory.SOLVENTS:
        return "solvent_retained_without_api_candidate"
    if item.category is FragmentCategory.RETAINED_COUNTERIONS:
        return "protected_fragment_retained_by_policy"
    if item.category is FragmentCategory.UNREVIEWED_SALTS:
        return "unreviewed_fragment_retained_by_policy"
    return "counterion_retained_without_charge_confirmation"
