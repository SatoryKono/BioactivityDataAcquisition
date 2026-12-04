"""Durable journal publication and exclusive migration directory locks."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from bioetl.infrastructure.storage import target_migration_writer_commands
from iuphar_target_class.stage0.io import canonical_json_bytes

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

_JOURNAL_JSON = "journal.json"


@contextmanager
def _open_directory(path: Path) -> Iterator[int]:
    """Open each ancestor without following a concurrently substituted link."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("migration directory must be an absolute path")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory is None:
        raise OSError(errno.ENOTSUP, "secure directory traversal unavailable")
    flags = os.O_RDONLY | directory | nofollow
    descriptor = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def _mkdir_durable(path: Path) -> None:
    """Persist every newly created directory entry before a cutover can start."""
    ancestor = path.parent
    while not ancestor.exists():
        ancestor = ancestor.parent
    path.mkdir(parents=True, exist_ok=False)
    if os.name != "nt":
        parent = path.parent
        while True:
            with _open_directory(parent) as descriptor:
                os.fsync(descriptor)
            if parent == ancestor:
                break
            parent = parent.parent


def _sync_copy(path: Path) -> None:
    """Flush staged regular files and their directories before publishing a rename."""
    if path.is_file():
        with path.open("rb+" if os.name == "nt" else "rb") as stream:
            os.fsync(stream.fileno())
        return
    for directory, _, names in os.walk(path, topdown=False):
        for name in names:
            _sync_copy(Path(directory) / name)
        if os.name != "nt":
            with _open_directory(Path(directory)) as descriptor:
                os.fsync(descriptor)


def _save(backup: Path, state: Mapping[str, object]) -> None:
    payload = canonical_json_bytes(state)
    digest = hashlib.sha256(payload).hexdigest()
    if os.name != "nt":
        # Make the write-ahead record durable before its corresponding rename.
        with _open_directory(backup) as directory:
            name = f".journal-{digest[:16]}-{os.urandom(16).hex()}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(name, flags, 0o600, dir_fd=directory)
            try:
                with open(descriptor, "wb", closefd=False) as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(
                    name, _JOURNAL_JSON, src_dir_fd=directory, dst_dir_fd=directory
                )
                os.fsync(directory)
            finally:
                try:
                    os.close(descriptor)
                finally:
                    with suppress(FileNotFoundError):
                        os.unlink(name, dir_fd=directory)
        return
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".journal-{digest[:16]}-",
            suffix=".tmp",
            dir=backup,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(backup / _JOURNAL_JSON)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def _lock(root: Path) -> Iterator[None]:
    target_migration_writer_commands.assert_no_managed_writers()
    name = ".bioetl-target-migration.lock"
    # Kernel locks are released on descriptor close, including process exit.
    # The POSIX directory lock also survives replacement of the lock file;
    # the lock root itself must remain in place throughout the operation.
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with ExitStack() as stack:
        if sys.platform == "win32":
            path = root.resolve(strict=True) / name
            descriptor = os.open(path, flags, 0o600)
            stack.callback(os.close, descriptor)
            handle = stack.enter_context(os.fdopen(descriptor, "r+b", closefd=False))
            entry = path.lstat()
        else:
            directory = stack.enter_context(_open_directory(root))
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            descriptor = os.open(name, flags, 0o600, dir_fd=directory)
            stack.callback(os.close, descriptor)
            handle = stack.enter_context(os.fdopen(descriptor, "r+b", closefd=False))
            entry = os.stat(name, dir_fd=directory, follow_symlinks=False)
        opened = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(entry.st_mode)
            or opened.st_nlink != 1
            or not os.path.samestat(opened, entry)
        ):
            raise ValueError("migration lock must be a single-link regular file")
        if not opened.st_size:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
