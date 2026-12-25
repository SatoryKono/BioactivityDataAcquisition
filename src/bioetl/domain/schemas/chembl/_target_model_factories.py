"""Expose the additive writer and Gold target builders at their existing boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial

from bioetl.domain.schemas.validators import pa, pd


def check_target_rows(
    frame: pd.DataFrame, predicate: Callable[[Mapping[str, object]], bool]
) -> pd.Series:
    """Evaluate one row predicate and preserve the frame index."""
    records = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
    return pd.Series((predicate(row) for row in records), index=frame.index, dtype=bool)


def attach_owner_subclass_decision(
    namespace: dict[str, object],
    owner_layer: str | None,
    check_rows: Callable[
        [pd.DataFrame, Callable[[Mapping[str, object]], bool]], pd.Series
    ],
) -> None:
    """Override subclass_decision when the writer names its owner layer."""
    if owner_layer is None:
        return
    from bioetl.domain.normalization.target_subclass_decision import (
        valid_subclass_decision,
    )

    @pa.dataframe_check
    def subclass_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        return check_rows(
            frame,
            partial(valid_subclass_decision, owner_layer=owner_layer),
        )

    namespace["subclass_decision"] = subclass_decision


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
    "attach_owner_subclass_decision",
    "candidate_decision_predicate",
    "check_target_rows",
]
