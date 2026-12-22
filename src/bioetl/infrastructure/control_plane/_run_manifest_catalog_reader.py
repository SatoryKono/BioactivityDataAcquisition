"""Revalidate immutable manifest catalog contents without rereading unchanged files."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from logging import getLogger
from os import DirEntry, scandir
from os import name as os_name
from pathlib import Path
from stat import S_ISREG
from threading import Lock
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

# Overlap independent reads across the bind mount; a single reader owns the
# catalog even when several dashboard routes request it concurrently.
MANIFEST_READ_WORKERS = 8


def _entry_signature(entry: DirEntry[str]) -> tuple[str, FileStatSignature] | None:
    try:
        # DirEntry.stat() omits inode/device on Windows; use the full path stat.
        info = Path(entry.path).stat() if os_name == "nt" else entry.stat()
    except FileNotFoundError:
        return None
    return (
        (Path(entry.name).stem, file_stat_signature(info))
        if S_ISREG(info.st_mode)
        else None
    )


def _signatures(
    directory: Path, suffix: str, executor: ThreadPoolExecutor
) -> dict[str, FileStatSignature]:
    try:
        with scandir(directory) as scan:
            entries = [
                entry
                for entry in scan
                if entry.name.endswith(suffix)
                and not entry.name.endswith(".contract-evidence.json")
            ]
    except FileNotFoundError:
        return {}
    return dict(
        result
        for result in executor.map(_entry_signature, entries)
        if result is not None
    )


def _catalog_signature(
    base_path: Path, executor: ThreadPoolExecutor
) -> CatalogSignature:
    return CatalogSignature(
        manifests=_signatures(base_path, ".json", executor),
        run_indexes=_signatures(base_path / "_by_run_id", ".txt", executor),
    )


class RunManifestCatalogReader:
    """Publish one validated snapshot per store; never hide index or file errors.

    Every enumeration revalidates the directory membership and file signatures.
    Only changed manifests are parsed; the full run-id/ancestry validation still
    runs when the source changes. An optional persisted index is revalidated
    before reuse by a new process.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._snapshot: CatalogSnapshot | None = None

    def read(
        self,
        base_path: Path,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        index_path: Path | None = None,
    ) -> tuple[RunManifest, ...]:
        with (
            self._lock,
            ThreadPoolExecutor(max_workers=MANIFEST_READ_WORKERS) as executor,
        ):
            try:
                return self._read_stable(
                    base_path, load, validate, executor, index_path
                )
            except (OSError, TypeError, ValueError):
                self._snapshot = None
                raise

    def _read_stable(
        self,
        base_path: Path,
        load: Callable[[str, FileStatSignature], RunManifest],
        validate: Callable[[dict[str, RunManifest]], None],
        executor: ThreadPoolExecutor,
        index_path: Path | None,
    ) -> tuple[RunManifest, ...]:
        signature = _catalog_signature(base_path, executor)
        if self._snapshot is not None and self._snapshot.signature == signature:
            return self._snapshot.ordered
        previous = self._snapshot
        loaded_index = previous is None and index_path is not None
        if loaded_index and index_path is not None:
            previous = self._load_index(index_path, base_path)
        loaded_index = loaded_index and previous is not None
        for _ in range(2):
            try:
                snapshot = self._load_snapshot(
                    signature, previous, load, validate, executor
                )
            except (OSError, TypeError, ValueError):
                current = _catalog_signature(base_path, executor)
                if signature == current:
                    if not loaded_index:
                        raise
                    # A derived projection can be malformed even if its checksum
                    # is valid. Rebuild once from source and surface real errors.
                    previous = None
                    loaded_index = False
                signature = current
                continue
            current = _catalog_signature(base_path, executor)
            if signature == current and len(snapshot.by_file) == len(
                signature.manifests
            ):
                self._snapshot = (
                    snapshot
                    if signature.source_bytes <= MAX_RETAINED_SOURCE_BYTES
                    else None
                )
                if (
                    self._snapshot is not None
                    and index_path is not None
                    and (previous is None or previous.signature != signature)
                ):
                    self._save_index(index_path, base_path, snapshot)
                return snapshot.ordered
            signature = current
        raise OSError("Run manifest catalog changed during enumeration")

    @staticmethod
    def _load_index(path: Path, base_path: Path) -> CatalogSnapshot | None:
        try:
            return load_catalog_index(path, base_path)
        except FileNotFoundError:
            return None
        except (OSError, EOFError, TypeError, ValueError, KeyError, ZlibError):
            getLogger(__name__).warning("Ignoring unreadable manifest catalog index")
            return None

    @staticmethod
    def _save_index(path: Path, base_path: Path, snapshot: CatalogSnapshot) -> None:
        try:
            save_catalog_index(path, base_path, snapshot)
        except (AtomicWriteError, OSError, TypeError, ValueError):
            # A derived index is optional, never a prerequisite for reading source data.
            getLogger(__name__).warning("Unable to publish manifest catalog index")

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
