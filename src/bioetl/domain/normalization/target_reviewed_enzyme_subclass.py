"""Match independently reviewed Enzyme labels to their reported component form."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.target_effective_subclass_v4 import (
    BaseDecision as _Decision,
)
from bioetl.domain.normalization.target_subclass_reviews import SubclassReview

type _Record = Mapping[str, object]


def _same_reported_form(review: SubclassReview, ec: _Record) -> bool:
    codes = ec.get("component_codes")
    return (
        ec.get("component_form") == review.form
        and isinstance(codes, list)
        and sorted(codes) == sorted(review.codes)
        and _reported_groups_match(review.reaction_levels, ec.get("sources"))
    )


def _reported_groups_match(
    reaction_levels: tuple[tuple[int, ...], ...], sources: object
) -> bool:
    if not isinstance(sources, list):
        return False
    groups = {levels[0] for levels in reaction_levels}
    return all(set(source["groups"]).issubset(groups) for source in sources)


def reviewed_enzyme_decision(
    review: SubclassReview, status: str, ec: _Record
) -> _Decision | None:
    """Resolve a reviewed Enzyme role or reaction on the exact component form."""
    if not review.reaction_levels:
        if status in {"unassigned", "insufficient_evidence"}:
            return _Decision(
                review.label, "role", "reviewed_component_role", review.references
            )
    elif status in {"multiple_groups", "conflicting_sources"} and _same_reported_form(
        review, ec
    ):
        return _Decision(
            review.label, "catalytic", "reviewed_component_reactions", review.references
        )
    return None
