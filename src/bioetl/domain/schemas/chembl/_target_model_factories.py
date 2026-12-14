"""Expose the additive writer and Gold target builders at their existing boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
)


def candidate_decision_predicate(
    accepted: Mapping[str, Mapping[str, str | None]],
) -> Callable[[Mapping[str, object]], bool]:
    """Capture a private copy of the reference for each candidate schema."""
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )

    expected = {target: dict(projection) for target, projection in accepted.items()}

    def matches(row: Mapping[str, object]) -> bool:
        decision = expected.get(str(row.get("target_id")))
        return decision is not None and valid_effective_subclasses(
            row, accepted=decision
        )

    return matches


__all__ = [
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
    "candidate_decision_predicate",
]
