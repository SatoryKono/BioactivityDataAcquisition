"""Validate byte-preserved Delta history for target migrations."""

from __future__ import annotations

from pathlib import Path

from deltalake import DeltaTable


def _validate_refresh_history(source: Path, candidate: Path) -> None:
    """A refresh appends one Delta version and retains all original files."""
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _tree_hashes,
    )

    previous, refreshed = DeltaTable(str(source)), DeltaTable(str(candidate))
    if (
        previous.metadata().id != refreshed.metadata().id
        or refreshed.version() != previous.version() + 1
    ):
        raise ValueError(
            "V31 refresh must append one version to the existing Delta table"
        )
    if previous.schema() != refreshed.schema():
        raise ValueError("V31 refresh changed the Delta schema")
    before, after = _tree_hashes(source), _tree_hashes(candidate)
    if any(after.get(path) != digest for path, digest in before.items()):
        raise ValueError("V31 refresh changed an original Delta file")


def _validate_v33_delta_history(
    source: Path, candidate: Path, *, widen_gold_taxonomy: bool = False
) -> None:
    """Require one migration commit on a byte-preserved Delta history."""
    import pyarrow as pa

    from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _tree_hashes,
    )
    from bioetl.infrastructure.storage.target_migration_composite import (
        _check_log_references,
        _versions,
    )

    previous, migrated = DeltaTable(str(source)), DeltaTable(str(candidate))
    if (
        previous.metadata().id != migrated.metadata().id
        or migrated.version() != previous.version() + 1
    ):
        raise ValueError(
            "V33 migration must append one version to the source Delta table"
        )
    before_schema = delta_schema_to_pyarrow(previous.schema())
    after_schema = delta_schema_to_pyarrow(migrated.schema())
    if widen_gold_taxonomy:
        index = before_schema.get_field_index("taxonomy_id")
        field = before_schema.field("taxonomy_id")
        before_schema = before_schema.set(index, field.with_type(pa.float64()))
    if any(
        field.name not in after_schema.names or after_schema.field(field.name) != field
        for field in before_schema
    ):
        raise ValueError("target migration changed a source Delta field")
    before, after = _tree_hashes(source), _tree_hashes(candidate)
    if any(after.get(path) != digest for path, digest in before.items()):
        raise ValueError("V33 migration changed an original Delta file")
    versions = set(range(previous.version() + 1))
    if _versions(before) != versions or _versions(after) != versions | {
        migrated.version()
    }:
        raise ValueError("V33 Delta history is incomplete")
    _check_log_references(source, before)
    _check_log_references(candidate, after)
