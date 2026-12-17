"""Historical and latest Delta export provenance through real storage adapters."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pyarrow as pa
import pyarrow.csv as csv
import pytest
from click.testing import CliRunner
from deltalake import write_deltalake

from bioetl.application.services.export_lineage.export_models import ExportOptions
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

_LEGACY_UNVERSIONED_TARGET_LATEST_REF = "export-audit:5ce4aeeed71e5020d5acb3b2"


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
            *(["--profile", "full"] if fmt == "xlsx" else []),
            "--output",
            str(out),
            "--table-version",
            "0",
            "--manifest-generated-at",
            "2026-01-01T00:00:00Z",
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    if fmt == "xlsx":
        out = out / "full"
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
    assert evidence["requested_table_version"] == 0
    assert evidence["table_version_status"] == "verified"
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
    assert latest_evidence["requested_table_version"] is None
    assert latest_evidence["table_version_status"] == "verified"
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


@pytest.mark.asyncio
async def test_audit_reference_identifies_explicit_and_latest_delta_snapshots(
    tmp_path: Path,
) -> None:
    """Latest exports bind audit_ref to the actual read Delta version."""
    root = tmp_path / "silver"
    table_path = root / "chembl" / "target"
    data = pa.table({"target_id": ["CHEMBL402"]})
    write_deltalake(str(table_path), data)
    logger = Mock(spec=NoOpLogger)
    service = ExportService(
        reader=DeltaReader(root, NoOpLogger()),
        catalog=ExportCatalogAdapter(),
        writer=ExportWriterAdapter(),
        logger=logger,
        silver_path=root,
        gold_path=tmp_path / "gold",
    )

    async def exported_ref(
        directory: str,
        requested_version: int | None,
        *,
        expected_resolved_version: int,
    ) -> str:
        result = await service.export(
            "chembl.target",
            options=ExportOptions(
                table_version=requested_version,
                output_path=tmp_path / directory,
                manifest_generated_at="2026-01-01T00:00:00Z",
            ),
        )
        assert result.success, result.error
        assert result.output_path is not None
        assert csv.read_csv(result.output_path).to_pylist() == data.to_pylist()
        path = result.output_path.with_suffix(".provenance-manifest.json")
        provenance = json.loads(path.read_text(encoding="utf-8"))
        assert provenance["table_version"] == expected_resolved_version
        assert provenance["requested_table_version"] == requested_version
        assert provenance["table_version_status"] == "verified"
        assert result.audit_ref is not None
        assert provenance["export_governance"]["audit_ref"] == result.audit_ref
        assert logger.info.call_args.args == ("Export completed",)
        assert logger.info.call_args.kwargs["audit_ref"] == result.audit_ref
        assert (
            logger.info.call_args.kwargs["table_version"] == expected_resolved_version
        )
        assert (
            logger.info.call_args.kwargs["requested_table_version"] == requested_version
        )
        return result.audit_ref

    latest_v0 = await exported_ref(
        "latest-v0",
        None,
        expected_resolved_version=0,
    )
    latest_v0_repeat = await exported_ref(
        "latest-v0-repeat",
        None,
        expected_resolved_version=0,
    )
    first = await exported_ref(
        "version-0",
        0,
        expected_resolved_version=0,
    )

    write_deltalake(str(table_path), data, mode="overwrite")

    latest_v1 = await exported_ref(
        "latest-v1",
        None,
        expected_resolved_version=1,
    )
    latest_v1_repeat = await exported_ref(
        "latest-v1-repeat",
        None,
        expected_resolved_version=1,
    )
    second = await exported_ref(
        "version-1",
        1,
        expected_resolved_version=1,
    )

    assert latest_v0 == latest_v0_repeat
    assert latest_v1 == latest_v1_repeat
    assert len({latest_v0, latest_v1, first, second}) == 4
    assert _LEGACY_UNVERSIONED_TARGET_LATEST_REF not in {
        latest_v0,
        latest_v1,
        first,
        second,
    }
    assert (
        await exported_ref(
            "version-0-repeat",
            0,
            expected_resolved_version=0,
        )
        == first
    )


@pytest.mark.asyncio
async def test_missing_table_and_optional_snapshot_fields_cover_target_and_ordinary_tables(
    tmp_path: Path,
) -> None:
    """Missing tables emit no snapshot provenance; optional fields require snapshot proof."""
    silver_root = tmp_path / "silver"
    gold_root = tmp_path / "gold"
    profile_v0 = "a" * 64
    profile_v1_alt = "b" * 64

    target_path = gold_root / "chembl" / "target"
    write_deltalake(
        str(target_path),
        pa.table(
            {
                "target_id": ["CHEMBL1", "CHEMBL2"],
                "target_class_profile_sha256": [profile_v0, profile_v0],
            }
        ),
    )
    write_deltalake(
        str(target_path),
        pa.table(
            {
                "target_id": ["CHEMBL1", "CHEMBL2"],
                "target_class_profile_sha256": [profile_v0, profile_v1_alt],
            }
        ),
        mode="overwrite",
    )

    activity_path = silver_root / "chembl" / "activity"
    activity_frame = pa.table({"activity_id": [101, 102]})
    write_deltalake(str(activity_path), activity_frame)

    service = ExportService(
        reader=DeltaReader(silver_root, NoOpLogger()),
        catalog=ExportCatalogAdapter(),
        writer=ExportWriterAdapter(),
        logger=NoOpLogger(),
        silver_path=silver_root,
        gold_path=gold_root,
    )

    missing_latest_dir = tmp_path / "missing-latest"
    missing_latest = await service.export(
        "chembl.missing_table",
        layer="silver",
        options=ExportOptions(
            output_path=missing_latest_dir,
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    missing_pinned_dir = tmp_path / "missing-v0"
    missing_pinned = await service.export(
        "chembl.missing_table",
        layer="silver",
        options=ExportOptions(
            table_version=0,
            output_path=missing_pinned_dir,
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    assert missing_latest.success is False
    assert missing_latest.output_path is None
    assert missing_latest.manifest_paths == ()
    assert not missing_latest_dir.exists()
    assert missing_pinned.success is False
    assert missing_pinned.output_path is None
    assert missing_pinned.manifest_paths == ()
    assert not missing_pinned_dir.exists()
    assert missing_latest.audit_ref != missing_pinned.audit_ref

    activity_v0 = await service.export(
        "chembl.activity",
        layer="silver",
        options=ExportOptions(
            output_path=tmp_path / "activity-latest-v0",
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    write_deltalake(str(activity_path), activity_frame, mode="overwrite")
    activity_v1 = await service.export(
        "chembl.activity",
        layer="silver",
        options=ExportOptions(
            output_path=tmp_path / "activity-latest-v1",
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    assert activity_v0.success and activity_v1.success
    assert activity_v0.audit_ref != activity_v1.audit_ref
    assert activity_v1.output_path is not None
    activity_prov = json.loads(
        activity_v1.output_path.with_suffix(".provenance-manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert activity_prov["table_version"] == 1
    assert activity_prov["target_class_profile_sha256"] is None
    assert activity_prov["target_class_profile_sha256_status"] == "column_not_present"
    assert activity_prov["schema_contract"]["schema_version"] == "not_collected"

    target_v0 = await service.export(
        "chembl.target",
        layer="gold",
        options=ExportOptions(
            table_version=0,
            output_path=tmp_path / "target-v0",
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    target_latest_v1 = await service.export(
        "chembl.target",
        layer="gold",
        options=ExportOptions(
            output_path=tmp_path / "target-latest-v1",
            manifest_generated_at="2026-01-01T00:00:00Z",
        ),
    )
    assert target_v0.success and target_v0.output_path is not None
    assert target_latest_v1.success and target_latest_v1.output_path is not None
    target_v0_prov = json.loads(
        target_v0.output_path.with_suffix(".provenance-manifest.json").read_text(
            encoding="utf-8"
        )
    )
    target_v1_prov = json.loads(
        target_latest_v1.output_path.with_suffix(".provenance-manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert target_v0_prov["table_version"] == 0
    assert target_v0_prov["target_class_profile_sha256"] == profile_v0
    assert target_v0_prov["target_class_profile_sha256_status"] == "verified"
    assert target_v1_prov["table_version"] == 1
    assert target_v1_prov["target_class_profile_sha256"] is None
    assert (
        target_v1_prov["target_class_profile_sha256_status"]
        == "ambiguous_multiple_values"
    )
