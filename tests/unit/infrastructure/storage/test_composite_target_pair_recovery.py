"""Journalled recovery tests for interrupted Composite Target 1.7 pair writes."""

from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from bioetl.infrastructure.adapters.iuphar.evidence_abandon import (
    abandon_uncommitted_attempt,
)
from deltalake import CommitProperties, DeltaTable, write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar.evidence_store import (
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.storage.composite_target_pair_recovery import (
    PAIR_RECOVERY_ARTIFACT,
    PAIR_RECOVERY_SCHEMA_VERSION,
    recover_composite_target_pair,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.unit

_V37_FIELDS = tuple(sorted(target_classification_fields_for_version("3.7.0")))
_SILVER_TABLE = "composite/target"
_GOLD_TABLE = "composite/target"


def _v37_arrow_table(tag: str) -> pa.Table:
    data: dict[str, list[str]] = {"target_id": [tag]}
    for field in _V37_FIELDS:
        data[field] = [
            "1.1.0"
            if field == "effective_subclass_projection_version"
            else f"{field}:{tag}"
        ]
    return pa.table(data)


def _write_delta(
    path: Path,
    tag: str,
    meta: MergedTransactionMetadata | None = None,
    *,
    mode: str = "overwrite",
) -> None:
    props = CommitProperties(custom_metadata=asdict(meta)) if meta is not None else None
    write_deltalake(
        str(path),
        _v37_arrow_table(tag),
        mode=mode,
        commit_properties=props,
    )


def _make_store(tmp_path: Path) -> LocalTargetClassificationEvidenceStore:
    return LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256="a" * 64,
        profile_sha256="b" * 64,
    )


def _seal(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    attempt_id: str,
    silver: Path,
    gold: Path,
) -> tuple[str, MergedTransactionMetadata, MergedTransactionMetadata]:
    targets = MergedTransactionTargets(
        silver_uri=str(silver.resolve()),
        gold_uri=str(gold.resolve()),
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
    )
    store.begin_attempt(run_id=run_id, attempt_id=attempt_id)
    seal_digest = store.seal_attempt(
        run_id=run_id,
        attempt_id=attempt_id,
        rows=(),
        targets=targets,
    )
    silver_meta = MergedTransactionMetadata(
        run_id, attempt_id, seal_digest, "silver", _SILVER_TABLE
    )
    gold_meta = MergedTransactionMetadata(
        run_id, attempt_id, seal_digest, "gold", _GOLD_TABLE
    )
    return seal_digest, silver_meta, gold_meta


def test_fresh_root_partial_write_quarantines_silver_and_allows_retry(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "run-1"
    store = _make_store(tmp_path)

    seal_digest, silver_meta, _ = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v0", silver_meta)
    store.mark_run_incomplete(
        run_id="run-1", stage="publish", reason="gold failed", expected_row_ids=()
    )

    assert store.inspect_run(run_id="run-1").status == "recovery_required"
    with pytest.raises(ValueError, match="complete Silver/Gold destination pair"):
        assert_composite_target_table_compatibility(
            silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
        )

    result = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-1",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert result.status == "recovered"
    assert result.strategy == "quarantine_initial_silver"
    assert result.seal_digest == seal_digest
    assert result.silver_version_before == 0
    assert result.gold_version_before is None
    assert result.silver_version_after is None
    assert result.gold_version_after is None
    assert not silver.exists()
    assert result.backup_silver_path is not None
    assert (result.backup_silver_path / "_delta_log").is_dir()
    assert DeltaTable(str(result.backup_silver_path)).to_pyarrow_table()[
        "target_id"
    ].to_pylist() == ["partial-v0"]
    assert json.loads(
        (
            tmp_path / "evidence" / "run-1" / "attempts" / "attempt-1" / "outcome.json"
        ).read_text(encoding="utf-8")
    ) == {"status": "abandoned"}

    journal = json.loads(result.journal_path.read_text(encoding="utf-8"))
    assert journal["artifact"] == PAIR_RECOVERY_ARTIFACT
    assert journal["schema_version"] == PAIR_RECOVERY_SCHEMA_VERSION
    assert journal["status"] == "recovered"
    assert journal["guard_verified"] is True

    # Idempotent repeat returns the same recovered result
    repeat = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-1",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert repeat == result

    # Guard admits a clean retry write
    assert_composite_target_table_compatibility(
        silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
    )
    _, retry_silver, retry_gold = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "retry-ok", retry_silver)
    _write_delta(gold, "retry-ok", retry_gold)
    store.commit_attempt(run_id="run-2", attempt_id="attempt-1")
    assert DeltaTable(str(silver)).to_pyarrow_table()["target_id"].to_pylist() == [
        "retry-ok"
    ]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "retry-ok"
    ]


