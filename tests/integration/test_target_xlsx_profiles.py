"""ChEMBL target workbook profiles through the CLI and real Delta reader."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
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

pytestmark = pytest.mark.integration

_COMPACT = (
    "target_id entity_id pref_name target_type organism taxonomy_id organism_class "
    "species_group_flag primary_component_id component_ids component_accessions "
    "target_gene_synonyms target_ec_numbers ec_assignment_status effective_class "
    "effective_source decision_status conflict_codes iuphar_target_id iuphar_match_status "
    "iuphar_annotation_status iuphar_source_completeness iuphar_class local_class "
    "local_status effective_subclasses target_working_subclass target_subgroup "
    "target_subclass_status target_class_profile_sha256"
).split()
_ARGS = [
    "chembl.target",
    "--format",
    "xlsx",
    "--manifest-generated-at",
    "2026-01-01T00:00:00Z",
]


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> pa.Table:
    """A closed Gold record precedes the two current rows at version zero."""
    data: dict[str, list[str | bool | None]] = {
        name: [name, None, name] for name in reversed(_COMPACT)
    }
    data["target_id"] = ["A", "A", "B"]
    data["target_class_profile_sha256"] = ["b" * 64, "a" * 64, "a" * 64]
    data["target_gene_synonyms"] = [None, "Δ" * 38000, "unknown"]
    data["component_ids"] = ["[1]", "[1,2,3]", None]
    data["iuphar_type_raw"] = ["raw"] * 3
    data["iuphar_family_name"] = ["historical", "current", "other"]
    data["species_group_flag"] = [False, True, False]
    table = pa.table(data)
    gold = table.append_column("_is_current", pa.array([False, True, True]))
    gold_path = str(tmp_path / "gold/chembl/target")
    write_deltalake(gold_path, gold)
    write_deltalake(gold_path, gold.slice(2), mode="overwrite")
    write_deltalake(str(tmp_path / "silver/chembl/target"), table.slice(1))
    service = ExportService(
        reader=DeltaReader(tmp_path, NoOpLogger()),
        catalog=ExportCatalogAdapter(),
        writer=ExportWriterAdapter(),
        logger=NoOpLogger(),
        silver_path=tmp_path / "silver",
        gold_path=tmp_path / "gold",
        export_path=tmp_path / "exports",
    )
    monkeypatch.setattr(export_module, "get_export_service", lambda: service)
    return gold


def test_gold_current_before_limit_and_full_history(
    tmp_path: Path, source: pa.Table
) -> None:
    """Compact reads the selected snapshot once. Full retains history and redaction."""
    args = [
        *_ARGS,
        "--layer",
        "gold",
        "--table-version",
        "0",
        "--output",
        str(tmp_path),
    ]
    runner = CliRunner()
    result = runner.invoke(export_module.export_command, [*args, "--limit", "1"])
    assert result.exit_code == 0, result.output
    compact = tmp_path / "compact/gold_chembl_target.xlsx"
    restored = restore_xlsx_table(str(compact))
    assert restored.column_names == _COMPACT
    assert restored.to_pylist() == source.slice(1, 1).select(_COMPACT).to_pylist()
    manifest = read_xlsx_export_manifest(str(compact))
    assert manifest["identity"]["table_version"] == "0"
    assert manifest["identity"]["profile_sha256"] == ["a" * 64]
    assert "target_gene_synonyms" in manifest["part_columns"]
    assert restored["species_group_flag"].to_pylist() == [True]
    original = compact.read_bytes()
    result = runner.invoke(export_module.export_command, [*args, "--profile", "full"])
    assert result.exit_code == 0, result.output
    assert compact.read_bytes() == original
    full = tmp_path / "full/gold_chembl_target.xlsx"
    expected = source.drop_columns(["iuphar_type_raw"])
    assert restore_xlsx_table(str(full)).to_pylist() == expected.to_pylist()
    evidence = json.loads(full.with_suffix(".provenance-manifest.json").read_text())
    assert evidence["source_columns"] == expected.column_names
    assert evidence["table_version"] == 0


def test_silver_compact_and_custom_columns(tmp_path: Path, source: pa.Table) -> None:
    """Explicit column lists keep the standard output path and ordering."""
    runner = CliRunner()
    result = runner.invoke(
        export_module.export_command, [*_ARGS, "--profile", "compact"]
    )
    assert result.exit_code == 0, result.output
    out = tmp_path / "exports"
    book = restore_xlsx_table(str(out / "compact/silver_chembl_target.xlsx"))
    assert book.column_names == _COMPACT
    assert book.to_pylist() == source.slice(1).select(_COMPACT).to_pylist()
    result = runner.invoke(
        export_module.export_command, [*_ARGS, "--columns", "target_id"]
    )
    assert result.exit_code == 0, result.output
    assert restore_xlsx_table(str(out / "silver_chembl_target.xlsx")).column_names == [
        "target_id"
    ]


def test_gold_latest_and_missing_fields_fail_closed(
    tmp_path: Path, source: pa.Table
) -> None:
    """A missing compact field must not produce a partial or silently full workbook."""
    runner = CliRunner()
    args = [*_ARGS, "--layer", "gold", "--profile", "compact"]
    first = runner.invoke(export_module.export_command, args)
    assert first.exit_code == 0, first.output
    path = tmp_path / "exports/compact/gold_chembl_target.xlsx"
    assert (
        restore_xlsx_table(str(path)).to_pylist()
        == source.slice(2).select(_COMPACT).to_pylist()
    )
    before = path.read_bytes()
    write_deltalake(
        str(tmp_path / "gold/chembl/target"),
        source.drop_columns(["decision_status"]),
        mode="overwrite",
        schema_mode="overwrite",
    )
    failed = runner.invoke(export_module.export_command, args)
    assert failed.exit_code == 1
    assert "decision_status" in failed.output
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "args",
    [
        ["chembl.activity", "--format", "xlsx", "--profile", "compact"],
        ["chembl.target", "--format", "csv", "--profile", "compact"],
        [*_ARGS, "--profile", "full", "--columns", "target_id"],
        [*_ARGS, "--profile", "compact", "--preview"],
        ["chembl.target", "--format", "xlsx"],
    ],
)
def test_invalid_profile_request_fails_before_io(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        export_module, "get_export_service", lambda: pytest.fail("unexpected I/O")
    )
    result = CliRunner().invoke(export_module.export_command, args)
    assert result.exit_code == 2, result.output
