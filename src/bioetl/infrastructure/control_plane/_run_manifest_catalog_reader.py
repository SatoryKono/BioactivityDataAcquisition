"""Revalidate immutable manifest catalog contents without rereading unchanged files."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from stat import S_ISREG
from threading import Lock
from typing import TYPE_CHECKING
from zlib import error as ZlibError

from bioetl.domain.control_plane import RunManifest
from bioetl.domain.types import RunID
from bioetl.infrastructure.control_plane._run_manifest_catalog_index import (
    MAX_RETAINED_SOURCE_BYTES,
    CatalogSignature,
    CatalogSnapshot,
    load_catalog_index,
    save_catalog_index,
)
from bioetl.infrastructure.storage.atomic import AtomicWriteError
from bioetl.infrastructure.storage.file_metadata_index import (
    FileStatSignature,
    file_stat_signature,
)

if TYPE_CHECKING:
    from bioetl.domain.ports import LoggerPort

# Overlap independent reads across the bind mount; a single reader owns the
# catalog even when several dashboard routes request it concurrently.
MANIFEST_READ_WORKERS = 8


def _entry_signature(path: Path) -> tuple[str, FileStatSignature] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return (path.stem, file_stat_signature(info)) if S_ISREG(info.st_mode) else None


type CatalogPaths = tuple[Callable[[], Iterable[Path]], Callable[[], Iterable[Path]]]


def _signatures(
    paths: Callable[[], Iterable[Path]], suffix: str, executor: ThreadPoolExecutor
) -> dict[str, FileStatSignature]:
    try:
        entries = [
            path
            for path in paths()
            if path.match(f"*{suffix}")
            and not path.name.endswith(".contract-evidence.json")
        ]
    except FileNotFoundError:
        return {}
    return {
        result[0]: result[1]
        for result in executor.map(_entry_signature, entries)
        if result is not None
    }


def _catalog_signature(
    paths: CatalogPaths, executor: ThreadPoolExecutor
) -> CatalogSignature:
    manifests, indexes = paths
    return CatalogSignature(
        manifests=_signatures(manifests, ".json", executor),
        run_indexes=_signatures(indexes, ".txt", executor),
    )


def validate_catalog_history(
    history: dict[str, RunManifest],
    load_index: Callable[[RunID], str | None],
    validate: Callable[[RunManifest, str | None], None],
) -> None:
    """Validate each manifest against the indexed run's ancestry."""
    indexed_id = load_index(next(iter(history.values())).run_id)
    tip = history.get(indexed_id) if indexed_id is not None else None
    if tip is None:
        # A concurrent publication can add a tip after directory enumeration.
        for manifest in history.values():
            validate(manifest, indexed_id)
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
        validate(history[missing_id], indexed_id)


