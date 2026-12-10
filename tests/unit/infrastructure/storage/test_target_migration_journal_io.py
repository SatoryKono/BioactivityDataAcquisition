"""Retry semantics for durable target migration journal writes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.target_migration_journal_io import _save
from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.unit


def test_save_retries_with_an_abandoned_temporary_file(tmp_path: Path) -> None:
    state = {"phase": "rolled_back"}
    payload = canonical_json_bytes(state)
    digest = hashlib.sha256(payload).hexdigest()[:16]
    abandoned = tmp_path / f".journal-{digest}.tmp"
    abandoned.write_bytes(payload)

    _save(tmp_path, state)

    assert (tmp_path / "journal.json").read_bytes() == payload
    assert list(tmp_path.glob(".journal-*.tmp")) == [abandoned]


def test_failed_journal_replace_preserves_committed_bytes_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous_state = {"phase": "prepared"}
    next_state = {"phase": "promoting"}
    journal = tmp_path / "journal.json"
    _save(tmp_path, previous_state)
    previous_bytes = journal.read_bytes()
    new_bytes = canonical_json_bytes(next_state)

    def reject_replace(
        source: str | Path,
        destination: str | Path,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        assert Path(destination).name == journal.name
        assert (tmp_path / source).read_bytes() == new_bytes
        if os.name == "nt":
            assert Path(destination) == journal
            assert src_dir_fd is None and dst_dir_fd is None
        else:
            assert Path(destination) == Path(journal.name)
            assert src_dir_fd is not None and src_dir_fd == dst_dir_fd
            assert os.path.samestat(os.fstat(src_dir_fd), tmp_path.stat())
        raise PermissionError("journal publication denied")

    with monkeypatch.context() as publication:
        publication.setattr(os, "replace", reject_replace)
        with pytest.raises(PermissionError, match="journal publication denied"):
            _save(tmp_path, next_state)

    assert journal.read_bytes() == previous_bytes
    assert not list(tmp_path.glob(".journal-*.tmp"))

    _save(tmp_path, next_state)

    assert journal.read_bytes() == new_bytes
    assert not list(tmp_path.glob(".journal-*.tmp"))
