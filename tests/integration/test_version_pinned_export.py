"""Historical Delta export through the CLI and real storage adapters."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as csv
import pytest
from click.testing import CliRunner
from deltalake import write_deltalake

from bioetl.application.services.export_lineage.export_service import ExportService
from bioetl.infrastructure.export.export_catalog_adapter import ExportCatalogAdapter
from bioetl.infrastructure.export.export_writer_adapter import (
    ExportWriterAdapter,
    read_xlsx_export_manifest,
    restore_xlsx_table,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta_reader import DeltaReader
from bioetl.interfaces.cli.commands import export as export_module


@pytest.mark.parametrize("timestamp", ["not-a-date", "2026-01-01Q00:00:00"])
def test_invalid_manifest_timestamp_fails_before_service_is_created(
    monkeypatch: pytest.MonkeyPatch,
    timestamp: str,
) -> None:
    """Bad evidence timestamps fail at the CLI boundary before export I/O."""

    def unexpected_service() -> None:
        pytest.fail("service must not be created for invalid options")

    monkeypatch.setattr(export_module, "get_export_service", unexpected_service)
    result = CliRunner().invoke(
        export_module.export_command,
        ["chembl.target", "--manifest-generated-at", timestamp],
    )
    assert result.exit_code == 2
    assert "ISO-8601" in result.output


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_cli_exports_historical_version_with_redaction_and_readback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fmt: str
) -> None:
    """The evidence describes the snapshot actually read, not the latest one."""
    root = tmp_path / "silver"
    table_path = root / "chembl" / "target"
    long_text = "Δ" * 40000
    before = pa.table(
        {
            "iuphar_family_name": [long_text, None],
            "iuphar_family_id": ["001", "002"],
            "iuphar_type_name": ["Ion channel", None],
            "iuphar_type_index": ["0007", None],
            "secret": ["x", "y"],
        }
    )
    after = pa.table(
        {
            "iuphar_family_name": ["new"],
            "iuphar_family_id": ["999"],
            "iuphar_type_name": ["new"],
            "iuphar_type_index": ["9999"],
            "secret": ["z"],
        }
    )
    write_deltalake(str(table_path), before)
    write_deltalake(str(table_path), after, mode="overwrite")
    service = ExportService(
        reader=DeltaReader(root, NoOpLogger()),
        catalog=ExportCatalogAdapter(),
        writer=ExportWriterAdapter(),
        logger=NoOpLogger(),
        silver_path=root,
        gold_path=tmp_path / "gold",
    )
    monkeypatch.setattr(export_module, "get_export_service", lambda: service)
    out = tmp_path / fmt
    result = CliRunner().invoke(
        export_module.export_command,
        [
            "chembl.target",
            "--format",
            fmt,
            "--output",
            str(out),
            "--table-version",
            "0",
            "--manifest-generated-at",
            "2026-01-01T00:00:00Z",
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    path = out / f"silver_chembl_target.{fmt}"
    evidence = json.loads(
        (out / "silver_chembl_target.provenance-manifest.json").read_text()
    )
    expected_columns = [
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    ]
    assert evidence["table_version"] == 0
    assert evidence["source_columns"] == expected_columns
    if fmt == "xlsx":
        restored = restore_xlsx_table(str(path))
        manifest = read_xlsx_export_manifest(str(path))
        assert manifest["identity"]["table_version"] == "0"
        assert manifest["source_columns"] == expected_columns
    else:
        restored = csv.read_csv(
            path,
            convert_options=csv.ConvertOptions(
                column_types={name: pa.string() for name in expected_columns},
                strings_can_be_null=True,
            ),
        )
    assert restored.to_pylist() == before.select(expected_columns).to_pylist()

    latest_out = tmp_path / "latest"
    latest = CliRunner().invoke(
        export_module.export_command,
        [
            "chembl.target",
            "--output",
            str(latest_out),
            "--manifest-generated-at",
            "2026-01-01T00:00:00Z",
        ],
    )
    assert latest.exit_code == 0, (latest.output, latest.exception)
    latest_evidence = json.loads(
        (latest_out / "silver_chembl_target.provenance-manifest.json").read_text()
    )
    assert latest_evidence["table_version"] == 1
    assert latest_evidence["source_columns"] == expected_columns

    missing = CliRunner().invoke(
        export_module.export_command,
        [
            "chembl.target",
            "--format",
            fmt,
            "--output",
            str(tmp_path / "missing"),
            "--table-version",
            "99",
        ],
    )
    assert missing.exit_code != 0
    assert not (tmp_path / "missing").exists()
