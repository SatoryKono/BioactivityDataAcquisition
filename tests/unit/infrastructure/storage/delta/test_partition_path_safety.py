"""Regression tests for Windows hive partition component limits."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.infrastructure.storage.delta.partition_path_safety import (
    HIVE_PARTITION_COMPONENT_MAX,
    filesystem_safe_partition_cols,
    hive_partition_component,
)

pytestmark = pytest.mark.unit

LONG_ORGANISM = (
    "Alicyclobacillus acidocaldarius subsp. acidocaldarius "
    "(strain ATCC 27009 / DSM 446 / BCRC 14685 / JCM 5260 / KCTC 1825 / "
    "NBRC 15652 / NCIMB 11725 / NRRL B-14509 / 104-IA)"
)


def test_long_uniprot_organism_hive_component_is_268_characters() -> None:
    """The failing UniProt organism encodes to a 268-character directory name."""
    component = hive_partition_component("organism_scientific", LONG_ORGANISM)
    assert component == "organism_scientific=" + quote(LONG_ORGANISM, safe="")
    assert len(component) == 268
    assert len(component) > HIVE_PARTITION_COMPONENT_MAX


def test_organism_scientific_partition_is_dropped_before_write() -> None:
    """Unbounded organism partitions stay columns and skip hive directories."""
    table = pa.table(
        {
            "accession": ["P0A000"],
            "organism_scientific": [LONG_ORGANISM],
        }
    )
    assert filesystem_safe_partition_cols(["organism_scientific"], table) is None


def test_short_bounded_partition_keeps_hive_layout() -> None:
    """Short enum partitions keep the configured hive layout."""
    table = pa.table({"target_id": ["CHEMBL1"], "target_type": ["SINGLE PROTEIN"]})
    assert filesystem_safe_partition_cols(["target_type"], table) == ["target_type"]


def test_overlong_non_organism_partition_is_dropped() -> None:
    """Any hive component longer than 255 characters disables partitioning."""
    table = pa.table({"id": [1], "label": ["x" * 260]})
    assert filesystem_safe_partition_cols(["label"], table) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows component limit")
def test_windows_rejects_268_character_partition_directory(tmp_path: Path) -> None:
    """A 268-character hive directory fails even with the long-path prefix."""
    component = hive_partition_component("organism_scientific", LONG_ORGANISM)
    plain = tmp_path / component
    with pytest.raises(OSError, match="123|cannot|syntax|incorrect"):
        plain.mkdir()
    long_prefixed = Path("\\\\?\\" + str(plain))
    with pytest.raises(OSError, match="123|cannot|syntax|incorrect"):
        long_prefixed.mkdir()


def test_unpartitioned_write_roundtrips_long_uniprot_organism(tmp_path: Path) -> None:
    """Dropping the unsafe hive partition writes and reads the original name."""
    table = pa.table(
        {
            "accession": ["P0A000"],
            "organism_scientific": [LONG_ORGANISM],
        }
    )
    partition_cols = filesystem_safe_partition_cols(["organism_scientific"], table)
    target = tmp_path / "protein"
    kwargs: dict[str, object] = {"mode": "overwrite"}
    if partition_cols:
        kwargs["partition_by"] = partition_cols
    write_deltalake(str(target), table, **kwargs)
    restored = DeltaTable(str(target)).to_pyarrow_table()
    assert restored.column("organism_scientific").to_pylist() == [LONG_ORGANISM]
    assert DeltaTable(str(target)).metadata().partition_columns == []
    hive_dirs = [
        path.name
        for path in target.iterdir()
        if path.is_dir() and path.name != "_delta_log"
    ]
    assert hive_dirs == []
