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
"""Unit tests for control-plane metric emitters."""

from __future__ import annotations

import pytest

from datetime import datetime, UTC
from pathlib import Path
from unittest.mock import MagicMock

from bioetl.domain.control_plane.run_ledger import RunLedgerEntry
from bioetl.domain.control_plane.run_manifest import RunCodeProvenance, RunManifest
from bioetl.domain.ports.observability.metrics import MetricsPort
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.control_plane.file_run_ledger_store import FileRunLedgerStore
from bioetl.infrastructure.control_plane.file_run_manifest_store import (
    FileRunManifestStore,
)
from tests.helpers.deterministic_ids import deterministic_uuid_value


pytestmark = pytest.mark.unit


@pytest.mark.parametrize("with_ledger", [False, True])
def test_terminal_publication_measures_persisted_integrity(
    tmp_path: Path, with_ledger: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from prometheus_client import REGISTRY

    from bioetl.composition.bootstrap.cli.metrics import (
        refresh_control_plane_integrity_metrics,
    )
    from bioetl.infrastructure.observability.prometheus_metrics import GAUGES

    monkeypatch.setattr(
        GAUGES["bioetl_manifest_ledger_integrity_ratio"], "_metrics", {}
    )
    root = tmp_path / "output" / "control"
    manifest = _make_manifest()
    FileRunManifestStore(base_path=root / "run_manifest").save(manifest)
    if with_ledger:
        FileRunLedgerStore(base_path=root / "run_ledger").append(
            _make_ledger_entry(manifest)
        )
    refresh_control_plane_integrity_metrics(
        SimpleNamespace(
            data_dir=tmp_path, observability=SimpleNamespace(metrics_enabled=True)
        )
    )
    for kind, expected in (
        ("consistent", int(with_ledger)),
        ("inconsistent", int(not with_ledger)),
    ):
        assert (
            REGISTRY.get_sample_value(
                "bioetl_manifest_ledger_integrity_ratio",
                {
                    "pipeline": manifest.pipeline_name,
                    "run_type": "incremental",
                    "integrity_type": kind,
                },
            )
            == expected
        )


def _make_manifest(pipeline: str = "chembl_activity") -> RunManifest:
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    return RunManifest(
        manifest_id="manifest-obs",
        execution_fingerprint="fingerprint",
        schema_version="1",
        created_at=now,
        run_id=RunID(deterministic_uuid_value(f"control_plane.manifest.{pipeline}")),
        run_type=RunType.INCREMENTAL,
        pipeline_name=pipeline,
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )


def _make_ledger_entry(manifest: RunManifest) -> RunLedgerEntry:
    return RunLedgerEntry(
        entry_id="entry-obs",
        manifest_id=manifest.manifest_id,
        run_id=manifest.run_id,
        event_type="manifest_created",
        occurred_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        status="success",
        details={"_diagnostic": {"pipeline": manifest.pipeline_name}},
    )


def test_manifest_and_ledger_emit_control_plane_counters(tmp_path: Path) -> None:
    metrics = MagicMock(spec=MetricsPort)
    manifest_store = FileRunManifestStore(
        base_path=tmp_path / "manifests", metrics=metrics
    )
    ledger_store = FileRunLedgerStore(base_path=tmp_path / "ledger", metrics=metrics)

    manifest = _make_manifest()
    manifest_store.save(manifest)
    manifest_histogram_call = metrics.observe_histogram.call_args
    assert manifest_histogram_call is not None
    assert manifest_histogram_call.args[0] == (
        "bioetl_control_plane_manifest_write_duration_seconds"
    )
    assert manifest_histogram_call.args[2] == {
        "pipeline": manifest.pipeline_name,
        "run_type": manifest.run_type.value,
        "status": "success",
    }
    metrics.observe_histogram.reset_mock()

    ledger_entry = _make_ledger_entry(manifest)
    ledger_store.append(ledger_entry)

    assert metrics.increment_counter.call_count == 4
    manifest_zero, manifest_call, ledger_zero, ledger_call = (
        metrics.increment_counter.call_args_list
    )
    for measured_zero in (manifest_zero, ledger_zero):
        assert measured_zero.args[1] == 0
        assert measured_zero.args[2]["status"] == "failed"

    manifest_labels = manifest_call.args[2]
    assert manifest_call.args[0] == "bioetl_control_plane_manifest_writes_total"
    assert manifest_labels == {
        "pipeline": manifest.pipeline_name,
        "run_type": manifest.run_type.value,
        "status": "success",
    }

    ledger_labels = ledger_call.args[2]
    assert ledger_call.args[0] == "bioetl_control_plane_ledger_appends_total"
    assert ledger_labels == {
        "pipeline": manifest.pipeline_name,
        "event_type": "manifest_created",
        "status": "success",
    }
    ledger_histogram_call = metrics.observe_histogram.call_args
    assert ledger_histogram_call is not None
    assert ledger_histogram_call.args[0] == (
        "bioetl_control_plane_ledger_append_duration_seconds"
    )
    assert ledger_histogram_call.args[2] == {
        "pipeline": manifest.pipeline_name,
        "event_type": "manifest_created",
        "status": "success",
    }

    allowed_keys = {"pipeline", "run_type", "event_type", "status"}
    for call in metrics.increment_counter.call_args_list:
        label_keys = set(call.args[2].keys())
        assert label_keys.issubset(allowed_keys)


def test_control_plane_metrics_never_emit_forbidden_labels_or_values(
    tmp_path: Path,
) -> None:
    metrics = MagicMock(spec=MetricsPort)
    manifest_store = FileRunManifestStore(
        base_path=tmp_path / "manifests",
        metrics=metrics,
    )
    ledger_store = FileRunLedgerStore(
        base_path=tmp_path / "ledger",
        metrics=metrics,
    )

    manifest = _make_manifest()
    manifest_store.save(manifest)
    artifact_path = str(tmp_path / "output" / "silver" / "chembl" / "activity")
    entry = RunLedgerEntry(
        entry_id="entry-guard",
        manifest_id=manifest.manifest_id,
        run_id=manifest.run_id,
        event_type="artifact_published",
        occurred_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        status="published",
        dataset_ref="silver:chembl.activity@hash-123",
        lineage_fragment_id="silver:fragment-1",
        details={
            "_diagnostic": {"pipeline": manifest.pipeline_name},
            "artifact_path": artifact_path,
            "source_batch_id": "batch-123",
            "dataset_hash": "hash-123",
        },
    )
    ledger_store.append(entry)

    assert manifest_store.get(manifest.manifest_id) == manifest
    assert manifest_store.get_by_run_id(manifest.run_id) == manifest

    manifest_entries = ledger_store.list_entries(manifest.manifest_id)
    run_entries = ledger_store.list_entries_by_run_id(manifest.run_id)
    assert len(manifest_entries) == 1
    assert len(run_entries) == 1
    for loaded_entry in (manifest_entries[0], run_entries[0]):
        assert loaded_entry.entry_id == entry.entry_id
        assert loaded_entry.manifest_id == entry.manifest_id
        assert loaded_entry.run_id == entry.run_id
        assert loaded_entry.event_type == entry.event_type
        assert loaded_entry.status == entry.status

    forbidden_keys = {
        "run_id",
        "manifest_id",
        "artifact_path",
        "path",
        "dataset_hash",
        "source_batch_id",
    }
    forbidden_values = {
        str(manifest.run_id),
        manifest.manifest_id,
        artifact_path,
        "hash-123",
        "batch-123",
        "silver:chembl.activity@hash-123",
    }
    allowed_keys_by_metric = {
        "bioetl_control_plane_manifest_writes_total": {
            "pipeline",
            "run_type",
            "status",
        },
        "bioetl_control_plane_manifest_write_duration_seconds": {
            "pipeline",
            "run_type",
            "status",
        },
        "bioetl_control_plane_ledger_appends_total": {
            "pipeline",
            "event_type",
            "status",
        },
        "bioetl_control_plane_ledger_append_duration_seconds": {
            "pipeline",
            "event_type",
            "status",
        },
        "bioetl_control_plane_reads_total": {"store", "operation", "status"},
        "bioetl_control_plane_read_duration_seconds": {
            "store",
            "operation",
            "status",
        },
    }

    def _assert_labels(metric_name: str, labels: dict[str, object]) -> None:
        assert set(labels).issubset(allowed_keys_by_metric[metric_name])
        assert forbidden_keys.isdisjoint(labels)
        for value in labels.values():
            rendered = str(value)
            assert rendered not in forbidden_values
            assert not rendered.startswith(str(tmp_path))

    for call in metrics.increment_counter.call_args_list:
        metric_name = call.args[0]
        labels = call.args[2]
        assert metric_name in allowed_keys_by_metric
        _assert_labels(metric_name, labels)

    for call in metrics.observe_histogram.call_args_list:
        metric_name = call.args[0]
        labels = call.args[2]
        assert metric_name in allowed_keys_by_metric
        _assert_labels(metric_name, labels)
