"""Checks for the classified values and feature origins in a composite replay."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import meteorjson as orjson

from bioetl.domain.contracts.gold.composite import CompositeTargetGoldSchema

_ERR_FEATURE_ORIGINS = "composite classifier feature origins are incomplete"
_ERR_COMPLETENESS = "composite classifier completeness metadata differs"


def _feature_origins(
    business_data: Mapping[str, object], features: Sequence[str]
) -> Sequence[Mapping[str, object]]:
    origins = business_data.get("feature_origins")
    if not isinstance(origins, (list, tuple)):
        raise ValueError(_ERR_FEATURE_ORIGINS)
    if any(
        not isinstance(origin, Mapping)
        or not isinstance(origin.get("feature_id"), str)
        or type(origin.get("present")) is not bool
        for origin in origins
    ):
        raise ValueError(_ERR_FEATURE_ORIGINS)
    if not set(features).issubset(origin["feature_id"] for origin in origins):
        raise ValueError(_ERR_FEATURE_ORIGINS)
    return origins


def _absent_features(
    origins: Sequence[Mapping[str, object]], features: Sequence[str]
) -> list[str]:
    return [
        feature
        for feature in features
        if not any(
            origin["feature_id"] == feature and origin["present"] for origin in origins
        )
    ]


def _validate_classifier_completeness(
    row: Mapping[str, object],
    business_data: Mapping[str, object],
    features: Sequence[str],
) -> None:
    """Check that completeness metadata agrees with the captured feature origins."""
    origins = _feature_origins(business_data, features)
    absent = _absent_features(origins, features)
    expected_completeness = "limited" if absent else "full"
    expected_absent = orjson.dumps(absent).decode("utf-8")
    if (
        row.get("target_classification_completeness") != expected_completeness
        or row.get("target_classification_absent_features") != expected_absent
    ):
        raise ValueError(_ERR_COMPLETENESS)


def _normalize_projection_value(expected: object, field: str) -> object:
    if expected is None:
        return None
    if not isinstance(expected, str):
        raise ValueError(f"invalid classifier projection type: {field}")
    return expected.strip() or None


def _validate_classifier_projection(
    row: Mapping[str, object],
    projection: Mapping[str, object],
    fields: Sequence[str],
) -> None:
    """Compare every classifier output after the writer's scalar normalization."""
    for field in fields:
        if field not in projection or field not in row:
            raise ValueError(f"composite classifier projection is incomplete: {field}")
        expected = _normalize_projection_value(projection[field], field)
        if type(row[field]) is not type(expected) or row[field] != expected:
            raise ValueError(f"composite classifier replay differs: {field}")


def _matches_silver_columns(
    payload: Mapping[str, object], persisted: Mapping[str, object]
) -> bool:
    """Accept the sealed fields or the complete nullable padding of merged Silver."""
    if payload.keys() == persisted.keys():
        return True
    # StorageBundle validates composite/target against the base schema. Pandera
    # seeds its missing nullable columns after the writer has sealed the hash.
    nullable = {
        name
        for name, column in CompositeTargetGoldSchema.to_schema().columns.items()
        if column.nullable and not name.startswith("_") and name != "content_hash"
    }
    return persisted.keys() == payload.keys() | nullable and all(
        persisted[name] is None for name in nullable - payload.keys()
    )
