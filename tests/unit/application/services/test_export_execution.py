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
"""Unit tests for governed export execution helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pyarrow as pa
import pytest

import bioetl.application.services.export_lineage.export_execution as export_execution
from bioetl.application.services.export_lineage.export_models import (
    ExportOptions,
    ExportSnapshotInfo,
)

pytestmark = pytest.mark.unit


@dataclass(frozen=True)
class _Field:
    name: str


class _Table:
    def __init__(self, columns: tuple[str, ...], *, rows: int = 3) -> None:
        self.schema = tuple(_Field(name) for name in columns)
        self.num_rows = rows
        self.selected_columns: tuple[str, ...] | None = None

    def select(self, columns: list[str]) -> _Table:
        selected = _Table(tuple(columns), rows=self.num_rows)
        selected.selected_columns = tuple(columns)
        return selected


def test_build_audit_ref_is_stable_and_includes_governance_material() -> None:
    options = ExportOptions(
        format="csv",
        requester="analyst@example.test",
        role="viewer",
        filters_hash="sha256:filters",
        run_ids=("run-2", "run-1"),
        code_revision="abc123",
        expires_at="2026-07-01T00:00:00Z",
    )

    payload = export_execution.build_audit_ref_payload(
        table_name="activity",
        layer="gold",
        options=options,
        row_count=7,
        output_columns=("activity_id", "standard_value"),
        redacted_columns=("raw_payload",),
    )
    first = export_execution.build_audit_ref(
        table_name="activity",
        layer="gold",
        options=options,
        row_count=7,
        output_columns=("activity_id", "standard_value"),
        redacted_columns=("raw_payload",),
    )
    second = export_execution.build_audit_ref(
        table_name="activity",
        layer="gold",
        options=options,
        row_count=7,
        output_columns=("activity_id", "standard_value"),
        redacted_columns=("raw_payload",),
    )

    assert payload["requester"] == "analyst@example.test"
    assert payload["run_ids"] == ("run-2", "run-1")
    assert first == second
    assert first.startswith("export-audit:")
    assert len(first.removeprefix("export-audit:")) == 24
    assert "table_version" not in payload
    assert "resolved_table_version" not in payload
    assert "audit_ref_payload_version" not in payload


def test_build_audit_ref_separates_latest_resolved_versions_and_explicit_pins() -> None:
    common = {
        "table_name": "chembl.target",
        "layer": "silver",
        "row_count": 1,
        "output_columns": ("target_id",),
        "redacted_columns": (),
    }
    latest_options = ExportOptions()
    pinned_v0_options = ExportOptions(table_version=0)
    pinned_v1_options = ExportOptions(table_version=1)

    latest_v0_payload = export_execution.build_audit_ref_payload(
        **common,
        options=latest_options,
        resolved_table_version=0,
    )
    latest_v1_payload = export_execution.build_audit_ref_payload(
        **common,
        options=latest_options,
        resolved_table_version=1,
    )
    pinned_v0_payload = export_execution.build_audit_ref_payload(
        **common,
        options=pinned_v0_options,
        resolved_table_version=0,
    )

    assert latest_v0_payload["audit_ref_payload_version"] == 2
    assert latest_v1_payload["audit_ref_payload_version"] == 2
    assert "audit_ref_payload_version" not in pinned_v0_payload
    assert latest_v0_payload["resolved_table_version"] == 0
    assert "table_version" not in latest_v0_payload
    assert latest_v1_payload["resolved_table_version"] == 1
    assert pinned_v0_payload["table_version"] == 0
    assert "resolved_table_version" not in pinned_v0_payload

    latest_v0 = export_execution.build_audit_ref(
        **common,
        options=latest_options,
        resolved_table_version=0,
    )
    latest_v0_repeat = export_execution.build_audit_ref(
        **common,
        options=latest_options,
        resolved_table_version=0,
    )
    latest_v1 = export_execution.build_audit_ref(
        **common,
        options=latest_options,
        resolved_table_version=1,
    )
    pinned_v0 = export_execution.build_audit_ref(
        **common,
        options=pinned_v0_options,
        resolved_table_version=0,
    )
    pinned_v1 = export_execution.build_audit_ref(
        **common,
        options=pinned_v1_options,
        resolved_table_version=1,
    )
    legacy_unversioned = export_execution.build_audit_ref(
        **common,
        options=latest_options,
        resolved_table_version=None,
    )

    assert latest_v0 == latest_v0_repeat
    assert len({latest_v0, latest_v1, pinned_v0, pinned_v1, legacy_unversioned}) == 5

    with pytest.raises(ValueError, match="does not match requested table_version"):
        export_execution.build_audit_ref_payload(
            **common,
            options=pinned_v0_options,
            resolved_table_version=1,
        )
    with pytest.raises(ValueError, match="must be non-negative"):
        export_execution.build_audit_ref_payload(
            **common,
            options=latest_options,
            resolved_table_version=-1,
        )


def test_apply_redaction_policy_removes_sensitive_columns_for_viewer() -> None:
    table = _Table(("id", "raw_payload", "access_token", "standard_value"))

    redacted, redacted_columns = export_execution.apply_redaction_policy(
        table=table,
        options=ExportOptions(role="viewer"),
    )

    assert tuple(field.name for field in redacted.schema) == ("id", "standard_value")
    assert redacted_columns == ("raw_payload", "access_token")


def test_apply_redaction_policy_allows_privileged_roles_and_blocks_raw_viewer() -> None:
    table = _Table(("id", "raw_payload"))

    unredacted, redacted_columns = export_execution.apply_redaction_policy(
        table=table,
        options=ExportOptions(role="exporter", redaction_profile="none"),
    )

    assert unredacted is table
    assert redacted_columns == ()
    with pytest.raises(PermissionError, match="cannot export raw sensitive fields"):
        export_execution.apply_redaction_policy(
            table=table,
            options=ExportOptions(role="viewer", redaction_profile="none"),
        )


def test_create_results_preserve_control_plane_export_metadata() -> None:
    options = ExportOptions(
        format="tsv",
        expires_at="2026-07-01T00:00:00Z",
        redaction_profile="default",
    )

    success = export_execution.create_success_result(
        table_name="activity",
        layer="silver",
        options=options,
        output_path=Path("exports/activity.tsv"),
        row_count=11,
        manifest_paths=(Path("exports/activity.manifest.json"),),
        audit_ref="export-audit:abc",
        redacted_columns=("raw_payload",),
    )
    missing = export_execution.create_missing_table_result(
        table_name="missing",
        layer="gold",
        options=options,
        table_path=Path("gold/missing"),
    )
    failed = export_execution.create_failed_result(
        table_name="activity",
        layer="silver",
        options=options,
        error="boom",
    )

    assert success.success is True
    assert success.checksum_manifest_path == Path("exports/activity.manifest.json")
    assert success.redacted_columns == ("raw_payload",)
    assert missing.success is False
    assert missing.audit_ref is not None
    assert failed.error == "boom"
    assert failed.audit_ref is not None


def test_missing_and_failed_results_never_claim_read_snapshot_version() -> None:
    latest_missing = export_execution.create_missing_table_result(
        table_name="chembl.target",
        layer="silver",
        options=ExportOptions(),
        table_path=Path("silver/chembl/target"),
    )
    pinned_missing = export_execution.create_missing_table_result(
        table_name="chembl.target",
        layer="silver",
        options=ExportOptions(table_version=0),
        table_path=Path("silver/chembl/target"),
    )
    latest_v0_read_ref = export_execution.build_audit_ref(
        table_name="chembl.target",
        layer="silver",
        options=ExportOptions(),
        row_count=0,
        output_columns=(),
        redacted_columns=(),
        resolved_table_version=0,
    )
    pinned_failed = export_execution.create_failed_result(
        table_name="chembl.target",
        layer="silver",
        options=ExportOptions(table_version=0),
        error="storage unavailable",
    )

    assert latest_missing.output_path is None
    assert latest_missing.manifest_paths == ()
    assert pinned_missing.output_path is None
    assert pinned_missing.manifest_paths == ()
    assert latest_missing.audit_ref != pinned_missing.audit_ref
    assert latest_missing.audit_ref != latest_v0_read_ref
    assert pinned_missing.audit_ref == pinned_failed.audit_ref


def test_get_layer_base_path_accepts_only_medallion_export_layers() -> None:
    assert export_execution.get_layer_base_path(
        layer="silver",
        silver_path=Path("silver"),
        gold_path=Path("gold"),
    ) == Path("silver")
    assert export_execution.get_layer_base_path(
        layer="gold",
        silver_path=Path("silver"),
        gold_path=Path("gold"),
    ) == Path("gold")
    with pytest.raises(ValueError, match="Invalid layer"):
        export_execution.get_layer_base_path(
            layer="bronze",
            silver_path=Path("silver"),
            gold_path=Path("gold"),
        )


def test_write_export_manifests_if_enabled_delegates_with_deterministic_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def fake_write_export_sidecar_manifests(**kwargs: object) -> tuple[Path, ...]:
        calls.append(kwargs)
        return (Path("exports/activity.manifest.json"),)

    monkeypatch.setattr(
        export_execution,
        "write_export_sidecar_manifests",
        fake_write_export_sidecar_manifests,
    )
    options = ExportOptions(
        include_manifests=True,
        manifest_generated_at="2026-06-30T00:00:00Z",
        allow_nondeterministic_manifest_timestamp=False,
        run_ids=("run-1",),
        code_revision="abc123",
        requester="analyst@example.test",
        role="investigator",
    )

    paths = export_execution.write_export_manifests_if_enabled(
        writer=MagicMock(),
        table=_Table(("id",)),
        table_name="activity",
        layer="gold",
        options=options,
        output_path=Path("exports/activity.csv"),
        row_count=1,
        audit_ref="export-audit:abc",
        redacted_columns=(),
    )
    disabled = export_execution.write_export_manifests_if_enabled(
        writer=MagicMock(),
        table=_Table(("id",)),
        table_name="activity",
        layer="gold",
        options=ExportOptions(include_manifests=False),
        output_path=Path("exports/activity.csv"),
        row_count=1,
        audit_ref="export-audit:abc",
        redacted_columns=(),
    )

    assert paths == (Path("exports/activity.manifest.json"),)
    assert disabled == ()
    assert calls[0]["timestamp_opts"] == ("2026-06-30T00:00:00Z", False, None)
    assert calls[0]["run_ids"] == ("run-1",)
    assert calls[0]["access"] == (
        "analyst@example.test",
        "investigator",
        None,
        None,
        "default",
        "export-audit:abc",
    )


async def test_export_existing_table_redacts_writes_and_logs_manifest_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _Table(("id", "raw_payload"), rows=2)
    reader = SimpleNamespace(read_table=AsyncMock(return_value=table))
    writer = MagicMock()
    writer.write_export.return_value = Path("exports/activity.csv")
    logger = MagicMock()
    manifest_paths = (Path("exports/activity.manifest.json"),)
    monkeypatch.setattr(
        export_execution,
        "write_export_sidecar_manifests",
        MagicMock(return_value=manifest_paths),
    )

    result = await export_execution.export_existing_table(
        reader=reader,
        writer=writer,
        logger=logger,
        export_path=Path("exports"),
        table_name="activity",
        layer="gold",
        options=ExportOptions(
            format="csv",
            include_manifests=True,
            role="viewer",
            manifest_generated_at="2026-06-30T00:00:00Z",
            allow_nondeterministic_manifest_timestamp=False,
        ),
        table_path=Path("gold/activity"),
    )

    reader.read_table.assert_awaited_once_with(
        "gold/activity",
        columns=None,
        limit=None,
    )
    writer.write_export.assert_called_once()
    assert tuple(
        field.name for field in writer.write_export.call_args.kwargs["table"].schema
    ) == ("id",)
    assert result.success is True
    assert result.row_count == 2
    assert result.manifest_paths == manifest_paths
    assert result.redacted_columns == ("raw_payload",)
    assert result.audit_ref is not None
    assert logger.info.call_count == 2
    assert logger.info.call_args.kwargs["table_version"] is None
    assert logger.info.call_args.kwargs["requested_table_version"] is None


async def test_export_latest_binds_confirmed_snapshot_once_across_result_log_and_manifest(
    tmp_path: Path,
) -> None:
    profile_hash = "a" * 64
    table = pa.table(
        {
            "target_id": ["CHEMBL1"],
            "target_class_profile_sha256": [profile_hash],
            "raw_payload": ["secret"],
        }
    ).replace_schema_metadata(
        {
            b"bioetl.table_version": b"4",
            b"bioetl.schema_version": b"3.7.0",
        }
    )
    reader = SimpleNamespace(read_table=AsyncMock(return_value=table))
    writer = MagicMock()
    writer.write_export.return_value = tmp_path / "gold_chembl_target.csv"
    logger = MagicMock()
    manifest_calls: list[dict[str, object]] = []

    def capture_manifests(**kwargs: object) -> tuple[Path, ...]:
        manifest_calls.append(kwargs)
        return (tmp_path / "gold_chembl_target.provenance-manifest.json",)

    options = ExportOptions(
        format="csv",
        include_manifests=True,
        role="viewer",
        manifest_generated_at="2026-06-30T00:00:00Z",
    )
    result = await export_execution.export_existing_table(
        reader=reader,
        writer=writer,
        logger=logger,
        export_path=tmp_path,
        table_name="chembl.target",
        layer="gold",
        options=options,
        table_path=tmp_path / "target",
        _manifest_writer=capture_manifests,
    )

    expected_ref = export_execution.build_audit_ref(
        table_name="chembl.target",
        layer="gold",
        options=options,
        row_count=1,
        output_columns=("target_id", "target_class_profile_sha256"),
        redacted_columns=("raw_payload",),
        resolved_table_version=4,
    )
    assert result.audit_ref == expected_ref
    assert logger.info.call_args.kwargs["audit_ref"] == expected_ref
    assert logger.info.call_args.kwargs["table_version"] == 4
    assert logger.info.call_args.kwargs["requested_table_version"] is None
    assert len(manifest_calls) == 1
    access_info = manifest_calls[0]["access"]
    assert isinstance(access_info, export_execution.ExportManifestAccessInfo)
    assert access_info.governance[-1] == expected_ref
    assert access_info.snapshot == ExportSnapshotInfo(
        requested_table_version=None,
        table_version=4,
        table_version_status="verified",
        schema_version="3.7.0",
        target_class_profile_sha256=profile_hash,
        target_class_profile_sha256_status="verified",
    )


@pytest.mark.parametrize(
    "bad_version",
    [b"", b"latest", b"-1", b"01"],
)
async def test_export_latest_refuses_malformed_table_version_metadata_before_writing(
    tmp_path: Path,
    bad_version: bytes,
) -> None:
    table = pa.table({"id": [1]}).replace_schema_metadata(
        {b"bioetl.table_version": bad_version}
    )
    reader = SimpleNamespace(read_table=AsyncMock(return_value=table))
    writer = MagicMock()
    manifest_writer = MagicMock()
    logger = MagicMock()

    with pytest.raises(ValueError, match="bioetl.table_version metadata"):
        await export_execution.export_existing_table(
            reader=reader,
            writer=writer,
            logger=logger,
            export_path=tmp_path,
            table_name="activity",
            layer="gold",
            options=ExportOptions(),
            table_path=tmp_path / "activity",
            _manifest_writer=manifest_writer,
        )

    writer.write_export.assert_not_called()
    manifest_writer.assert_not_called()
    assert logger.info.call_count == 1


@pytest.mark.parametrize("metadata", [{}, {b"bioetl.table_version": b"1"}])
async def test_export_refuses_unconfirmed_version_before_writing(
    tmp_path: Path, metadata: dict[bytes, bytes]
) -> None:
    table = pa.table({"id": [1]}).replace_schema_metadata(metadata)
    reader = SimpleNamespace(read_table_at_version=AsyncMock(return_value=table))
    writer = MagicMock()
    manifest_writer = MagicMock()
    logger = MagicMock()

    with pytest.raises(ValueError, match="did not confirm the requested table version"):
        await export_execution.export_existing_table(
            reader=reader,
            writer=writer,
            logger=logger,
            export_path=tmp_path,
            table_name="activity",
            layer="gold",
            options=ExportOptions(table_version=0),
            table_path=tmp_path / "activity",
            _manifest_writer=manifest_writer,
        )

    reader.read_table_at_version.assert_awaited_once_with(
        (tmp_path / "activity").as_posix(), 0, columns=None, limit=None
    )
    writer.write_export.assert_not_called()
    manifest_writer.assert_not_called()
    assert logger.info.call_count == 1