def test_overwrite_partial_write_restores_silver_and_allows_retry(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "run-2"
    store = _make_store(tmp_path)

    # Initial committed pair v0
    _, s0, g0 = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "baseline-v0", s0)
    _write_delta(gold, "baseline-v0", g0)
    store.commit_attempt(run_id="run-1", attempt_id="attempt-1")

    # Failed overwrite: Silver advances to v1, Gold remains v0
    seal2, s1, _ = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v1", s1)
    store.mark_run_incomplete(
        run_id="run-2", stage="publish", reason="gold write boom", expected_row_ids=()
    )

    result = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-2",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert result.status == "recovered"
    assert result.strategy == "restore_silver_previous_version"
    assert result.seal_digest == seal2
    assert result.silver_version_before == 1
    assert result.gold_version_before == 0
    assert result.silver_version_after == 2
    assert result.gold_version_after == 0
    assert result.backup_silver_path is None
    assert json.loads(
        (
            tmp_path / "evidence" / "run-2" / "attempts" / "attempt-1" / "outcome.json"
        ).read_text(encoding="utf-8")
    ) == {"status": "abandoned"}

    silver_table = DeltaTable(str(silver))
    assert silver_table.to_pyarrow_table()["target_id"].to_pylist() == ["baseline-v0"]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "baseline-v0"
    ]
    latest_commit = next(e for e in silver_table.history() if e.get("version") == 2)
    assert latest_commit.get("operation") == "RESTORE"
    assert latest_commit.get("recovery_artifact") == PAIR_RECOVERY_ARTIFACT
    assert latest_commit.get("rolled_back_seal_digest") == seal2
    assert latest_commit.get("restored_to_version") == "0"

    # Idempotent repeat does not add another RESTORE commit
    repeat = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-2",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert repeat == result
    assert DeltaTable(str(silver)).version() == 2

    # Clean retry succeeds
    assert_composite_target_table_compatibility(
        silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
    )
    _, s2, g2 = _seal(
        store, run_id="run-3", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "retry-v3", s2)
    _write_delta(gold, "retry-v1", g2)
    store.commit_attempt(run_id="run-3", attempt_id="attempt-1")
    assert DeltaTable(str(silver)).to_pyarrow_table()["target_id"].to_pylist() == [
        "retry-v3"
    ]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "retry-v1"
    ]


def _write_rolling_back_journal(
    *,
    recovery_root: Path,
    strategy: str,
    run_id: str,
    attempt_id: str,
    seal_digest: str,
    silver: Path,
    gold: Path,
    silver_version_before: int,
    gold_version_before: int | None,
    backup_silver_path: Path | None,
) -> None:
    recovery_root.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "artifact": PAIR_RECOVERY_ARTIFACT,
        "schema_version": PAIR_RECOVERY_SCHEMA_VERSION,
        "status": "rolling_back",
        "strategy": strategy,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "seal_digest": seal_digest,
        "silver_path": str(silver.resolve()),
        "gold_path": str(gold.resolve()),
        "silver_table": _SILVER_TABLE,
        "gold_table": _GOLD_TABLE,
        "silver_version_before": silver_version_before,
        "gold_version_before": gold_version_before,
        "silver_version_after": None,
        "gold_version_after": None,
        "backup_silver_path": str(backup_silver_path) if backup_silver_path else None,
        "guard_verified": False,
    }
    (recovery_root / "journal.json").write_bytes(canonical_json_bytes(payload))


