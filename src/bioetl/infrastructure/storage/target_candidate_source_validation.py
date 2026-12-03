"""Validate the frozen V32 source before building a target candidate."""

from __future__ import annotations

from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v32_normalization_profile,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _compare_single_row,
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import by_id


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
