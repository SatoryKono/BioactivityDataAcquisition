"""Compare isolated composite target cohorts; this is not admission validation.

The comparison neither authenticates hashes nor establishes that a cohort is
the canonical complete table. Callers must supply complete frozen snapshots.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from bioetl.domain.composite.enriched_target_features import (
    target_classification_fields_for_version,
)

_MUTABLE = frozenset(target_classification_fields_for_version("3.3.0")) | {
    "content_hash",
    "target_classification_owner",
    "target_classification_completeness",
    "target_classification_absent_features",
    "_target_classification_source_hash",
}


def _index(
    rows: Sequence[Mapping[str, object]],
) -> dict[tuple[str, object], Mapping[str, object]]:
    if not rows:
        raise ValueError("empty composite target cohort")
    versioned = any("_version" in row or "_is_current" in row for row in rows)
    indexed: dict[tuple[str, object], Mapping[str, object]] = {}
    current_ids: set[str] = set()
    for row in rows:
        identity = row.get("entity_id")
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("composite target requires a nonempty entity_id")
        version = row.get("_version") if versioned else None
        if versioned and (type(version) is not int or version < 1):
            raise ValueError("composite target version must be a positive integer")
        if versioned:
            current = row.get("_is_current")
            if type(current) is not bool:
                raise ValueError("composite target _is_current must be a boolean")
            if current:
                if identity in current_ids:
                    raise ValueError("duplicate current composite target identity")
                current_ids.add(identity)
        key = (identity, version)
        if key in indexed:
            raise ValueError("duplicate composite target identity/version")
        indexed[key] = row
    return indexed


def validate_composite_target_comparison(
    source: Sequence[Mapping[str, object]],
    candidate: Sequence[Mapping[str, object]],
) -> None:
    """Check matching row identities and preservation of non-classification values.

    Existing columns cannot disappear; new columns are limited to the V33
    classification projection and its source-hash anchor. Existing values of
    those fields and content_hash may change on current rows. For rows whose
    source _is_current is False, all original values remain unchanged and
    added fields must be null. Other values, including SCD metadata when present,
    must retain their type and value. This intentionally does not verify hash
    correctness, classification correctness, table schema, historical hash
    policy, or completeness relative to external storage.
    """
    old, new = _index(source), _index(candidate)
    if old.keys() != new.keys():
        raise ValueError("composite target cohort differs")
    for key, previous in old.items():
        current = new[key]
        if not previous.keys() <= current.keys():
            raise ValueError(f"composite target columns removed: {key}")
        if current.keys() - previous.keys() - _MUTABLE:
            raise ValueError(f"unexpected composite target columns added: {key}")
        closed = previous.get("_is_current") is False
        if closed and any(
            current[field] is not None for field in current.keys() - previous.keys()
        ):
            raise ValueError(f"closed composite target gained non-null values: {key}")
        for field, value in previous.items():
            if (closed or field not in _MUTABLE) and (
                type(value) is not type(current[field]) or value != current[field]
            ):
                raise ValueError(f"composite target value changed: {key}, {field}")


__all__ = ["validate_composite_target_comparison"]
