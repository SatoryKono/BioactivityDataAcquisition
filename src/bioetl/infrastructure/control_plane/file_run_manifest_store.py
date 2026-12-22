"""File-backed run-manifest persistence."""

from __future__ import annotations

import json
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from functools import lru_cache
from os import fstat
from os import name as os_name
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import TYPE_CHECKING, override

from bioetl.domain.control_plane import RunManifest
from bioetl.domain.ports import RunManifestPort
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.control_plane._file_run_manifest_persistence import (
    assert_manifest_persisted,
    persist_manifest,
)
from bioetl.infrastructure.control_plane._file_run_manifest_persistence import (
    restore_predecessor_publication as _restore_predecessor_publication,
)
from bioetl.infrastructure.control_plane._raw_run_manifest_inspection import (
    RawRunManifestInspectionMixin,
)
from bioetl.infrastructure.control_plane._read_metrics import (
    emit_control_plane_read_metrics,
)
from bioetl.infrastructure.control_plane._run_manifest_catalog_reader import (
    MANIFEST_READ_WORKERS,
    RunManifestCatalogReader,
)
from bioetl.infrastructure.control_plane._run_manifest_scope_index import (
    LatestScopeIndexCatalog,
    latest_scope_catalog_path,
    latest_scope_index_path,
    load_latest_scope_catalog,
    load_latest_scope_index,
    restore_optional_text,
    write_latest_scope_index,
)
from bioetl.infrastructure.control_plane._run_manifest_scope_rebuild import (
    plan_latest_scope_index_rebuild,
)
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    ReplayObjectVerifier,
)
from bioetl.infrastructure.storage.atomic import atomic_write_text
from bioetl.infrastructure.storage.file_metadata_index import (
    FileStatSignature,
    catalog_text_index,
    file_stat_signature,
)

__all__ = ["FileRunManifestStore", "RunManifestStoreCorruptionError"]

_MANIFEST_READ_WORKERS = MANIFEST_READ_WORKERS


@lru_cache(maxsize=1024)
def _decode_manifest(raw: str) -> RunManifest:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Manifest payload must be a JSON object")
    return RunManifest.from_dict(payload)


def _manifest_is_predecessor_of_indexed(
    base_path: Path,
    manifest_id: str,
    indexed_manifest_id: str,
    *,
    run_id: RunID,
    pipeline_name: str,
    run_type: RunType,
) -> bool:
    """Return whether ``manifest_id`` precedes the indexed manifest.

    A record that is no longer current stays readable by ID when the
    indexed manifest links back through ``predecessor_manifest_id``
    (#12014). Cycles, missing files, and mismatched run identities are not
    predecessors.
    """
    seen: set[str] = set()
    cursor: str | None = indexed_manifest_id
    while cursor is not None and cursor not in seen:
        seen.add(cursor)
        try:
            raw = catalog_text_index.read(base_path / f"{cursor}.json")
        except FileNotFoundError:
            return False
        manifest = _decode_manifest(raw)
        if (
            manifest.run_id != run_id
            or manifest.pipeline_name != pipeline_name
            or manifest.run_type != run_type
        ):
            return False
        cursor = manifest.predecessor_manifest_id
        if cursor == manifest_id:
            return True
    return False


class RunManifestStoreCorruptionError(ValueError):
    """Raised when manifest files and run-id indexes disagree."""


if TYPE_CHECKING:
    from bioetl.domain.ports import MetricsPort


