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

if sys.platform != "win32":
    import fcntl

__all__ = ["merged_write_lock"]

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _canonical(path: str | os.PathLike[str]) -> str:
    value = os.fspath(path)
    if not value or "://" in value:
        raise ValueError("merged write locks require local filesystem paths")
    return os.path.normcase(str(Path(value).resolve()))


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o666)
    try:
        if sys.platform == "win32":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError as error:
                    if error.errno != errno.EDEADLK:
                        raise
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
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
    first: str | os.PathLike[str], second: str | os.PathLike[str]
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
            stack.enter_context(lock)
            table = Path(name)
            stack.enter_context(_file_lock(table.with_name(table.name + ".write.lock")))
        yield