def test_crash_resume_from_rolling_back_quarantine_completes_after_move(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "resume-q"
    backup = recovery_root / "quarantined-silver"
    store = _make_store(tmp_path)

    seal_digest, s0, _ = _seal(
        store, run_id="run-q", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "orphaned", s0)
    store.mark_run_incomplete(
        run_id="run-q", stage="publish", reason="crash", expected_row_ids=()
    )
    # Simulate crash after moving silver to backup, before closing evidence & journal
    _write_rolling_back_journal(
        recovery_root=recovery_root,
        strategy="quarantine_initial_silver",
        run_id="run-q",
        attempt_id="attempt-1",
        seal_digest=seal_digest,
        silver=silver,
        gold=gold,
        silver_version_before=0,
        gold_version_before=None,
        backup_silver_path=backup,
    )
    silver.rename(backup)

    resumed = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-q",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert resumed.status == "recovered"
    assert resumed.strategy == "quarantine_initial_silver"
    assert resumed.silver_version_after is None
    assert json.loads(
        (
            tmp_path / "evidence" / "run-q" / "attempts" / "attempt-1" / "outcome.json"
        ).read_text(encoding="utf-8")
    ) == {"status": "abandoned"}


def test_crash_resume_from_rolling_back_restore_completes_after_delta_restore(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "resume-r"
    store = _make_store(tmp_path)

    _, s0, g0 = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "base", s0)
    _write_delta(gold, "base", g0)
    store.commit_attempt(run_id="run-1", attempt_id="attempt-1")

    seal2, s1, _ = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial", s1)
    store.mark_run_incomplete(
        run_id="run-2", stage="publish", reason="crash", expected_row_ids=()
    )
    _write_rolling_back_journal(
        recovery_root=recovery_root,
        strategy="restore_silver_previous_version",
        run_id="run-2",
        attempt_id="attempt-1",
        seal_digest=seal2,
        silver=silver,
        gold=gold,
        silver_version_before=1,
        gold_version_before=0,
        backup_silver_path=None,
    )
    # Simulate crash right after DeltaTable.restore succeeded
    DeltaTable(str(silver)).restore(
        0,
        commit_properties=CommitProperties(
            custom_metadata={
                "recovery_artifact": PAIR_RECOVERY_ARTIFACT,
                "rolled_back_run_id": "run-2",
                "rolled_back_attempt_id": "attempt-1",
                "rolled_back_seal_digest": seal2,
                "restored_to_version": "0",
            }
        ),
    )

    resumed = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-2",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert resumed.status == "recovered"
    assert resumed.silver_version_after == 2
    assert DeltaTable(str(silver)).version() == 2
    assert json.loads(
        (
            tmp_path / "evidence" / "run-2" / "attempts" / "attempt-1" / "outcome.json"
        ).read_text(encoding="utf-8")
    ) == {"status": "abandoned"}


def test_fail_closed_guardrails_reject_invalid_recovery_requests(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "neg"
    store = _make_store(tmp_path)

    # Unsupported contract version
    with pytest.raises(ValueError, match="1.7.0 only"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="r",
            attempt_id="a",
            recovery_root=recovery_root,
            gold_contract_version="1.6.0",
        )

    # Overlapping paths
    with pytest.raises(ValueError, match="disjoint"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="r",
            attempt_id="a",
            recovery_root=silver / "sub",
        )

    # Both commits established -> must use recover_verified_run
    _, s0, g0 = _seal(
        store, run_id="committed-run", attempt_id="a1", silver=silver, gold=gold
    )
    _write_delta(silver, "ok", s0)
    _write_delta(gold, "ok", g0)
    with pytest.raises(ValueError, match="recover_verified_run"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="committed-run",
            attempt_id="a1",
            recovery_root=recovery_root,
        )

    # Sealed targets mismatch
    with pytest.raises(ValueError, match="sealed evidence"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table="wrong-table",
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="committed-run",
            attempt_id="a1",
            recovery_root=recovery_root,
        )

    # Foreign Silver commit (Silver latest does not match failed attempt metadata)
    store.commit_attempt(run_id="committed-run", attempt_id="a1")
    _seal(store, run_id="failed-run", attempt_id="a1", silver=silver, gold=gold)
    with pytest.raises(ValueError, match="does not match"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="failed-run",
            attempt_id="a1",
            recovery_root=recovery_root,
        )


def test_fail_closed_when_prior_silver_and_gold_digests_diverge(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "diverge"
    store = _make_store(tmp_path)

    _, s0, _ = _seal(store, run_id="run-s0", attempt_id="a1", silver=silver, gold=gold)
    _, _, g0 = _seal(store, run_id="run-g0", attempt_id="a1", silver=silver, gold=gold)
    _write_delta(silver, "s0", s0)
    _write_delta(gold, "g0", g0)

    _, s1, _ = _seal(
        store, run_id="run-fail", attempt_id="a1", silver=silver, gold=gold
    )
    _write_delta(silver, "s1", s1)
    with pytest.raises(
        ValueError, match="prior Silver commit does not match current Gold commit"
    ):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-fail",
            attempt_id="a1",
            recovery_root=recovery_root,
        )


def test_fail_closed_multi_version_silver_without_gold_and_foreign_journal(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "multi"
    store = _make_store(tmp_path)

    _, s0, _ = _seal(store, run_id="run-0", attempt_id="a1", silver=silver, gold=gold)
    _write_delta(silver, "v0", s0)
    _, s1, _ = _seal(store, run_id="run-1", attempt_id="a1", silver=silver, gold=gold)
    _write_delta(silver, "v1", s1)

    with pytest.raises(ValueError, match="multi-version Silver"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-1",
            attempt_id="a1",
            recovery_root=recovery_root,
        )

    # Foreign journal rejected
    recovery_root.mkdir(parents=True, exist_ok=True)
    (recovery_root / "journal.json").write_text(
        json.dumps({"artifact": PAIR_RECOVERY_ARTIFACT, "run_id": "other"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="belongs to a different"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-1",
            attempt_id="a1",
            recovery_root=recovery_root,
        )


def test_abandon_uncommitted_attempt_refuses_committed_and_verified_runs(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    store = _make_store(tmp_path)
    targets = MergedTransactionTargets(
        str(silver.resolve()), str(gold.resolve()), _SILVER_TABLE, _GOLD_TABLE
    )
    store.begin_attempt(run_id="r1", attempt_id="a1")
    store.seal_attempt(run_id="r1", attempt_id="a1", rows=(), targets=targets)

    # Refuses when verify proves commits exist
    with pytest.raises(
        ValueError, match="commits are established; use recover_verified_run"
    ):
        abandon_uncommitted_attempt(
            store,
            run_id="r1",
            attempt_id="a1",
            targets=targets,
            verify=lambda *a, **k: True,
        )

    # Succeeds and is idempotent when verify returns False
    abandon_uncommitted_attempt(
        store,
        run_id="r1",
        attempt_id="a1",
        targets=targets,
        verify=lambda *a, **k: False,
    )
    assert json.loads(
        (tmp_path / "evidence" / "r1" / "attempts" / "a1" / "outcome.json").read_text(
            encoding="utf-8"
        )
    ) == {"status": "abandoned"}
    abandon_uncommitted_attempt(
        store,
        run_id="r1",
        attempt_id="a1",
        targets=targets,
        verify=lambda *a, **k: pytest.fail("already abandoned"),
    )

    # Committed attempt cannot be abandoned
    store.begin_attempt(run_id="r2", attempt_id="a1")
    store.seal_attempt(run_id="r2", attempt_id="a1", rows=(), targets=targets)
    store.commit_attempt(run_id="r2", attempt_id="a1")
    with pytest.raises(ValueError, match="already committed"):
        abandon_uncommitted_attempt(
            store,
            run_id="r2",
            attempt_id="a1",
            targets=targets,
            verify=lambda *a, **k: False,
        )


def test_fresh_root_quarantine_refuses_cross_filesystem_before_mutating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "run-xfs"
    store = _make_store(tmp_path)

    _, silver_meta, _ = _seal(
        store, run_id="run-xfs", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v0", silver_meta)
    real_stat = Path.stat
    recovery_root.mkdir(parents=True, exist_ok=True)
    resolved_recovery_str = os.path.realpath(os.fspath(recovery_root))

    def _fake_stat(self: Path, *args: object, **kwargs: object) -> object:
        st = real_stat(self, *args, **kwargs)  # type: ignore[arg-type]
        if os.path.realpath(os.fspath(self)) == resolved_recovery_str:
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 99, *st[3:]))
        return st

    monkeypatch.setattr(Path, "stat", _fake_stat)

    with pytest.raises(ValueError, match="same filesystem"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-xfs",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
        )

    assert silver.exists()
    assert not (recovery_root / "quarantined-silver").exists()
    assert not (recovery_root / "journal.json").exists()


def test_fresh_root_quarantine_refuses_exdev_rename_without_copy_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "run-exdev"
    store = _make_store(tmp_path)

    _, silver_meta, _ = _seal(
        store, run_id="run-exdev", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v0", silver_meta)
    resolved_silver_str = os.path.realpath(os.fspath(silver))
    real_rename = Path.rename

    def _exdev_rename(self: Path, target: Path) -> Path:
        if os.path.realpath(os.fspath(self)) == resolved_silver_str:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", _exdev_rename)

    with pytest.raises(ValueError, match="same filesystem"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-exdev",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
        )

    assert silver.exists()
    assert not (recovery_root / "quarantined-silver").exists()


def test_overwrite_recovery_refuses_when_gold_was_committed_then_vacuumed(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "gold-vacuumed-after-commit"
    store = _make_store(tmp_path)

    _, s0, g0 = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "baseline-v0", s0)
    _write_delta(gold, "baseline-v0", g0)
    store.commit_attempt(run_id="run-1", attempt_id="attempt-1")

    _, s1, g1 = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "new-v1", s1)
    _write_delta(gold, "new-v1", g1)
    # Gold passes VACUUM after both physical commits succeeded before evidence closeout
    DeltaTable(str(gold)).vacuum(
        retention_hours=0, enforce_retention_duration=False, dry_run=False
    )

    with pytest.raises(ValueError, match="recover_verified_run"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-2",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
        )

    assert DeltaTable(str(silver)).to_pyarrow_table()["target_id"].to_pylist() == [
        "new-v1"
    ]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "new-v1"
    ]
    assert not (
        tmp_path / "evidence" / "run-2" / "attempts" / "attempt-1" / "outcome.json"
    ).exists()
    assert not (recovery_root / "journal.json").exists()


def test_overwrite_recovery_refuses_when_prior_pair_lacks_seal_digest(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "unsealed-baseline"
    store = _make_store(tmp_path)

    _write_delta(silver, "legacy-v0", None)
    _write_delta(gold, "legacy-v0", None)

    _, s1, _ = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v1", s1)

    with pytest.raises(ValueError, match="without seal_digest"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-2",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
        )

    assert DeltaTable(str(silver)).version() == 1
    assert not (recovery_root / "journal.json").exists()


def test_overwrite_recovery_succeeds_when_gold_was_vacuumed_on_prior_baseline(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery_root = tmp_path / "recovery" / "gold-vacuumed-baseline"
    store = _make_store(tmp_path)

    _, s0, g0 = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "baseline-v0", s0)
    _write_delta(gold, "baseline-v0", g0)
    store.commit_attempt(run_id="run-1", attempt_id="attempt-1")
    DeltaTable(str(gold)).vacuum(
        retention_hours=0, enforce_retention_duration=False, dry_run=False
    )

    _, s1, _ = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v1", s1)
    store.mark_run_incomplete(
        run_id="run-2", stage="publish", reason="gold failed", expected_row_ids=()
    )

    result = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-2",
        attempt_id="attempt-1",
        recovery_root=recovery_root,
    )
    assert result.status == "recovered"
    assert result.strategy == "restore_silver_previous_version"
    assert DeltaTable(str(silver)).to_pyarrow_table()["target_id"].to_pylist() == [
        "baseline-v0"
    ]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "baseline-v0"
    ]


def test_crash_resume_quarantine_refuses_when_silver_replaced_by_new_run(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    stale_recovery = tmp_path / "recovery" / "stale-attempt"
    real_recovery = tmp_path / "recovery" / "real-attempt"
    store = _make_store(tmp_path)

    seal1, s1, _ = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "failed-v0", s1)
    # First recovery crashed after writing rolling_back journal, before rename
    _write_rolling_back_journal(
        recovery_root=stale_recovery,
        strategy="quarantine_initial_silver",
        run_id="run-1",
        attempt_id="attempt-1",
        seal_digest=seal1,
        silver=silver,
        gold=gold,
        silver_version_before=0,
        gold_version_before=None,
        backup_silver_path=stale_recovery / "quarantined-silver",
    )
    # Operator completes recovery via a fresh recovery_root, then Run 2 starts
    recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-1",
        attempt_id="attempt-1",
        recovery_root=real_recovery,
    )
    _, s2, g2 = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "published-v0", s2)

    # Even while Gold is still absent, stale journal MUST refuse foreign Silver
    with pytest.raises(
        ValueError, match="Silver changed before recovery quarantine could complete"
    ):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-1",
            attempt_id="attempt-1",
            recovery_root=stale_recovery,
        )

    # Once Gold is also published, stale journal MUST refuse to touch the pair
    _write_delta(gold, "published-v0", g2)
    store.commit_attempt(run_id="run-2", attempt_id="attempt-1")
    with pytest.raises(ValueError, match="Gold destination exists"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-1",
            attempt_id="attempt-1",
            recovery_root=stale_recovery,
        )

    assert DeltaTable(str(silver)).to_pyarrow_table()["target_id"].to_pylist() == [
        "published-v0"
    ]
    assert DeltaTable(str(gold)).to_pyarrow_table()["target_id"].to_pylist() == [
        "published-v0"
    ]
    assert not (stale_recovery / "quarantined-silver").exists()


