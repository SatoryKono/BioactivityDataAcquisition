"""Keep Delta hive partition directories within filesystem component limits."""

from __future__ import annotations

from urllib.parse import quote

import pyarrow as pa

# Windows rejects a single path component longer than 255 characters with
# OSError 123. ``\\?\`` raises the total-path limit and leaves this cap intact.
HIVE_PARTITION_COMPONENT_MAX = 255
HIVE_DEFAULT_PARTITION = "__HIVE_DEFAULT_PARTITION__"
# Organism names are unbounded. A later Silver batch can overflow even when the
# first batch only contains short hive directories.
UNBOUNDED_HIVE_PARTITION_COLUMNS = frozenset({"organism", "organism_scientific"})


def hive_partition_component(column: str, value: object) -> str:
    """Return the Delta hive directory name for one partition value."""
    encoded = HIVE_DEFAULT_PARTITION if value is None else quote(str(value), safe="")
    return f"{column}={encoded}"


def hive_partition_component_exceeds_limit(column: str, value: object) -> bool:
    """Return whether one hive directory name exceeds the component limit."""
    return len(hive_partition_component(column, value)) > HIVE_PARTITION_COMPONENT_MAX


def partition_columns_require_unpartitioned_write(
    partition_cols: list[str] | None,
    data: pa.Table,
) -> bool:
    """Return whether hive directories for this write would be unsafe."""
    if not partition_cols:
        return False
    if any(column in UNBOUNDED_HIVE_PARTITION_COLUMNS for column in partition_cols):
        return True
    for column in partition_cols:
        if column not in data.column_names:
            continue
        for value in data.column(column).unique().to_pylist():
            if hive_partition_component_exceeds_limit(column, value):
                return True
    return False


def filesystem_safe_partition_cols(
    partition_cols: list[str] | None,
    data: pa.Table,
) -> list[str] | None:
    """Drop hive partitioning when a directory name would exceed 255 characters.

    Partition values stay in the table as ordinary columns. Short bounded
    partitions such as ``target_type`` keep the configured hive layout.
    """
    if not partition_cols:
        return None
    if partition_columns_require_unpartitioned_write(partition_cols, data):
        return None
    return list(partition_cols)