class RunManifestCatalogReader:
    """Publish one validated snapshot per store; never hide index or file errors.

    Every enumeration revalidates the directory membership and file signatures.
    Only changed manifests are parsed; the full run-id/ancestry validation still
    runs when the source changes. An optional persisted index is revalidated
    before reuse by a new process.
    """

    def __init__(self, logger: LoggerPort | None = None) -> None:
        self._lock = Lock()
        self._in_flight: Future[tuple[RunManifest, ...]] | None = None
        self._snapshot: CatalogSnapshot | None = None
        self._logger = logger

    def read(
        self,
        base_path: Path,
        paths: CatalogPaths,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        executor: ThreadPoolExecutor,
        index_path: Path | None = None,
    ) -> tuple[RunManifest, ...]:
        """Join an overlapping scan; completed scans always revalidate source."""
        with self._lock:
            pending = self._in_flight
            if pending is None:
                pending = Future()
                self._in_flight = pending
                owner = True
            else:
                owner = False
        if not owner:
            return pending.result()
        try:
            result = self._read_checked(
                base_path, paths, load, validate, executor, index_path
            )
        except BaseException as exc:
            with self._lock:
                self._in_flight = None
                pending.set_exception(exc)
            raise
        with self._lock:
            self._in_flight = None
            pending.set_result(result)
        return result

    def _read_checked(
        self,
        base_path: Path,
        paths: CatalogPaths,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        executor: ThreadPoolExecutor,
        index_path: Path | None,
    ) -> tuple[RunManifest, ...]:
        """Invalidate the completed snapshot after a failed source read."""
        try:
            return self._read_stable(
                base_path, paths, load, validate, executor, index_path
            )
        except (OSError, TypeError, ValueError):
            self._snapshot = None
            raise

    def _read_stable(
        self,
        base_path: Path,
        paths: CatalogPaths,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        executor: ThreadPoolExecutor,
        index_path: Path | None,
    ) -> tuple[RunManifest, ...]:
        signature = _catalog_signature(paths, executor)
        if self._snapshot is not None and self._snapshot.signature == signature:
            return self._snapshot.ordered
        previous = self._snapshot
        loaded_index = False
        if previous is None and index_path is not None:
            previous = self._load_index(index_path, base_path)
            loaded_index = previous is not None
        for _ in range(2):
            try:
                snapshot = self._load_snapshot(
                    signature, previous, load, validate, executor
                )
            except (OSError, TypeError, ValueError):
                current = _catalog_signature(paths, executor)
                if signature == current and not loaded_index:
                    raise
                if signature == current:
                    # Rebuild a semantically invalid derived projection from source.
                    previous = None
                    loaded_index = False
                signature = current
                continue
            current = _catalog_signature(paths, executor)
            if signature == current and len(snapshot.by_file) == len(
                signature.manifests
            ):
                self._publish_snapshot(base_path, index_path, snapshot, previous)
                return snapshot.ordered
            signature = current
        raise OSError("Run manifest catalog changed during enumeration")

    def _publish_snapshot(
        self,
        base_path: Path,
        index_path: Path | None,
        snapshot: CatalogSnapshot,
        previous: CatalogSnapshot | None,
    ) -> None:
        if snapshot.signature.source_bytes > MAX_RETAINED_SOURCE_BYTES:
            self._snapshot = None
            return
        self._snapshot = snapshot
        if index_path is not None and (
            previous is None or previous.signature != snapshot.signature
        ):
            self._save_index(index_path, base_path, snapshot)

    def _load_index(self, path: Path, base_path: Path) -> CatalogSnapshot | None:
        try:
            return load_catalog_index(path, base_path)
        except FileNotFoundError:
            return None
        except (OSError, EOFError, TypeError, ValueError, KeyError, ZlibError):
            if self._logger is not None:
                self._logger.warning("manifest_catalog_index_unreadable")
            return None

    def _save_index(
        self, path: Path, base_path: Path, snapshot: CatalogSnapshot
    ) -> None:
        try:
            save_catalog_index(path, base_path, snapshot)
        except (AtomicWriteError, OSError, TypeError, ValueError):
            # A derived index is optional, never a prerequisite for reading source data.
            if self._logger is not None:
                self._logger.warning("manifest_catalog_index_unwritable")

    @staticmethod
    def _load_snapshot(
        signature: CatalogSignature,
        previous: CatalogSnapshot | None,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        executor: ThreadPoolExecutor,
    ) -> CatalogSnapshot:
        by_file = {
            manifest_id: previous.by_file[manifest_id]
            for manifest_id, info in signature.manifests.items()
            if previous is not None
            and previous.signature.manifests.get(manifest_id) == info
            and manifest_id in previous.by_file
        }
        changed = sorted(signature.manifests.keys() - by_file.keys())
        for manifest_id, manifest in zip(
            changed,
            executor.map(load, changed, (signature.manifests[key] for key in changed)),
            strict=True,
        ):
            by_file[manifest_id] = manifest
        histories: dict[RunID, dict[str, RunManifest]] = {}
        for manifest in by_file.values():
            histories.setdefault(manifest.run_id, {})[manifest.manifest_id] = manifest
        tuple(executor.map(validate, histories.values()))
        ordered = tuple(
            sorted(
                by_file.values(), key=lambda item: (item.created_at, item.manifest_id)
            )
        )
        return CatalogSnapshot(signature, by_file, ordered)
