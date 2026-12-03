"""Durable journal publication through unredirected directory handles."""

from __future__ import annotations

import errno
import os
import tempfile
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path

from iuphar_target_class.stage0.io import canonical_json_bytes

_JOURNAL_JSON = "journal.json"


@contextmanager
def _open_directory(path: Path) -> Iterator[int]:
    """Open each ancestor without following a concurrently substituted link."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("migration directory must be an absolute path")
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise OSError(errno.ENOTSUP, "secure directory traversal unavailable")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def _save(backup: Path, state: Mapping[str, object]) -> None:
    if os.name != "nt":
        # Make the write-ahead record durable before its corresponding rename.
        with _open_directory(backup) as directory:
            name = f".journal-{uuid.uuid4().hex}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            descriptor = os.open(name, flags, 0o600, dir_fd=directory)
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(canonical_json_bytes(state))
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(
                    name, _JOURNAL_JSON, src_dir_fd=directory, dst_dir_fd=directory
                )
                os.fsync(directory)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=directory)
        return
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".journal-", suffix=".tmp", dir=backup, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(canonical_json_bytes(state))
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(backup / _JOURNAL_JSON)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
