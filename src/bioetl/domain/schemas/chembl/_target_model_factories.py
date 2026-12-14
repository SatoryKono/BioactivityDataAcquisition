"""Expose the additive writer and Gold target builders at their existing boundary."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    _check_target_rows,
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
)


def build_candidate_decision_model(
    base: type[pa.DataFrameModel],
    accepted: Mapping[str, Mapping[str, str | None]],
) -> type[pa.DataFrameModel]:
    """Bind an isolated V37 Silver or Gold schema to a reference replay."""
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )

    expected = {target: dict(projection) for target, projection in accepted.items()}

    def matches(row: Mapping[str, object]) -> bool:
        decision = expected.get(str(row.get("target_id")))
        return decision is not None and valid_effective_subclasses(
            row, accepted=decision
        )

    @pa.dataframe_check
    def candidate_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        return _check_target_rows(frame, matches)

    return type(
        f"{base.__name__}Candidate",
        (base,),
        {"__module__": __name__, "candidate_decision": candidate_decision},
    )


__all__ = [
    "build_candidate_decision_model",
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
]
