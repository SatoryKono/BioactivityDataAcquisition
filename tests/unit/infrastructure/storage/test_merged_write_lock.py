"""Exercise merged table fencing across real spawned processes."""

from __future__ import annotations

import multiprocessing
import threading
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock

pytestmark = pytest.mark.unit


def _worker(first: str, second: str, entered: object, release: object) -> None:
    with merged_write_lock(first, second):
        entered.set()  # type: ignore[attr-defined]
        release.wait(10)  # type: ignore[attr-defined]


def test_process_overlap_and_unrelated_concurrency(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    a, b, c, d, e = (str(tmp_path / name) for name in "abcde")
    entered = [ctx.Event() for _ in range(3)]
    release = ctx.Event()
    processes = [
        ctx.Process(target=_worker, args=(a, b, entered[0], release)),
        ctx.Process(target=_worker, args=(c, b, entered[1], release)),
        ctx.Process(target=_worker, args=(d, e, entered[2], release)),
    ]
    try:
        processes[0].start()
        assert entered[0].wait(5)
        processes[1].start()
        processes[2].start()
        assert entered[2].wait(5)
        assert not entered[1].wait(0.3)
        release.set()
        assert entered[1].wait(5)
        for process in processes:
            process.join(5)
            assert process.exitcode == 0
    finally:
        release.set()
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(5)


def test_crash_releases_lock(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    entered, release = ctx.Event(), ctx.Event()
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    holder = ctx.Process(target=_worker, args=(a, b, entered, release))
    holder.start()
    try:
        assert entered.wait(5)
        holder.terminate()
        holder.join(5)
        with merged_write_lock(b, a):
            pass
    finally:
        if holder.is_alive():
            holder.terminate()
            holder.join(5)


def test_aliases_threads_and_exception_release(tmp_path: Path) -> None:
    target = tmp_path / "table"
    target.mkdir()
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    entered = threading.Event()

    def worker() -> None:
        with merged_write_lock(alias, tmp_path / "other"):
            entered.set()

    with pytest.raises(RuntimeError), merged_write_lock(target, target):
        thread = threading.Thread(target=worker)
        thread.start()
        assert not entered.wait(0.2)
        raise RuntimeError("release")
    thread.join(5)
    assert entered.is_set()
    assert not thread.is_alive()
