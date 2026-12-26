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
"""Unit tests for file-backed run-manifest storage."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

import pytest

import bioetl.infrastructure.control_plane.file_run_manifest_store as manifest_store_module
from bioetl.domain.control_plane import (
    RunArtifactRef,
    RunCodeProvenance,
    RunInputSnapshotRef,
    RunManifest,
    RunSourceRef,
)
from bioetl.domain.exceptions import StorageError
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.control_plane import (
    FileRunManifestStore,
    RunManifestStoreCorruptionError,
)
from bioetl.infrastructure.control_plane._run_manifest_scope_index import (
    latest_scope_catalog_path,
)
from bioetl.infrastructure.storage.file_metadata_index import file_stat_signature
from tests.helpers.deterministic_ids import deterministic_uuid_from_callsite
from tests.unit.application.services.run_manifest_test_support import (
    make_run_manifest,
)


pytestmark = pytest.mark.unit


def test_repeated_catalog_decodes_identical_contents_once(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path)
    manifest = make_run_manifest(manifest_id="decode-reuse")
    store.save(manifest)
    manifest_store_module._decode_manifest.cache_clear()
    assert store.list_all() == store.list_all() == (manifest,)
    stats = manifest_store_module._decode_manifest.cache_info()
    assert stats.misses == 1
    assert stats.hits == 0


@pytest.mark.parametrize("fail", [False, True])
def test_concurrent_catalog_callers_share_inflight_scan_and_retry_after_error(
    tmp_path, monkeypatch, fail
) -> None:
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event

    from bioetl.infrastructure.control_plane import (
        _run_manifest_catalog_reader as reader,
    )

    store = FileRunManifestStore(base_path=tmp_path)
    manifest = make_run_manifest(manifest_id="shared-catalog")
    store.save(manifest)
    original = reader._catalog_signature
    started, waiting, release = Event(), Event(), Event()
    signatures = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            waiting.set()
            return super().result(timeout)

    def controlled_scan(*args):
        signatures.append(1)
        if len(signatures) == 1:
            started.set()
            assert release.wait(5)
            if fail:
                raise OSError("catalog unreadable")
        return original(*args)

    monkeypatch.setattr(reader, "Future", ObservedFuture)
    monkeypatch.setattr(reader, "_catalog_signature", controlled_scan)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(store.list_all)
        try:
            assert started.wait(5)
            second = executor.submit(store.list_all)
            assert waiting.wait(5)
        finally:
            release.set()
        for result in (first, second):
            if fail:
                with pytest.raises(OSError, match="catalog unreadable"):
                    result.result(5)
            else:
                assert result.result(5) == (manifest,)
    assert len(signatures) == (1 if fail else 2)
    assert store.list_all() == (manifest,)
    assert len(signatures) == 3
    (tmp_path / f"{manifest.manifest_id}.json").unlink()
    (tmp_path / "_by_run_id" / f"{manifest.run_id}.txt").unlink()
    assert store.list_all() == ()
    assert len(signatures) == 5


def test_catalog_reuses_only_unchanged_verified_files(tmp_path, monkeypatch) -> None:
    store = FileRunManifestStore(base_path=tmp_path)
    first = make_run_manifest(manifest_id="cached-a")
    second = make_run_manifest(
        manifest_id="cached-b",
        run_id=RunID(deterministic_uuid_from_callsite("catalog-cached-b")),
    )
    store.save(first)
    store.save(second)
    assert {m.manifest_id for m in store.list_all()} == {
        first.manifest_id,
        second.manifest_id,
    }
    read = FileRunManifestStore._read_catalog_manifest_file
    calls = []

    def tracked(self, manifest_id, expected):
        calls.append(manifest_id)
        return read(self, manifest_id, expected)

    monkeypatch.setattr(FileRunManifestStore, "_read_catalog_manifest_file", tracked)
    assert {m.manifest_id for m in store.list_all()} == {
        first.manifest_id,
        second.manifest_id,
    }
    assert not calls

    file = tmp_path / "cached-b.json"
    payload = json.loads(file.read_text(encoding="utf-8"))
    payload["entity"] = "changed-entity"
    file.write_text(json.dumps(payload), encoding="utf-8")
    assert (
        next(m for m in store.list_all() if m.manifest_id == "cached-b").entity
        == "changed-entity"
    )
    assert calls == ["cached-b"]

    # Even when every manifest file is unchanged, pointer drift must fail closed.
    index = tmp_path / "_by_run_id" / f"{second.run_id}.txt"
    index.write_text("foreign-manifest", encoding="utf-8")
    with pytest.raises(RunManifestStoreCorruptionError):
        store.list_all()
    index.write_text(second.manifest_id, encoding="utf-8")
    assert len(store.list_all()) == 2

    file.write_text("{invalid", encoding="utf-8")
    with pytest.raises(ValueError):
        store.list_all()


def test_persisted_catalog_index_is_revalidated_by_a_new_store(
    tmp_path, monkeypatch
) -> None:
    base = tmp_path / "manifests"
    index_path = tmp_path / "index" / "catalog.jsonl.gz"
    store = FileRunManifestStore(base, catalog_index_path=index_path)
    first = make_run_manifest(manifest_id="persisted-a")
    second = make_run_manifest(
        manifest_id="persisted-b",
        run_id=RunID(deterministic_uuid_from_callsite("catalog-persisted-b")),
    )
    store.save(first)
    store.save(second)
    expected = store.list_all()
    assert index_path.is_file()
    read = FileRunManifestStore._read_catalog_manifest_file
    reads = []

    def tracked(self, manifest_id, expected_signature):
        reads.append(manifest_id)
        return read(self, manifest_id, expected_signature)

    monkeypatch.setattr(FileRunManifestStore, "_read_catalog_manifest_file", tracked)
    assert (
        FileRunManifestStore(base, catalog_index_path=index_path).list_all() == expected
    )
    assert not reads
    file = base / "persisted-b.json"
    payload = json.loads(file.read_text(encoding="utf-8"))
    payload["entity"] = "modified-after-restart"
    file.write_text(json.dumps(payload), encoding="utf-8")
    refreshed = FileRunManifestStore(base, catalog_index_path=index_path).list_all()
    assert reads == ["persisted-b"]
    assert (
        next(m for m in refreshed if m.manifest_id == "persisted-b").entity
        == "modified-after-restart"
    )

    # A valid persisted projection cannot mask a missing or foreign pointer.
    pointer = base / "_by_run_id" / f"{first.run_id}.txt"
    pointer.unlink()
    with pytest.raises(RunManifestStoreCorruptionError):
        FileRunManifestStore(base, catalog_index_path=index_path).list_all()
    pointer.write_text(first.manifest_id, encoding="utf-8")
    reads.clear()

    # A damaged derived index is discarded and the authoritative files reread.
    index_path.write_bytes(b"not a valid gzip index")
    assert (
        FileRunManifestStore(base, catalog_index_path=index_path).list_all()
        == refreshed
    )
    assert sorted(reads) == ["persisted-a", "persisted-b"]


@pytest.mark.parametrize("directory", ("", "_by_run_id"))
def test_catalog_propagates_directory_enumeration_failure(
    tmp_path, monkeypatch, directory
) -> None:
    base = tmp_path / "manifest"
    index = tmp_path / "catalog.jsonl.gz"
    store = FileRunManifestStore(base, catalog_index_path=index)
    manifest = make_run_manifest(manifest_id="permission-denied")
    store.save(manifest)
    assert store.list_all() == (manifest,)
    previous = index.read_bytes()
    iterdir = Path.iterdir

    def denied(path):
        if path == base / directory:
            raise PermissionError("catalog directory unreadable")
        return iterdir(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "iterdir", denied)
        with pytest.raises(PermissionError, match="catalog directory unreadable"):
            store.list_all()
        with pytest.raises(PermissionError, match="catalog directory unreadable"):
            FileRunManifestStore(base, catalog_index_path=index).list_all()
    assert index.read_bytes() == previous
    assert store.list_all() == (manifest,)


def test_unwritable_derived_index_preserves_successful_read_metric(
    tmp_path, monkeypatch
) -> None:
    from bioetl.infrastructure.control_plane import _run_manifest_catalog_reader

    logger, metrics = MagicMock(), MagicMock()
    store = FileRunManifestStore(
        tmp_path / "manifest",
        metrics=metrics,
        catalog_index_path=tmp_path / "index.jsonl.gz",
        catalog_logger=logger,
    )
    manifest = make_run_manifest(manifest_id="catalog-index-unwritable")
    store.save(manifest)
    metrics.reset_mock()

    def denied(*args, **kwargs):
        raise PermissionError("derived index unwritable")

    monkeypatch.setattr(_run_manifest_catalog_reader, "save_catalog_index", denied)
    assert store.list_all() == (manifest,)
    logger.warning.assert_called_once_with("manifest_catalog_index_unwritable")
    metrics.increment_counter.assert_called_once_with(
        "bioetl_control_plane_reads_total",
        1,
        {"store": "manifest", "operation": "list_all", "status": "success"},
    )


def test_semantically_invalid_persisted_index_rebuilds_from_source(tmp_path) -> None:
    from dataclasses import replace

    from bioetl.infrastructure.control_plane._run_manifest_catalog_index import (
        CatalogSnapshot,
        load_catalog_index,
        save_catalog_index,
    )

    base = tmp_path / "manifests"
    index = tmp_path / "catalog.jsonl.gz"
    store = FileRunManifestStore(base, catalog_index_path=index)
    manifest = make_run_manifest(manifest_id="semantic-index")
    store.save(manifest)
    assert store.list_all() == (manifest,)
    original = load_catalog_index(index, base)
    invalid = replace(
        manifest, run_id=RunID(deterministic_uuid_from_callsite("invalid-index-run"))
    )
    save_catalog_index(
        index,
        base,
        CatalogSnapshot(
            original.signature, {manifest.manifest_id: invalid}, (invalid,)
        ),
    )
    assert FileRunManifestStore(base, catalog_index_path=index).list_all() == (
        manifest,
    )
    assert load_catalog_index(index, base).by_file == {manifest.manifest_id: manifest}


def test_catalog_revalidates_concurrent_publication_and_removal(
    tmp_path, monkeypatch
) -> None:
    store = FileRunManifestStore(tmp_path)
    first = make_run_manifest(manifest_id="publication-first")
    second = make_run_manifest(
        manifest_id="publication-second",
        run_id=RunID(deterministic_uuid_from_callsite("publication-second")),
    )
    store.save(first)
    read = FileRunManifestStore._read_catalog_manifest_file
    published = False

    def publish_during_read(self, manifest_id, signature):
        nonlocal published
        result = read(self, manifest_id, signature)
        if not published:
            published = True
            store.save(second)
        return result

    monkeypatch.setattr(
        FileRunManifestStore, "_read_catalog_manifest_file", publish_during_read
    )
    assert {m.manifest_id for m in store.list_all()} == {
        first.manifest_id,
        second.manifest_id,
    }
    (tmp_path / f"{second.manifest_id}.json").unlink()
    (tmp_path / "_by_run_id" / f"{second.run_id}.txt").unlink()
    assert store.list_all() == (first,)


def test_cached_manifest_still_checks_content_and_run_index(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path)
    manifest = make_run_manifest(manifest_id="decode-validation")
    store.save(manifest)
    assert store.get(manifest.manifest_id) == manifest
    index = tmp_path / "_by_run_id" / f"{manifest.run_id}.txt"
    index.write_text("wrong-manifest", encoding="utf-8")
    with pytest.raises(RunManifestStoreCorruptionError):
        store.get(manifest.manifest_id)
    index.write_text(manifest.manifest_id, encoding="utf-8")
    path = tmp_path / f"{manifest.manifest_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["pipeline_name"] = "changed_pipeline"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert store.get(manifest.manifest_id).pipeline_name == "changed_pipeline"
    path.write_text("{invalid", encoding="utf-8")
    with pytest.raises(ValueError):
        store.get(manifest.manifest_id)
    path.unlink()
    assert store.get(manifest.manifest_id) is None


def test_manifest_catalog_does_not_parse_contract_evidence_sidecars(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path)
    manifest = make_run_manifest(manifest_id="with-sidecar")
    store.save(manifest)
    (tmp_path / "with-sidecar.contract-evidence.json").write_text(
        '{"schema_version":"contract_evidence_v1","manifest_id":"with-sidecar"}',
        encoding="utf-8",
    )
    assert store.list_all() == (manifest,)
    assert store.get_by_run_id(manifest.run_id) == manifest


def test_manifest_catalog_overlaps_bounded_reads_without_reordering(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Slow independent reads overlap without changing catalog order or validation."""
    from threading import Barrier, Lock

    store = FileRunManifestStore(base_path=tmp_path)
    from bioetl.infrastructure.control_plane._run_manifest_catalog_reader import (
        MANIFEST_READ_WORKERS,
    )

    expected = tuple(
        make_run_manifest(
            manifest_id=f"parallel-{index:02d}",
            run_id=RunID(deterministic_uuid_from_callsite(f"parallel-{index}")),
        )
        for index in range(MANIFEST_READ_WORKERS * 2)
    )
    for manifest in reversed(expected):
        store.save(manifest)
    read = FileRunManifestStore._read_catalog_manifest_file
    barrier, lock = Barrier(MANIFEST_READ_WORKERS, timeout=5), Lock()
    active = peak = 0

    def synchronized_read(self, manifest_id, expected_signature):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            barrier.wait()
            return read(self, manifest_id, expected_signature)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(
        FileRunManifestStore, "_read_catalog_manifest_file", synchronized_read
    )
    assert store.list_all() == expected
    assert peak == MANIFEST_READ_WORKERS


