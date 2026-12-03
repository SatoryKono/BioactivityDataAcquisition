"""V33 candidate layer construction from existing classification schemas."""

from types import SimpleNamespace

import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v33_normalization_profile,
)
from bioetl.infrastructure.storage.target_candidates import _write_layer
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _classify_candidate_rows,
    classification_fields,
)


@pytest.mark.parametrize("source,contract", [("V31", "3.1.0"), ("V32", "3.2.0")])
def test_v33_adds_only_new_columns_and_preserves_closed_history(
    tmp_path, source, contract
):
    old_columns = classification_fields(contract)
    columns = classification_fields("3.3.0")
    previous = dict.fromkeys(old_columns, "old")
    previous.update(target_id="CHEMBL1", content_hash="old-hash", _is_current=False)
    current = {**previous, "_is_current": True}
    silver = {**current}

    class Adapter:
        def classify_record(self, row, **kwargs):
            return SimpleNamespace(
                projection=dict.fromkeys(columns, "new"),
                input_row_id=kwargs["input_row_id"],
            )

    class Store:
        def publish_result(self, *args, **kwargs):
            pass

    _, _, gold, _ = _classify_candidate_rows(
        Adapter(),
        Store(),
        [silver],
        [previous, current],
        columns,
        ("target_id",),
        target_v33_normalization_profile(),
        run_id="test",
        run_started_at="2026-01-01",
        refresh_v31=True,
    )
    original, destination = tmp_path / "old", tmp_path / "candidate"
    write_deltalake(
        str(original),
        pa.Table.from_pylist([{**previous, "content_hash": "earliest"}, current]),
    )
    earliest_snapshot = DeltaTable(str(original)).to_pyarrow_table()
    write_deltalake(
        str(original), pa.Table.from_pylist([previous, current]), mode="overwrite"
    )
    source_table = DeltaTable(str(original))
    snapshot = source_table.to_pyarrow_table()
    _write_layer(destination, original, gold, columns, source_profile=source)
    candidate_table = DeltaTable(str(destination))
    assert candidate_table.metadata().id == source_table.metadata().id
    assert candidate_table.version() == source_table.version() + 1
    assert (
        DeltaTable(str(destination), version=0)
        .to_pyarrow_table()
        .equals(earliest_snapshot)
    )
    historical = DeltaTable(str(destination), version=source_table.version())
    assert historical.to_pyarrow_table().equals(snapshot)
    actual = candidate_table.to_pyarrow_table().to_pylist()
    assert all(actual[0][key] == value for key, value in previous.items())
    assert all(actual[0][key] is None for key in set(columns) - set(old_columns))
    assert all(actual[1][key] == "new" for key in columns)
    assert actual[1]["content_hash"] != "old-hash"
