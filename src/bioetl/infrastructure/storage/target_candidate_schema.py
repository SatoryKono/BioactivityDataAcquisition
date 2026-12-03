"""Schema preparation for target classification migrations."""

from __future__ import annotations

import pyarrow as pa

from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)


def _migrated_candidate_schema(
    old_schema: pa.Schema,
    names: set[str],
    columns: tuple[str, ...],
    source_profile: str,
) -> pa.Schema:
    """Require the exact V31/V32 source fields before adding V33 fields."""
    source_contract = "3.1.0" if source_profile == "V31" else "3.2.0"
    source_columns = set(classification_fields(source_contract))
    if names.intersection(columns) != source_columns:
        raise ValueError("source classification schema does not match source profile")
    return pa.schema(
        [
            *old_schema,
            *(pa.field(name, pa.string()) for name in columns if name not in names),
        ]
    )