def test_recovery_reconciles_silver_csv_and_raw_sidecar_exports(
    tmp_path: Path,
) -> None:
    from bioetl.infrastructure.export.csv_exporter import CsvExporter
    from bioetl.infrastructure.observability.noop_logger import NoOpLogger

    # Part A: overwrite recovery reconciles both sibling and layer-root CSV + .raw
    silver_root = tmp_path / "overwrite" / "silver"
    gold_root = tmp_path / "overwrite" / "gold"
    silver = silver_root / "composite" / "target"
    gold = gold_root / "composite" / "target"
    recovery_root = tmp_path / "overwrite" / "recovery"
    store = _make_store(tmp_path / "overwrite")
    logger = NoOpLogger()

    _, s0, g0 = _seal(store, run_id="run-1", attempt_id="a1", silver=silver, gold=gold)
    _write_delta(silver, "baseline", s0)
    _write_delta(gold, "baseline", g0)
    store.commit_attempt(run_id="run-1", attempt_id="a1")
    sibling_csv = silver.with_name("target.csv")
    layer_csv = silver_root / "composite.target.csv"
    CsvExporter(base_path=str(silver.parent), logger=logger).export_table(
        _v37_arrow_table("baseline"), str(sibling_csv)
    )
    CsvExporter(base_path=str(silver_root), logger=logger).export_table(
        _v37_arrow_table("baseline"), str(layer_csv)
    )

    # Abandoned Run 2 overwrites Silver Delta and CSVs, then Gold fails
    _, s1, _ = _seal(store, run_id="run-2", attempt_id="a1", silver=silver, gold=gold)
    _write_delta(silver, "abandoned", s1)
    CsvExporter(base_path=str(silver.parent), logger=logger).export_table(
        _v37_arrow_table("abandoned"), str(sibling_csv)
    )
    CsvExporter(base_path=str(silver_root), logger=logger).export_table(
        _v37_arrow_table("abandoned"), str(layer_csv)
    )
    assert "abandoned" in sibling_csv.read_text(encoding="utf-8")
    assert "abandoned" in layer_csv.read_text(encoding="utf-8")

    result = recover_composite_target_pair(
        silver_path=silver,
        gold_path=gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=store,
        run_id="run-2",
        attempt_id="a1",
        recovery_root=recovery_root,
    )
    assert result.status == "recovered"
    from bioetl.infrastructure.export.csv_exporter_io_ops import read_raw_table

    for csv_file in (sibling_csv, layer_csv):
        text = csv_file.read_text(encoding="utf-8")
        assert "baseline" in text
        assert "abandoned" not in text
        raw_table = read_raw_table(csv_file.with_name(f"{csv_file.name}.raw"))
        assert raw_table["target_id"].to_pylist() == ["baseline"]

    # Part B: fresh-root quarantine moves Silver CSV + .raw into recovery_root
    q_silver_root = tmp_path / "fresh" / "silver"
    q_silver = q_silver_root / "composite" / "target"
    q_gold = tmp_path / "fresh" / "gold" / "composite" / "target"
    q_recovery = tmp_path / "fresh" / "recovery"
    q_store = _make_store(tmp_path / "fresh")

    _, qs0, _ = _seal(
        q_store, run_id="run-q", attempt_id="a1", silver=q_silver, gold=q_gold
    )
    _write_delta(q_silver, "abandoned-fresh", qs0)
    q_sibling_csv = q_silver.with_name("target.csv")
    q_layer_csv = q_silver_root / "composite.target.csv"
    CsvExporter(base_path=str(q_silver.parent), logger=logger).export_table(
        _v37_arrow_table("abandoned-fresh"), str(q_sibling_csv)
    )
    CsvExporter(base_path=str(q_silver_root), logger=logger).export_table(
        _v37_arrow_table("abandoned-fresh"), str(q_layer_csv)
    )

    q_result = recover_composite_target_pair(
        silver_path=q_silver,
        gold_path=q_gold,
        silver_table=_SILVER_TABLE,
        gold_table=_GOLD_TABLE,
        evidence_store=q_store,
        run_id="run-q",
        attempt_id="a1",
        recovery_root=q_recovery,
    )
    assert q_result.status == "recovered"
    assert not q_sibling_csv.exists()
    assert not q_sibling_csv.with_name("target.csv.raw").exists()
    assert not q_layer_csv.exists()
    assert not q_layer_csv.with_name("composite.target.csv.raw").exists()
    assert (q_recovery / "quarantined-target.csv").exists()
    assert (q_recovery / "quarantined-target.csv.raw").exists()
    assert (q_recovery / "quarantined-composite.target.csv").exists()
    assert (q_recovery / "quarantined-composite.target.csv.raw").exists()
