"""Validation of frozen source rows for target V33 migrations."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from bioetl.domain.normalization.profiles.base import NormalizationProfile
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _compare_single_row,
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id as _by_id,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    scoped_target_hash as _scoped_target_hash,
)


def _verify_v33_closed_gold_history(
    original: Sequence[Mapping[str, object]],
    candidate: Sequence[Mapping[str, object]],
    legacy_include_fields: tuple[str, ...],
    source_profile: str,
) -> None:
    """Verify old Gold versions against their own frozen hash policy.

    Newly introduced columns are permitted only as nulls: historical
    classifications and provenance cannot be reconstructed from a new snapshot.
    """
    policies = {
        "V31": ("3.1.0", target_v31_normalization_profile),
        "V32": ("3.2.0", target_v32_normalization_profile),
    }
    if source_profile not in policies or not legacy_include_fields:
        raise ValueError("closed Gold history requires a frozen V31 or V32 policy")
    contract, profile_factory = policies[source_profile]
    source_columns = set(classification_fields(contract))
    added = set(classification_fields("3.3.0")) - source_columns
    fields = tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(contract)))
    )
    old, new = _by_id(original), _by_id(candidate)
    if set(old) != set(new):
        raise ValueError("closed Gold history requires unchanged cohorts")
    for key, previous in old.items():
        if previous.get("_is_current") is not False:
            continue
        _verify_closed_gold_row(
            previous, new[key], source_columns, added, fields, profile_factory
        )


def _verify_closed_gold_row(
    previous: Mapping[str, object],
    current: Mapping[str, object],
    source_columns: set[str],
    added: set[str],
    fields: tuple[str, ...],
    profile_factory: Callable[[], NormalizationProfile],
) -> None:
    """Verify a closed row before accepting its expanded projection."""
    if not source_columns.issubset(previous) or set(current) != set(previous) | added:
        raise ValueError("closed Gold history has an incomplete physical projection")
    if any(
        type(current[field]) is not type(value) or current[field] != value
        for field, value in previous.items()
    ):
        raise ValueError("closed Gold history changed an original value")
    if any(current[field] is not None for field in added):
        raise ValueError("closed Gold history gained classification provenance")
    if previous.get("content_hash") != _scoped_target_hash(
        previous, fields, profile_factory()
    ):
        raise ValueError("closed Gold history source hash verification failed")


def _require_v33_layer_policy(
    contract: str,
    source_profile: str,
    additions: Mapping[tuple[str, int | None], Mapping[str, object]],
    refresh_v31: bool,
) -> None:
    if (
        contract != "3.3.0"
        or source_profile not in {"V31", "V32"}
        or additions
        or refresh_v31
    ):
        raise ValueError("invalid V33 source validation policy")


def _validate_v33_source_rows(
    name: str,
    old: Sequence[Mapping[str, object]],
    new: Sequence[Mapping[str, object]],
    legacy_include_fields: tuple[str, ...],
    source_profile: str,
) -> dict[str, object]:
    """Verify the original cohort and frozen source hashes for V33 migration."""
    source_contract = "3.1.0" if source_profile == "V31" else "3.2.0"
    source_classification = frozenset(classification_fields(source_contract))
    all_classification = frozenset(classification_fields("3.3.0"))
    if any(
        set(row).intersection(all_classification) != source_classification
        for row in old
    ):
        raise ValueError("source classification schema does not match source profile")
    old_by_id, new_by_id = _by_id(old), _by_id(new)
    if set(old_by_id) != set(new_by_id):
        raise ValueError("candidate target IDs differ from the full canonical cohort")
    source_fields = tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(source_contract)))
    )
    if not legacy_include_fields:
        raise ValueError("explicit frozen legacy hash include-policy required")
    source_hash_profile = (
        target_v31_normalization_profile()
        if source_profile == "V31"
        else target_v32_normalization_profile()
    )
    for key, previous in old_by_id.items():
        _compare_single_row(
            key,
            previous,
            new_by_id[key],
            legacy_include_fields=legacy_include_fields,
            source_fields=source_fields,
            source_profile=source_hash_profile,
            classification=source_classification,
            refresh_v31=True,
        )
    if name == "gold":
        _verify_v33_closed_gold_history(old, new, legacy_include_fields, source_profile)
    return {"rows": len(new), "legacy_hashes_verified": len(old), "restored_rows": 0}