def test_file_store_round_trips_manifest_by_id_and_run_id(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    run_id = RunID(deterministic_uuid_from_callsite("replay-sensitive"))
    manifest = RunManifest(
        manifest_id="manifest-1",
        execution_fingerprint="fingerprint-1",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={"limit": 100},
        runtime_config={"run_type": "incremental"},
        resolved_config={"provider": "chembl", "entity_type": "activity"},
        code_provenance=RunCodeProvenance(
            pipeline_version="1.0.0",
            git_commit="abc1234",
            config_hash="deadbeef",
        ),
        source_refs=(
            RunSourceRef(
                provider="chembl",
                entity="activity",
                pipeline_name="chembl_activity",
                input_snapshots=(
                    RunInputSnapshotRef(
                        snapshot_id="snapshot-1",
                        content_hash="hash-1",
                        immutable_uri="s3://bioetl-snapshots/chembl/activity/1.jsonl",
                        storage_provider="s3",
                        object_bucket="bioetl-snapshots",
                        object_key="chembl/activity/1.jsonl",
                        object_version_id="version-1",
                        etag='"etag-1"',
                    ),
                ),
            ),
        ),
        planned_artifacts=(
            RunArtifactRef(layer="bronze", path="data/output/bronze/chembl/activity"),
        ),
    )

    store.save(manifest)

    assert store.get("manifest-1") == manifest
    assert store.get_by_run_id(run_id) == manifest


def test_file_store_emits_manifest_write_metric(tmp_path) -> None:
    metrics = MagicMock()
    store = FileRunManifestStore(
        base_path=tmp_path / "run_manifest",
        metrics=metrics,
    )
    manifest = RunManifest(
        manifest_id="manifest-2",
        execution_fingerprint="fingerprint-2",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(manifest)

    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_manifest_writes_total",
        1,
        {
            "pipeline": "chembl_activity",
            "run_type": "incremental",
            "status": "success",
        },
    )
    metrics.observe_histogram.assert_called_once()
    args, kwargs = metrics.observe_histogram.call_args
    assert args[0] == "bioetl_control_plane_manifest_write_duration_seconds"
    assert isinstance(args[1], float)
    assert args[2] == {
        "pipeline": "chembl_activity",
        "run_type": "incremental",
        "status": "success",
    }
    assert kwargs == {}


def test_file_store_emits_manifest_read_metric_on_get_success(tmp_path) -> None:
    metrics = MagicMock()
    store = FileRunManifestStore(
        base_path=tmp_path / "run_manifest",
        metrics=metrics,
    )
    run_id = RunID(deterministic_uuid_from_callsite("replay-sensitive"))
    manifest = RunManifest(
        manifest_id="manifest-3",
        execution_fingerprint="fingerprint-3",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(manifest)
    metrics.reset_mock()

    assert store.get("manifest-3") == manifest

    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_reads_total",
        1,
        {
            "store": "manifest",
            "operation": "get",
            "status": "success",
        },
    )
    metrics.observe_histogram.assert_called_once()
    args, kwargs = metrics.observe_histogram.call_args
    assert args[0] == "bioetl_control_plane_read_duration_seconds"
    assert isinstance(args[1], float)
    assert args[2] == {
        "store": "manifest",
        "operation": "get",
        "status": "success",
    }
    assert kwargs == {}


def test_file_store_emits_manifest_read_metric_on_get_failure(tmp_path) -> None:
    metrics = MagicMock()
    store = FileRunManifestStore(
        base_path=tmp_path / "run_manifest",
        metrics=metrics,
    )
    manifest_path = store.base_path / "broken.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{not-json", encoding="utf-8")

    try:
        store.get("broken")
    except ValueError:
        pass
    else:
        raise AssertionError("Expected malformed manifest payload to raise ValueError")

    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_reads_total",
        1,
        {
            "store": "manifest",
            "operation": "get",
            "status": "failed",
        },
    )
    metrics.observe_histogram.assert_called_once()


