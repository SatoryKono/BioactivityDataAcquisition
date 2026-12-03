"""Local advisory fencing for pairs of physical Delta table paths.

All participating writers must use this lock. Lock files must not be removed
while writers run. This is not a distributed lock or protection against path
renames, hard links, or changes to symlinks during acquisition.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

__all__ = ["merged_write_lock"]

_POLL_INTERVAL_SECONDS = 0.05
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _canonical(path: str | os.PathLike[str]) -> str:
    value = os.fspath(path)
    if not value or "://" in value:
        raise ValueError("merged write locks require local filesystem paths")
    return os.path.normcase(str(Path(value).resolve()))


@contextmanager
def _thread_lock(lock: threading.Lock, stop: threading.Event | None) -> Iterator[None]:
    if stop is None:
        lock.acquire()
    else:
        while not stop.is_set():
            if lock.acquire(timeout=_POLL_INTERVAL_SECONDS):
                break
        else:
            raise InterruptedError("merged write lock acquisition cancelled")
    try:
        yield
    finally:
        lock.release()


if sys.platform == "win32":

    def _acquire_windows_byte_lock(fd: int, stop: threading.Event | None) -> None:
        # Windows supports locking a range beyond the end of a file.
        mode = msvcrt.LK_LOCK if stop is None else msvcrt.LK_NBLCK
        while True:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, mode, 1)
                return
            except OSError as error:
                if stop is None and error.errno == errno.EDEADLK:
                    continue
                if stop is None or error.errno not in {
                    errno.EACCES,
                    errno.EAGAIN,
                    errno.EDEADLK,
                }:
                    raise
                if stop.wait(_POLL_INTERVAL_SECONDS):
                    raise InterruptedError(
                        "merged write lock acquisition cancelled"
                    ) from error

else:

    def _acquire_posix_file_lock(fd: int, stop: threading.Event | None) -> None:
        if stop is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError as error:
                if stop.wait(_POLL_INTERVAL_SECONDS):
                    raise InterruptedError(
                        "merged write lock acquisition cancelled"
                    ) from error


@contextmanager
def _file_lock(path: Path, stop: threading.Event | None) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o666)
    try:
        if sys.platform == "win32":
            _acquire_windows_byte_lock(fd, stop)
        else:
            _acquire_posix_file_lock(fd, stop)
        try:
            yield
        finally:
            if sys.platform == "win32":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def merged_write_lock(
    first: str | os.PathLike[str],
    second: str | os.PathLike[str],
    *,
    stop: threading.Event | None = None,
) -> Iterator[None]:
    """Fence two local table paths, including overlap with other pairs.

    Paths are resolved before locking; duplicate paths are locked only once.
    This non-reentrant context must not be entered recursively, and processes
    must not be forked while any thread holds or acquires one of these locks.
    """
    paths = sorted({_canonical(first), _canonical(second)})
    with ExitStack() as stack:
        for name in paths:
            with _guard:
                lock = _locks.setdefault(name, threading.Lock())
            stack.enter_context(_thread_lock(lock, stop))
            table = Path(name)
            stack.enter_context(
                _file_lock(table.with_name(table.name + ".write.lock"), stop)
            )
        yield
