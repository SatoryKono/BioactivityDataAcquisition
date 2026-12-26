# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Direct unit tests for export service models."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pyarrow as pa
import pytest

from bioetl.application.services.export_lineage.export_models import (
    ColumnInfo,
    ExportOptions,
    ExportResult,
    TableInfo,
    TablePreview,
    current_gold_rows,
    export_projection,
    extract_snapshot_provenance,
)
from tests.helpers.synthetic_paths import synthetic_test_root

TEST_ROOT = synthetic_test_root("export-models")
ACTIVITY_CSV_PATH = TEST_ROOT / "activity.csv"
SILVER_ACTIVITY_PATH = TEST_ROOT / "silver" / "activity"


@pytest.mark.unit
def test_snapshot_provenance_rejects_negative_requested_version() -> None:
    table = pa.table({"target_id": ["CHEMBL1"]}).replace_schema_metadata(
        {b"bioetl.table_version": b"0"}
    )
    verified = extract_snapshot_provenance(table, requested_version=0)
    assert verified.table_version == 0
    assert verified.table_version_status == "verified"

    with pytest.raises(
        ValueError, match="Requested Delta table version must be non-negative"
    ):
        extract_snapshot_provenance(table, requested_version=-1)


@pytest.mark.unit
class TestExportResult:
    def test_success_is_true_without_error(self) -> None:
        result = ExportResult(
            table_name="silver.activity",
            layer="silver",
            format="csv",
            output_path=ACTIVITY_CSV_PATH,
            row_count=10,
        )

        assert result.success is True

    def test_success_is_false_when_error_present(self) -> None:
        result = ExportResult(
            table_name="silver.activity",
            layer="silver",
            format="xlsx",
            output_path=None,
            row_count=0,
            error="write failed",
        )

        assert result.success is False


@pytest.mark.unit
class TestExportOptionsAndTableModels:
    def test_export_options_defaults_are_stable(self) -> None:
        options = ExportOptions()

        assert options.format == "csv"
        assert options.output_path is None
        assert options.limit is None
        assert options.columns is None
        assert options.include_manifests is True
        assert options.manifest_strict is False
        assert options.manifest_generated_at is None
        assert options.allow_nondeterministic_manifest_timestamp is False
        assert options.run_ids == ()
        assert options.code_revision is None
        assert options.requester is None
        assert options.role == "viewer"
        assert options.filters_hash is None
        assert options.expires_at is None
        assert options.redaction_profile == "default"

    def test_export_result_carries_governance_metadata(self) -> None:
        result = ExportResult(
            table_name="silver.activity",
            layer="silver",
            format="csv",
            output_path=ACTIVITY_CSV_PATH,
            row_count=10,
            audit_ref="export-audit:abc",
            checksum_manifest_path=TEST_ROOT / "activity.checksums-manifest.json",
            expires_at="2026-07-01T00:00:00Z",
            redaction_profile="default",
            redacted_columns=("raw_payload",),
        )

        assert result.audit_ref == "export-audit:abc"
        assert result.checksum_manifest_path is not None
        assert result.expires_at == "2026-07-01T00:00:00Z"
        assert result.redaction_profile == "default"
        assert result.redacted_columns == ("raw_payload",)

    def test_preview_and_table_info_preserve_payload(self) -> None:
        preview = TablePreview(
            table_name="silver.activity",
            layer="silver",
            row_count=2,
            columns=(ColumnInfo(name="id", type="int64", nullable=False),),
            sample_rows=({"id": 1}, {"id": 2}),
        )
        table_info = TableInfo(
            name="silver.activity",
            layer="silver",
            path=SILVER_ACTIVITY_PATH,
        )

        assert preview.columns[0].name == "id"
        assert preview.sample_rows[1]["id"] == 2
        assert table_info.path == SILVER_ACTIVITY_PATH


@pytest.mark.unit
@pytest.mark.parametrize(
    ("options", "table_name", "error"),
    [
        (ExportOptions(target_xlsx_profile="compact"), "chembl.target", "XLSX format"),
        (
            ExportOptions(format="xlsx", target_xlsx_profile="full"),
            "chembl.activity",
            "chembl.target",
        ),
        (
            ExportOptions(
                format="xlsx", target_xlsx_profile="compact", columns=["target_id"]
            ),
            "chembl.target",
            "custom columns",
        ),
        (
            Mock(
                spec=ExportOptions,
                format="xlsx",
                target_xlsx_profile="invalid",
                columns=None,
            ),
            "chembl.target",
            "Unknown target XLSX profile",
        ),
    ],
)
def test_target_profile_rejects_incompatible_projection(
    options: ExportOptions, table_name: str, error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        export_projection(options, table_name, "gold")


@pytest.mark.unit
def test_compact_gold_rejects_a_reader_that_cannot_filter_live_rows() -> None:
    with pytest.raises(TypeError, match="requires a filterable table"):
        current_gold_rows(SimpleNamespace(schema=(), num_rows=1, select=list), limit=1)


@pytest.mark.unit
def test_snapshot_rejects_corrupt_schema_metadata() -> None:
    with pytest.raises(ValueError, match="malformed schema metadata"):
        extract_snapshot_provenance(
            SimpleNamespace(schema=SimpleNamespace(metadata=[]))
        )
    schema = SimpleNamespace(
        metadata={b"bioetl.table_version": b"2", b"bioetl.schema_version": "3.2.0"}
    )
    with pytest.raises(ValueError, match="malformed bioetl.schema_version metadata"):
        extract_snapshot_provenance(SimpleNamespace(schema=schema))
    table = pa.table({"target_id": ["CHEMBL1"]}).replace_schema_metadata(
        {b"bioetl.table_version": b"2", b"bioetl.schema_version": b"\xff"}
    )
    with pytest.raises(ValueError, match="non-UTF-8"):
        extract_snapshot_provenance(table)


@pytest.mark.unit
def test_profile_collection_distinguishes_empty_values_from_unreadable_columns() -> (
    None
):
    from bioetl.application.services.export_lineage.export_models import (
        _extract_snapshot_profile_sha256,
    )

    field = SimpleNamespace(name="target_class_profile_sha256")
    partial = SimpleNamespace(schema=[field], num_rows=1)
    assert _extract_snapshot_profile_sha256(object()) == (None, "not_collected")
    assert _extract_snapshot_profile_sha256(partial) == (None, "not_collected")
    partial.column = lambda _name: object()
    assert _extract_snapshot_profile_sha256(partial) == (None, "not_collected")
    partial.column = lambda _name: SimpleNamespace(to_pylist=tuple)
    assert _extract_snapshot_profile_sha256(partial) == (None, "not_collected")
    partial.column = lambda _name: SimpleNamespace(to_pylist=list)
    assert _extract_snapshot_profile_sha256(partial) == (None, "empty_snapshot")