def _load_latest_scope_manifest(
    store: FileRunManifestStore,
    pipeline_name: str,
    run_type: RunType,
) -> RunManifest | None:
    index_path = store._latest_scope_index_path(pipeline_name, run_type)
    try:
        record = load_latest_scope_index(
            index_path,
            pipeline_name=pipeline_name,
            run_type=run_type,
        )
    except (OSError, TypeError, ValueError) as error:
        raise RunManifestStoreCorruptionError(
            f"Run manifest latest-scope index corruption: cannot load '{index_path}'"
        ) from error
    if record is None:
        return None
    manifest = store._load_manifest(record.manifest_id)
    if manifest is None:
        raise RunManifestStoreCorruptionError(
            "Run manifest latest-scope index corruption: index points to "
            f"missing manifest file '{record.manifest_id}'"
        )
    if manifest.pipeline_name != pipeline_name or manifest.run_type != run_type:
        raise RunManifestStoreCorruptionError(
            "Run manifest latest-scope index corruption: indexed manifest "
            f"'{manifest.manifest_id}' belongs to scope "
            f"'{manifest.pipeline_name}/{manifest.run_type.value}', not "
            f"'{pipeline_name}/{run_type.value}'"
        )
    return manifest


@dataclass(slots=True)
class FileRunManifestStore(RawRunManifestInspectionMixin, RunManifestPort):
    """Persist manifests as JSON files under the control-plane output tree."""

    base_path: Path
    metrics: MetricsPort | None = None
    replay_object_verifier: ReplayObjectVerifier | None = None
    catalog_index_path: Path | None = None
    _catalog_reader: RunManifestCatalogReader = field(
        default_factory=RunManifestCatalogReader, init=False, repr=False, compare=False
    )
    _catalog_inflight: Future[tuple[RunManifest, ...]] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _catalog_inflight_lock: Lock = field(
        default_factory=Lock, init=False, repr=False, compare=False
    )

    def verify_replay_objects(self, manifest: RunManifest) -> dict[str, bool]:
        """Check saved objects against this manifest at read time."""
        if self.replay_object_verifier is None:
            return {}
        return self.replay_object_verifier.verify(manifest)

    def assert_saved(self, manifest: RunManifest) -> None:
        assert_manifest_persisted(self, manifest)

    @override
    def save(self, manifest: RunManifest) -> None:
        """Persist manifest JSON and run-id index."""
        persist_manifest(
            self,
            manifest,
            atomic_writer=atomic_write_text,
            scope_index_writer=write_latest_scope_index,
        )

    def restore_predecessor_publication(
        self,
        predecessor: RunManifest,
        successor_manifest_id: str,
    ) -> None:
        """Return current indexes to the predecessor and drop the successor."""
        _restore_predecessor_publication(
            self,
            predecessor=predecessor,
            successor_manifest_id=successor_manifest_id,
        )

    @override
    def get(self, manifest_id: str) -> RunManifest | None:
        """Load a manifest by identifier if present."""
        started_at = perf_counter()
        status = "success"
        try:
            manifest = self._load_manifest(manifest_id)
            if manifest is None:
                status = "miss"
                return None
            return manifest
        except (OSError, TypeError, ValueError):
            status = "failed"
            raise
        finally:
            emit_control_plane_read_metrics(
                self.metrics,
                store="manifest",
                operation="get",
                status=status,
                duration_seconds=perf_counter() - started_at,
            )

    @override
    def get_by_run_id(self, run_id: RunID) -> RunManifest | None:
        """Resolve run-id index to manifest identifier."""
        started_at = perf_counter()
        status = "success"
        try:
            manifest_id = self._load_manifest_id_for_run_id(run_id)
            if not manifest_id:
                status = "miss"
                return None
            manifest = self._load_manifest(manifest_id)
            if manifest is None:
                raise RunManifestStoreCorruptionError(
                    "Run manifest index corruption: run-id index points to "
                    f"missing manifest file '{manifest_id}' for run_id '{run_id}'"
                )
            if manifest.run_id != run_id:
                raise RunManifestStoreCorruptionError(
                    "Run manifest index corruption: indexed manifest "
                    f"'{manifest_id}' belongs to run_id '{manifest.run_id}', "
                    f"not requested run_id '{run_id}'"
                )
            return manifest
        except (OSError, TypeError, ValueError):
            status = "failed"
            raise
        finally:
            emit_control_plane_read_metrics(
                self.metrics,
                store="manifest",
                operation="get_by_run_id",
                status=status,
                duration_seconds=perf_counter() - started_at,
            )

    @override
    def get_latest_for_scope(
        self,
        pipeline_name: str,
        run_types: tuple[RunType, ...] = (),
    ) -> RunManifest | None:
        """Load the latest indexed manifest for one exact pipeline scope."""
        started_at = perf_counter()
        status = "success"
        try:
            bounded_run_types = tuple(
                sorted(set(run_types or tuple(RunType)), key=lambda item: item.value)
            )
            catalog = self._load_latest_scope_catalog()
            if catalog is None or not catalog.complete:
                status = "miss"
                return None
            candidates = tuple(
                manifest
                for run_type in bounded_run_types
                if (pipeline_name, run_type) in catalog.scopes
                for manifest in (
                    self._load_required_latest_scope_manifest(pipeline_name, run_type),
                )
            )
            if not candidates:
                status = "miss"
                return None
            return max(
                candidates,
                key=lambda manifest: (manifest.created_at, manifest.manifest_id),
            )
        except (OSError, TypeError, ValueError):
            status = "failed"
            raise
        finally:
            emit_control_plane_read_metrics(
                self.metrics,
                store="manifest",
                operation="get_latest_for_scope",
                status=status,
                duration_seconds=perf_counter() - started_at,
            )

    @override
    def list_all(self) -> tuple[RunManifest, ...]:
        """Enumerate every persisted manifest in deterministic order."""
        started_at = perf_counter()
        status = "success"
        try:
            with self._catalog_inflight_lock:
                scan = self._catalog_inflight
                leader = scan is None
                if scan is None:
                    scan = Future()
                    self._catalog_inflight = scan
            if leader:
                try:
                    with (
                        self._catalog_reader.lock,
                        ThreadPoolExecutor(
                            max_workers=_MANIFEST_READ_WORKERS
                        ) as executor,
                    ):
                        result = self._catalog_reader.read(
                            self.base_path,
                            lambda: (
                                self.base_path.glob("*.json"),
                                (self.base_path / "_by_run_id").glob("*.txt"),
                            ),
                            self._read_catalog_manifest_file,
                            self._validate_catalog_history,
                            executor,
                            self.catalog_index_path,
                        )
                    scan.set_result(result)
                except BaseException as error:
                    scan.set_exception(error)
                finally:
                    with self._catalog_inflight_lock:
                        self._catalog_inflight = None
            manifests = scan.result()
            if not manifests:
                status = "miss"
            return manifests
        except (OSError, TypeError, ValueError):
            status = "failed"
            raise
        finally:
            emit_control_plane_read_metrics(
                self.metrics,
                store="manifest",
                operation="list_all",
                status=status,
                duration_seconds=perf_counter() - started_at,
            )

    def plan_latest_scope_index_rebuild(self) -> dict[str, object]:
        """Build a deterministic, read-only rebuild plan for legacy data."""
        return plan_latest_scope_index_rebuild(self)

    def _validate_catalog_history(self, history: dict[str, RunManifest]) -> None:
        first = next(iter(history.values()))
        indexed_id = self._load_manifest_id_for_run_id(first.run_id)
        tip = history.get(indexed_id) if indexed_id is not None else None
        if tip is None:
            # A concurrent publication can add a tip after directory enumeration.
            # Preserve the single-record path's validation against that on-disk tip.
            for manifest in history.values():
                self._validate_manifest_index(manifest, indexed_id)
            return
        current: RunManifest | None = tip
        visited: set[str] = set()
        while current is not None and current.manifest_id not in visited:
            if (
                current.pipeline_name != tip.pipeline_name
                or current.run_type != tip.run_type
            ):
                break
            visited.add(current.manifest_id)
            parent_id = current.predecessor_manifest_id
            current = history.get(parent_id) if parent_id else None
        for missing_id in history.keys() - visited:
            self._validate_manifest_index(history[missing_id], indexed_id)

    def _read_catalog_manifest_file(
        self, manifest_id: str, expected: FileStatSignature
    ) -> RunManifest:
        """Read the enumerated file once; the catalog reader revalidates all paths."""
        with (self.base_path / f"{manifest_id}.json").open(encoding="utf-8") as source:
            actual = file_stat_signature(fstat(source.fileno()))
            # Windows reports handle and path creation time at different precision.
            # The directory-level revalidation checks the complete path signature.
            if os_name == "nt":
                actual = (*actual[:4], expected[4], actual[5])
            if actual != expected:
                raise OSError("Run manifest changed during catalog read")
            return _decode_manifest(source.read())

    def _read_manifest_file(self, manifest_id: str) -> RunManifest | None:
        try:
            raw = catalog_text_index.read(self.base_path / f"{manifest_id}.json")
        except FileNotFoundError:
            return None
        return _decode_manifest(raw)

    def _load_manifest(self, manifest_id: str) -> RunManifest | None:
        """Load one manifest payload without emitting public lookup metrics."""
        manifest = self._read_manifest_file(manifest_id)
        if manifest is None:
            return None
        self._validate_manifest_index(
            manifest, self._load_manifest_id_for_run_id(manifest.run_id)
        )
        return manifest

    def _validate_manifest_index(
        self, manifest: RunManifest, indexed_manifest_id: str | None
    ) -> None:
        if indexed_manifest_id != manifest.manifest_id and (
            indexed_manifest_id is None
            or not _manifest_is_predecessor_of_indexed(
                self.base_path,
                manifest.manifest_id,
                indexed_manifest_id,
                run_id=manifest.run_id,
                pipeline_name=manifest.pipeline_name,
                run_type=manifest.run_type,
            )
        ):
            raise RunManifestStoreCorruptionError(
                "Run manifest index corruption: manifest file "
                f"'{manifest.manifest_id}' declares run_id '{manifest.run_id}' "
                f"but the run-id index maps to '{indexed_manifest_id}'"
            )

    def _load_manifest_id_for_run_id(self, run_id: RunID) -> str | None:
        """Return the indexed manifest identifier for one run when present."""
        run_index_path = self.base_path / "_by_run_id" / f"{run_id}.txt"
        try:
            manifest_id = catalog_text_index.read(run_index_path).strip()
        except FileNotFoundError:
            return None
        return manifest_id or None

    def _latest_scope_index_path(
        self,
        pipeline_name: str,
        run_type: RunType,
    ) -> Path:
        return latest_scope_index_path(self.base_path, pipeline_name, run_type)

    def _load_latest_scope_catalog(self) -> LatestScopeIndexCatalog | None:
        catalog_path = latest_scope_catalog_path(self.base_path)
        try:
            return load_latest_scope_catalog(catalog_path)
        except (OSError, TypeError, ValueError) as error:
            raise RunManifestStoreCorruptionError(
                "Run manifest latest-scope index corruption: "
                f"cannot load catalog '{catalog_path}'"
            ) from error

    def _load_latest_scope_manifest(
        self,
        pipeline_name: str,
        run_type: RunType,
    ) -> RunManifest | None:
        return _load_latest_scope_manifest(self, pipeline_name, run_type)

    def _load_required_latest_scope_manifest(
        self,
        pipeline_name: str,
        run_type: RunType,
    ) -> RunManifest:
        manifest = self._load_latest_scope_manifest(pipeline_name, run_type)
        if manifest is None:
            raise RunManifestStoreCorruptionError(
                "Run manifest latest-scope index corruption: catalog scope "
                f"'{pipeline_name}/{run_type.value}' has no pointer record"
            )
        return manifest

    @staticmethod
    def _restore_save_transaction(rollback_state: dict[Path, str | None]) -> None:
        """Best-effort restore of files changed by a failed save transaction."""
        for path, previous in reversed(tuple(rollback_state.items())):
            with suppress(OSError):
                restore_optional_text(path, previous)