def test_file_store_lists_all_manifests_in_deterministic_order(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    older = RunManifest(
        manifest_id="manifest-b",
        execution_fingerprint="fingerprint-b",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )
    newer = RunManifest(
        manifest_id="manifest-a",
        execution_fingerprint="fingerprint-a",
        schema_version="1.0",
        created_at=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(newer)
    store.save(older)

    assert tuple(manifest.manifest_id for manifest in store.list_all()) == (
        "manifest-b",
        "manifest-a",
    )


def test_file_store_rolls_back_manifest_when_run_index_write_fails(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = MagicMock()
    store = FileRunManifestStore(
        base_path=tmp_path / "run_manifest",
        metrics=metrics,
    )
    manifest = RunManifest(
        manifest_id="manifest-rollback",
        execution_fingerprint="fingerprint-rollback",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )
    original_atomic_write_text = manifest_store_module.atomic_write_text
    call_count = {"value": 0}

    def _fail_on_index_write(path, text, encoding="utf-8") -> None:
        call_count["value"] += 1
        if call_count["value"] == 1:
            original_atomic_write_text(path, text, encoding=encoding)
            return
        raise OSError("run index write failed")

    monkeypatch.setattr(
        "bioetl.infrastructure.control_plane.file_run_manifest_store.atomic_write_text",
        _fail_on_index_write,
    )

    with pytest.raises(StorageError) as exc_info:
        store.save(manifest)

    assert "Run manifest save failed" in str(exc_info.value)
    assert store.get(manifest.manifest_id) is None
    assert store.get_by_run_id(manifest.run_id) is None
    assert not (store.base_path / f"{manifest.manifest_id}.json").exists()
    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_manifest_writes_total",
        1,
        {
            "pipeline": "chembl_activity",
            "run_type": "incremental",
            "status": "failed",
        },
    )
    write_duration_calls = [
        call
        for call in metrics.observe_histogram.call_args_list
        if call.args[0] == "bioetl_control_plane_manifest_write_duration_seconds"
    ]
    assert len(write_duration_calls) == 1
    args, kwargs = write_duration_calls[0]
    assert isinstance(args[1], float)
    assert args[2] == {
        "pipeline": "chembl_activity",
        "run_type": "incremental",
        "status": "failed",
    }
    assert kwargs == {}


def test_file_store_reports_orphan_manifest_without_run_index(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    run_id = RunID(deterministic_uuid_from_callsite("replay-sensitive"))
    manifest = RunManifest(
        manifest_id="manifest-orphan",
        execution_fingerprint="fingerprint-orphan",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )
    store.base_path.mkdir(parents=True, exist_ok=True)
    (store.base_path / f"{manifest.manifest_id}.json").write_text(
        json.dumps(manifest.to_dict(), sort_keys=True),
        encoding="utf-8",
    )

    with pytest.raises(RunManifestStoreCorruptionError, match="index corruption"):
        store.get(manifest.manifest_id)
    assert store.get_by_run_id(run_id) is None


def test_file_store_reports_mismatched_run_index(tmp_path) -> None:
    metrics = MagicMock()
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest", metrics=metrics)
    run_id = RunID(deterministic_uuid_from_callsite("replay-sensitive"))
    manifest = RunManifest(
        manifest_id="manifest-indexed",
        execution_fingerprint="fingerprint-indexed",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )
    store.save(manifest)
    metrics.reset_mock()
    run_index_path = store.base_path / "_by_run_id" / f"{run_id}.txt"
    run_index_path.write_text("manifest-other", encoding="utf-8")

    with pytest.raises(RunManifestStoreCorruptionError, match="manifest-other"):
        store.get(manifest.manifest_id)
    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_reads_total",
        1,
        {
            "store": "manifest",
            "operation": "get",
            "status": "failed",
        },
    )
    metrics.observe_histogram.assert_called_once()
    metrics.reset_mock()

    with pytest.raises(RunManifestStoreCorruptionError, match="missing manifest"):
        store.get_by_run_id(run_id)
    metrics.increment_counter.assert_any_call(
        "bioetl_control_plane_reads_total",
        1,
        {
            "store": "manifest",
            "operation": "get_by_run_id",
            "status": "failed",
        },
    )
    metrics.observe_histogram.assert_called_once()


def test_file_store_fails_closed_on_run_id_manifest_collision(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    run_id = RunID(deterministic_uuid_from_callsite("replay-sensitive"))
    original = RunManifest(
        manifest_id="manifest-original",
        execution_fingerprint="fingerprint-original",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )
    conflicting = RunManifest(
        manifest_id="manifest-conflicting",
        execution_fingerprint="fingerprint-conflicting",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=run_id,
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(original)

    with pytest.raises(StorageError) as exc_info:
        store.save(conflicting)

    assert "Run manifest save failed" in str(exc_info.value)
    assert "already mapped to a different manifest_id" in str(exc_info.value)
    assert store.get(original.manifest_id) == original
    assert store.get_by_run_id(run_id) == original
    assert store.get(conflicting.manifest_id) is None
    assert not (store.base_path / f"{conflicting.manifest_id}.json").exists()
    run_index_path = store.base_path / "_by_run_id" / f"{run_id}.txt"
    assert run_index_path.read_text(encoding="utf-8").strip() == original.manifest_id


def test_file_store_allows_idempotent_retry_for_same_run_id_mapping(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = RunManifest(
        manifest_id="manifest-retry",
        execution_fingerprint="fingerprint-retry",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(manifest)
    store.save(manifest)

    assert store.get(manifest.manifest_id) == manifest
    assert store.get_by_run_id(manifest.run_id) == manifest


def test_file_store_assert_saved_checks_materialized_paths(tmp_path) -> None:
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = RunManifest(
        manifest_id="manifest-fast-post-save",
        execution_fingerprint="fingerprint-fast-post-save",
        schema_version="1.0",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        run_id=RunID(deterministic_uuid_from_callsite("replay-sensitive")),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_activity",
        provider="chembl",
        entity="activity",
        launch_context={},
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )

    store.save(manifest)

    store.assert_saved(manifest)

    (store.base_path / "_by_run_id" / f"{manifest.run_id}.txt").unlink()
    with pytest.raises(RuntimeError, match="run_id index is not materialized"):
        store.assert_saved(manifest)


@pytest.mark.parametrize(
    ("missing_path", "message"),
    [
        ("manifest", "manifest file is not materialized"),
        ("scope", "latest-scope index is not materialized"),
        ("catalog", "latest-scope catalog is not materialized"),
    ],
)
def test_file_store_assert_saved_fails_for_each_control_plane_anchor(
    tmp_path,
    missing_path: str,
    message: str,
) -> None:
    """Post-save validation checks every materialized identity/index anchor."""
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = make_run_manifest(manifest_id=f"manifest-missing-{missing_path}")
    store.save(manifest)
    paths = {
        "manifest": store.base_path / f"{manifest.manifest_id}.json",
        "scope": store._latest_scope_index_path(
            manifest.pipeline_name,
            manifest.run_type,
        ),
        "catalog": latest_scope_catalog_path(store.base_path),
    }
    paths[missing_path].unlink()

    with pytest.raises(RuntimeError, match=message):
        store.assert_saved(manifest)


def test_file_store_rejects_run_index_pointing_to_other_run(tmp_path) -> None:
    """A run-id index cannot reuse a valid manifest belonging to another run."""
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = make_run_manifest(manifest_id="manifest-other-run")
    requested_run_id = RunID(deterministic_uuid_from_callsite("requested-run"))
    store.save(manifest)
    requested_index = store.base_path / "_by_run_id" / f"{requested_run_id}.txt"
    requested_index.write_text(manifest.manifest_id, encoding="utf-8")

    with pytest.raises(RunManifestStoreCorruptionError, match="not requested run_id"):
        store.get_by_run_id(requested_run_id)


def test_file_store_list_all_reports_empty_and_non_object_catalog_entries(
    tmp_path,
) -> None:
    """Catalog enumeration distinguishes an empty store from corrupt JSON objects."""
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    assert store.list_all() == ()

    store.base_path.mkdir(parents=True)
    (store.base_path / "not-an-object.json").write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="must be a JSON object"):
        store.list_all()


def test_read_path_needs_no_existence_precheck(tmp_path, monkeypatch) -> None:
    """Read-path loads resolve missing files via FileNotFoundError, not exists()."""
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = make_run_manifest(manifest_id="manifest-no-precheck")
    store.save(manifest)
    absent_run_id = RunID(UUID("00000000-0000-0000-0000-000000000000"))

    def _forbid_precheck(self) -> bool:
        raise AssertionError("read-path must not probe file existence")

    monkeypatch.setattr(Path, "exists", _forbid_precheck)
    assert store._load_manifest(manifest.manifest_id) == manifest
    assert store._load_manifest("manifest-absent") is None
    assert store._load_manifest_id_for_run_id(manifest.run_id) == manifest.manifest_id
    assert store._load_manifest_id_for_run_id(absent_run_id) is None


def test_read_path_raises_on_corrupt_manifest_payload(tmp_path) -> None:
    """Corrupt manifest JSON stays an error, never a silent catalog skip."""
    store = FileRunManifestStore(base_path=tmp_path / "run_manifest")
    manifest = make_run_manifest(manifest_id="manifest-corrupt")
    store.save(manifest)
    (store.base_path / "manifest-corrupt.json").write_text(
        "{not json", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="property name"):
        store._load_manifest("manifest-corrupt")


def test_catalog_read_tolerates_only_windows_creation_time_rounding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileRunManifestStore(base_path=tmp_path)
    manifest = make_run_manifest(manifest_id="catalog-precision")
    store.save(manifest)
    path = tmp_path / f"{manifest.manifest_id}.json"
    signature = file_stat_signature(path.stat())
    rounded = (*signature[:4], signature[4] + 1, signature[5])
    monkeypatch.setattr(manifest_store_module, "os_name", "nt")
    assert store._read_catalog_manifest_file(manifest.manifest_id, rounded) == manifest
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(OSError, match="Run manifest changed during catalog read"):
        store._read_catalog_manifest_file(manifest.manifest_id, rounded)
