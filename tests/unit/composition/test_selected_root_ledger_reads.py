"""Replay evidence must validate one complete run chain per selection."""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from bioetl.composition.control_plane_paths import (
    FileEvidenceReadContextFactory,
    _SelectedRootLedgerPort,
)
from bioetl.domain.control_plane import RunLedgerEntry
from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationInvalidError,
)
from bioetl.domain.exceptions import StorageError
from bioetl.domain.types import RunID

pytestmark = pytest.mark.unit

_RUN = RunID(UUID(int=71))


def _write_record(base: Path, name: str, run: RunID = _RUN) -> None:
    entry = RunLedgerEntry(
        entry_id=name,
        manifest_id=name,
        run_id=run,
        event_type="run_finished",
        occurred_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    (base / f"{name}.jsonl").write_text(
        json.dumps(entry.to_dict()) + "\n", encoding="utf-8"
    )


@pytest.fixture
def selected(tmp_path: Path) -> tuple[_SelectedRootLedgerPort, Path]:
    root = tmp_path / "selected"
    base = root / "output" / "control" / "run_ledger"
    (base / "_predecessors").mkdir(parents=True)
    (base / "_by_run_id").mkdir()
    (base / "_by_run_id" / f"{_RUN}.txt").write_text("latest", encoding="utf-8")
    for name in ("first", "middle", "latest"):
        _write_record(base, name)
    for newer, older in (("middle", "first"), ("latest", "middle")):
        (base / "_predecessors" / f"{newer}.txt").write_text(older, encoding="utf-8")
    context = FileEvidenceReadContextFactory().open(root, trusted_alias_base=tmp_path)
    return _SelectedRootLedgerPort(context), base


@pytest.mark.parametrize("manifest_id", ["middle", "latest"])
def test_selected_manifest_reuses_the_indexed_chain_validation(
    selected: tuple[_SelectedRootLedgerPort, Path],
    monkeypatch: pytest.MonkeyPatch,
    manifest_id: str,
) -> None:
    port, base = selected
    reads: Counter[str] = Counter()
    original = Path.read_text

    def track(path: Path, *, encoding: str | None = None) -> str:
        if path.parent == base / "_predecessors":
            reads[path.name] += 1
        return original(path, encoding=encoding)

    monkeypatch.setattr(Path, "read_text", track)
    assert [row.manifest_id for row in port.list_entries(manifest_id)] == [
        "first",
        "middle",
        "latest",
    ]
    # One containment pass and the independent file store pass.
    assert reads == {"latest.txt": 2, "middle.txt": 2}


def test_new_selection_rechecks_contents_and_predecessors(
    selected: tuple[_SelectedRootLedgerPort, Path],
) -> None:
    port, base = selected
    assert len(port.list_entries("latest")) == 3
    _write_record(base, "first", RunID(UUID(int=72)))
    with pytest.raises(StorageError):
        port.list_entries("latest")
    (base / "_predecessors" / "middle.txt").write_text(
        "../../../../outside", encoding="utf-8"
    )
    with pytest.raises(EvidenceLocationInvalidError):
        port.list_entries("latest")


@pytest.mark.parametrize("has_record", [False, True])
def test_unindexed_selection_still_checks_its_own_predecessors(
    selected: tuple[_SelectedRootLedgerPort, Path], has_record: bool
) -> None:
    port, base = selected
    if has_record:
        _write_record(base, "orphan", RunID(UUID(int=73)))
    assert not port.list_entries("orphan")
    (base / "_predecessors" / "orphan.txt").write_text(
        "../../../../outside", encoding="utf-8"
    )
    with pytest.raises(EvidenceLocationInvalidError):
        port.list_entries("orphan")


@pytest.mark.parametrize("blocked", ["middle.jsonl", "middle.txt"])
def test_rejected_chain_member_stops_before_pointer_or_store_read(
    selected: tuple[_SelectedRootLedgerPort, Path],
    monkeypatch: pytest.MonkeyPatch,
    blocked: str,
) -> None:
    from bioetl.infrastructure.control_plane import (
        file_evidence_read_context as evidence,
    )

    port, base = selected
    check = evidence.assert_path_within_trusted_base
    read = Path.read_text
    checked = []

    def reject(path, **kwargs):
        if path.name == blocked:
            raise EvidenceLocationInvalidError("untrusted chain member")
        return check(path, **kwargs)

    def track(path, *, encoding=None):
        if path.is_relative_to(base):
            checked.append(path.name)
        return read(path, encoding=encoding)

    monkeypatch.setattr(evidence, "assert_path_within_trusted_base", reject)
    monkeypatch.setattr(Path, "read_text", track)
    with pytest.raises(EvidenceLocationInvalidError, match="untrusted chain member"):
        port.list_entries_by_run_id(_RUN)
    assert not any(path.endswith(".jsonl") for path in checked)
    assert checked.count(f"{_RUN}.txt") == 1
    assert "middle.txt" not in checked


@pytest.mark.parametrize("pointer_fails", [False, True])
def test_chain_joins_its_single_worker_on_success_and_pointer_failure(
    selected: tuple[_SelectedRootLedgerPort, Path],
    monkeypatch: pytest.MonkeyPatch,
    pointer_fails: bool,
) -> None:
    from threading import Event, current_thread

    from bioetl.infrastructure.control_plane import (
        file_evidence_read_context as evidence,
    )

    port, base = selected
    original = evidence.assert_path_within_trusted_base
    started, release = Event(), Event()
    workers = set()

    def observe(path, **kwargs):
        if kwargs["field_name"] == "ledger record path":
            workers.add(current_thread())
            started.set()
            assert release.wait(5)
        if path == base / "_predecessors" / "latest.txt":
            try:
                assert started.wait(5)
                if pointer_fails:
                    raise EvidenceLocationInvalidError("untrusted pointer")
            finally:
                release.set()
        return original(path, **kwargs)

    monkeypatch.setattr(evidence, "assert_path_within_trusted_base", observe)
    if pointer_fails:
        with pytest.raises(EvidenceLocationInvalidError, match="untrusted pointer"):
            port.list_entries_by_run_id(_RUN)
    else:
        assert len(port.list_entries_by_run_id(_RUN)) == 3
    assert len(workers) == 1
    assert not workers.pop().is_alive()
