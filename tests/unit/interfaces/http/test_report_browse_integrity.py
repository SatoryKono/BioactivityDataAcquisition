"""Report browsing must not reuse mismatched sources or unverified identity fields."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from bioetl.application.services.run_reports.query import ReportIndexEntry
from bioetl.interfaces.http import _report_selector_options as selector
from bioetl.interfaces.http import _run_explorer_snapshot as snapshot
from bioetl.interfaces.http import recent_pipeline_runs, run_report_ops
from bioetl.interfaces.http.run_report_index import _run_index_item

pytestmark = pytest.mark.unit


def _entry(root: Path) -> ReportIndexEntry:
    return ReportIndexEntry(
        kind="pipeline",
        owner="chembl_assay",
        run_id="run-1",
        json_path=root / "pipeline-run-report.json",
        markdown_path=None,
        status="failed",
        started_at=None,
        completed_at="2026-01-12T10:00:00Z",
        mtime=1.0,
        identity_check="unverified",
        run_type="backfill",
    )


def test_unclassified_identity_preserves_catalog_status_without_borrowing_report_fields(
    tmp_path: Path,
) -> None:
    row = _run_index_item("pipeline", _entry(tmp_path))
    assert row["status"] == "failed"
    assert row["status_source"] == "unverified"
    assert row["run_type"] is None
    assert row["completed_at"] is None


def test_selector_rechecks_schema_of_loaded_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(tmp_path)
    future = {
        "schema_version": "pipeline_run_report_v99",
        "identity": {"run_id": entry.run_id, "pipeline_name": entry.owner},
    }
    monkeypatch.setattr(
        selector, "load_pipeline_run_report_payload", Mock(return_value=future)
    )
    with pytest.raises(ValueError, match="unreadable or unsupported"):
        selector._checked_identity(entry, tmp_path)


def test_unknown_report_root_invalidates_recent_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    assert not snapshot._matches_source(
        {"report_root": (tmp_path / "previous").as_posix()}
    )


def test_noncanonical_uuid_never_uses_the_manifest_catalog() -> None:
    port = Mock()
    assert recent_pipeline_runs._catalog_manifests(port, "0" * 32) == ()
    port.get_by_run_id.assert_not_called()
    port.list_all.assert_not_called()


def test_markdown_decoding_failure_has_a_bounded_artifact_error(tmp_path: Path) -> None:
    selected = tmp_path / "pipeline" / "chembl_assay" / "run-1"
    selected.mkdir(parents=True)
    (selected / "pipeline-run-report.json").write_text(
        '{"schema_version":"pipeline_run_report_v1",'
        '"identity":{"run_id":"run-1","pipeline_name":"chembl_assay"}}',
        encoding="utf-8",
    )
    (selected / "pipeline-run-report.md").write_bytes(b"\xff\xfe")
    with pytest.raises(
        run_report_ops.ReportArtifactError, match="Invalid report encoding"
    ):
        run_report_ops.load_pipeline_run_report_artifact(
            pipeline="chembl_assay",
            run_id="run-1",
            artifact_format="pipeline_run_report_md",
            root=tmp_path,
        )
