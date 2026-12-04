"""Retry semantics for durable target migration journal writes."""

from __future__ import annotations

import hashlib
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
