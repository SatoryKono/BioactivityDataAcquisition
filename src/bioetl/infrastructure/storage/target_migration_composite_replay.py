"""Checks for the classified values and feature origins in a composite replay."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence


def _validate_classifier_completeness(
    row: Mapping[str, object],
    business_data: Mapping[str, object],
    features: Sequence[str],
) -> None:
    """Check that completeness metadata agrees with the captured feature origins."""
    origins = business_data.get("feature_origins")
    if not isinstance(origins, (list, tuple)) or any(
        not isinstance(origin, Mapping)
        or not isinstance(origin.get("feature_id"), str)
        or type(origin.get("present")) is not bool
        for origin in origins
    ):
        raise ValueError("composite classifier feature origins are incomplete")
    if not set(features).issubset(origin["feature_id"] for origin in origins):
        raise ValueError("composite classifier feature origins are incomplete")
    absent = [
        feature
        for feature in features
        if not any(
            origin["feature_id"] == feature and origin["present"] for origin in origins
        )
    ]
    if row.get("target_classification_completeness") != (
        "limited" if absent else "full"
    ) or row.get("target_classification_absent_features") != json.dumps(
        absent, separators=(",", ":")
    ):
        raise ValueError("composite classifier completeness metadata differs")


def _validate_classifier_projection(
    row: Mapping[str, object],
    projection: Mapping[str, object],
    fields: Sequence[str],
) -> None:
    """Compare every classifier output after the writer's scalar normalization."""
    for field in fields:
        if field not in projection or field not in row:
            raise ValueError(f"composite classifier projection is incomplete: {field}")
        expected = projection[field]
        if expected is not None:
            if not isinstance(expected, str):
                raise ValueError(f"invalid classifier projection type: {field}")
            expected = expected.strip() or None
        if type(row[field]) is not type(expected) or row[field] != expected:
            raise ValueError(f"composite classifier replay differs: {field}")
