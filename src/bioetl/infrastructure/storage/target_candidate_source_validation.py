"""Validate the frozen source before building a target candidate."""

from __future__ import annotations

from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v32_normalization_profile,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _assert_restored_values,
    _compare_single_row,
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import by_id
from bioetl.infrastructure.storage.target_migration_v33_validation import (
    _validate_v33_source_rows,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    compare_target_rows,
)

_Rows = list[dict[str, object]]


def _validate_frozen_v32_rows(
    silver: list[dict[str, object]],
    gold: list[dict[str, object]],
    legacy_include_fields: tuple[str, ...],
) -> None:
    """Validate the frozen V32 classification schema and row hashes."""
    if not legacy_include_fields:
        raise ValueError("explicit frozen legacy hash include-policy required")
    columns = classification_fields("3.2.0")
    fields = tuple(dict.fromkeys((*legacy_include_fields, *columns)))
    for rows in (silver, gold):
        for key, row in by_id(rows).items():
            if set(row).intersection(classification_fields("3.3.0")) != set(columns):
                raise ValueError(
                    "source classification schema does not match source profile"
                )
            _compare_single_row(
                key,
                row,
                row,
                legacy_include_fields=legacy_include_fields,
                source_fields=fields,
                source_profile=target_v32_normalization_profile(),
                classification=frozenset(columns),
                refresh_v31=True,
            )


def _verify_layer_source(
    name: str,
    source: _Rows,
    old: _Rows,
    new: _Rows,
    legacy_include_fields: tuple[str, ...],
    source_profile: str,
    contract: str,
    *,
    migrate_v33: bool,
    refresh_v31: bool,
) -> None:
    """Validate one Silver/Gold layer against its frozen source cohort."""
    if migrate_v33:
        _validate_v33_source_rows(
            name, old, new, legacy_include_fields, source_profile, contract
        )
        return
    restored = by_id(old).keys() - by_id(source).keys()
    compare_target_rows(
        source,
        new,
        legacy_include_fields,
        allowed_additions=frozenset(restored),
        refresh_v31=refresh_v31,
    )
    if not restored:
        return
    old_by_id, new_by_id = by_id(old), by_id(new)
    for key in restored:
        _assert_restored_values(
            str(key), old_by_id[key], new_by_id[key], contract=contract
        )


def _active_candidate_rows(name: str, rows: _Rows, *, migrate_v33: bool) -> _Rows:
    """Select hash-checked rows, dropping closed Gold history when migrating."""
    if migrate_v33 and name == "gold":
        return [row for row in rows if row.get("_is_current") is not False]
    return rows
