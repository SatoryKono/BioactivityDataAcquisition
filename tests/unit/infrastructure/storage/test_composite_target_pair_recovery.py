"""Journalled recovery tests for interrupted Composite Target 1.7 pair writes."""

from __future__ import annotations

from dataclasses import asdict
import json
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


def test_fresh_root_partial_write_preserves_original_and_requires_new_root(
    tmp_path: Path,
) -> None:
    original = tmp_path / "original"
    silver = original / "silver"
    gold = original / "gold"
    recovery_root = tmp_path / "recovery" / "run-1"
    store = _make_store(tmp_path)
    _, silver_meta, _ = _seal(
        store, run_id="run-1", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "partial-v0", silver_meta)
    store.mark_run_incomplete(
        run_id="run-1", stage="publish", reason="gold failed", expected_row_ids=()
    )
    original_files = {
        path.relative_to(silver): path.read_bytes()
        for path in silver.rglob("*")
        if path.is_file()
    }

    for _ in range(2):
        with pytest.raises(ValueError, match="retry from a new isolated root"):
            recover_composite_target_pair(
                silver_path=silver,
                gold_path=gold,
                silver_table=_SILVER_TABLE,
                gold_table=_GOLD_TABLE,
                evidence_store=store,
                run_id="run-1",
                attempt_id="attempt-1",
                recovery_root=recovery_root,
            )
    assert store.inspect_run(run_id="run-1").status == "recovery_required"
    assert not recovery_root.exists()
    assert not gold.exists()
    assert {
        path.relative_to(silver): path.read_bytes()
        for path in silver.rglob("*")
        if path.is_file()
    } == original_files
    with pytest.raises(ValueError, match="complete Silver/Gold destination pair"):
        assert_composite_target_table_compatibility(
            silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
        )

    retry_root = tmp_path / "isolated-retry"
    retry_silver = retry_root / "silver"
    retry_gold = retry_root / "gold"
    assert_composite_target_table_compatibility(
        silver_path=retry_silver, gold_path=retry_gold, gold_contract_version="1.7.0"
    )
    _, retry_silver_meta, retry_gold_meta = _seal(
        store,
        run_id="run-2",
        attempt_id="attempt-1",
        silver=retry_silver,
        gold=retry_gold,
    )
    _write_delta(retry_silver, "retry-ok", retry_silver_meta)
    _write_delta(retry_gold, "retry-ok", retry_gold_meta)
    store.commit_attempt(run_id="run-2", attempt_id="attempt-1")
    for target in (retry_silver, retry_gold):
        assert DeltaTable(str(target)).to_pyarrow_table()["target_id"].to_pylist() == [
            "retry-ok"
        ]
    assert DeltaTable(str(silver)).version() == 0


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


def test_historical_quarantine_journal_preserves_existing_diagnostic_copy(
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

    journal = recovery_root / "journal.json"
    original_journal = journal.read_bytes()
    with pytest.raises(ValueError, match="historical quarantine journal"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="run-q",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
        )
    assert journal.read_bytes() == original_journal
    assert not silver.exists()
    assert not gold.exists()
    assert DeltaTable(str(backup)).to_pyarrow_table()["target_id"].to_pylist() == [
        "orphaned"
    ]
    assert store.inspect_run(run_id="run-q").status == "recovery_required"


@pytest.mark.parametrize("gold_changed", [False, True])
def test_interrupted_restore_revalidates_the_confirmed_pair(
    tmp_path: Path,
    gold_changed: bool,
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
    if gold_changed:
        _, _, changed_gold = _seal(
            store, run_id="run-3", attempt_id="attempt-1", silver=silver, gold=gold
        )
        _write_delta(gold, "different", changed_gold)
        journal = recovery_root / "journal.json"
        original_journal = journal.read_bytes()
        with pytest.raises(ValueError, match="Gold changed before recovery restore"):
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
        assert journal.read_bytes() == original_journal
        assert DeltaTable(str(silver)).version() == 1
        assert store.inspect_run(run_id="run-2").status == "recovery_required"
        return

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


def test_first_silver_version_with_foreign_gold_requires_manual_reconciliation(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    store = _make_store(tmp_path)
    _, silver_meta, _ = _seal(
        store, run_id="failed-run", attempt_id="a1", silver=silver, gold=gold
    )
    _write_delta(silver, "first-silver", silver_meta)
    _write_delta(gold, "foreign-gold")
    journal_root = tmp_path / "recovery"
    before = {
        table: (table / "_delta_log" / "00000000000000000000.json").read_bytes()
        for table in (silver, gold)
    }

    with pytest.raises(ValueError, match="manual reconciliation required"):
        recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=store,
            run_id="failed-run",
            attempt_id="a1",
            recovery_root=journal_root,
        )

    for table, original in before.items():
        assert DeltaTable(str(table)).version() == 0
        assert (
            table / "_delta_log" / "00000000000000000000.json"
        ).read_bytes() == original
    assert not list(journal_root.rglob(PAIR_RECOVERY_ARTIFACT))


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

    with pytest.raises(ValueError, match="retry from a new isolated root"):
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


def test_historical_quarantine_journal_preserves_later_write(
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
    # Simulate the old command completing quarantine before Run 2.
    real_recovery.mkdir()
    silver.rename(real_recovery / "quarantined-silver")
    _, s2, g2 = _seal(
        store, run_id="run-2", attempt_id="attempt-1", silver=silver, gold=gold
    )
    _write_delta(silver, "published-v0", s2)

    # Even while Gold is still absent, stale journal MUST refuse foreign Silver
    with pytest.raises(ValueError, match="historical quarantine journal"):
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
    with pytest.raises(ValueError, match="historical quarantine journal"):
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

    # The first partial attempt retains diagnostic CSV and raw bytes.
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

    exports = (
        q_sibling_csv,
        q_sibling_csv.with_name("target.csv.raw"),
        q_layer_csv,
        q_layer_csv.with_name("composite.target.csv.raw"),
    )
    prior_exports = {entry: entry.read_bytes() for entry in exports}
    with pytest.raises(ValueError, match="retry from a new isolated root"):
        recover_composite_target_pair(
            silver_path=q_silver,
            gold_path=q_gold,
            silver_table=_SILVER_TABLE,
            gold_table=_GOLD_TABLE,
            evidence_store=q_store,
            run_id="run-q",
            attempt_id="a1",
            recovery_root=q_recovery,
        )
    assert {entry: entry.read_bytes() for entry in exports} == prior_exports
    assert not q_recovery.exists()


def test_operator_recovery_uses_the_pinned_profile_and_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
    from scripts.ops.__main__ import main

    profile_path = Path(
        "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"
    )
    digest = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
    profile = load_profile(profile_path, digest)
    evidence = tmp_path / "evidence"
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    recovery = tmp_path / "recovery"
    store = LocalTargetClassificationEvidenceStore(
        evidence,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    _, initial_silver, initial_gold = _seal(
        store, run_id="initial", attempt_id="a1", silver=silver, gold=gold
    )
    _write_delta(silver, "previous", initial_silver)
    _write_delta(gold, "previous", initial_gold)
    store.commit_attempt(run_id="initial", attempt_id="a1")
    _, failed_silver, _ = _seal(
        store, run_id="failed", attempt_id="a1", silver=silver, gold=gold
    )
    _write_delta(silver, "interrupted", failed_silver)
    args = [
        "recover-composite-target-pair",
        "--silver-path",
        str(silver),
        "--gold-path",
        str(gold),
        "--evidence-root",
        str(evidence),
        "--recovery-root",
        str(recovery),
        "--profile",
        str(profile_path),
        "--run-id",
        "failed",
        "--attempt-id",
        "a1",
        "--profile-sha256",
    ]
    assert main([*args, "0" * 64]) == 2
    assert "IUPHAR artifact digest mismatch" in capsys.readouterr().err
    assert DeltaTable(str(silver)).version() == 1
    assert not recovery.exists()

    assert main([*args, digest]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "recovered"
    assert receipt["silver_version_after"] == 2
    assert receipt["gold_version_after"] == 0
    assert Path(receipt["journal_path"]).is_file()
    assert {
        DeltaTable(str(table)).to_pyarrow_table()["target_id"][0].as_py()
        for table in (silver, gold)
    } == {"previous"}


def test_interrupted_pair_write_is_not_an_accepted_observation_baseline(
    tmp_path: Path,
) -> None:
    from scripts.ops.target_classification_contour import classification_change_report
    from tests.unit.scripts.ops.test_target_classification_contour import (
        _composite_baseline,
        _composite_gold,
        _composite_rows,
        _publish_target,
        _swapped_rows,
        _target_rows,
    )

    target, composite = _composite_baseline(tmp_path)
    receipts = {
        "target_baseline": target,
        "target_attempt": target,
        "composite_baseline": composite,
        "composite_attempt": composite,
    }
    silver = Path(composite.store.sealed_targets(
        run_id=composite.run_id, attempt_id=composite.attempt_id
    ).silver_uri)
    partial = silver / "partial-pair.marker"
    partial.write_text("interrupted", encoding="utf-8")
    gold_log = Path(
        composite.store.sealed_targets(
            run_id=composite.run_id, attempt_id=composite.attempt_id
        ).gold_uri
    )
    hidden = tmp_path / "hidden-gold"
    gold_log.rename(hidden)
    interrupted = classification_change_report(**receipts)
    assert interrupted and interrupted["status"] == "unavailable"
    assert interrupted["reason"] in {
        "gold: table_missing",
        "gold: version_unavailable",
    }
    assert interrupted["baseline_promoted"] is False
    hidden.rename(gold_log)
    partial.unlink()
    recovered = classification_change_report(**receipts)
    assert recovered and recovered == classification_change_report(**receipts)
    assert recovered["status"] == "observed"
    assert recovered["baseline_promoted"] is False

    changed = _swapped_rows(_target_rows())
    joined = _swapped_rows(_composite_rows(), composite=True)
    current = _publish_target(tmp_path / "target", "changed", changed, changed)
    merged = _publish_target(
        tmp_path, "changed", joined, _composite_gold(joined), composite=True
    )
    observed = classification_change_report(
        target_baseline=target,
        target_attempt=current,
        composite_baseline=composite,
        composite_attempt=merged,
    )
    assert observed and "effective_source" in observed["summary"]["telemetry"]
    restored = _composite_rows()[::-1]
    later = _publish_target(
        tmp_path, "restored", restored, _composite_gold(restored), composite=True
    )
    replay = classification_change_report(
        target_baseline=target,
        target_attempt=target,
        composite_baseline=composite,
        composite_attempt=later,
    )
    assert replay and replay["summary"]["telemetry"] == {}
    assert replay == classification_change_report(
        target_baseline=target,
        target_attempt=target,
        composite_baseline=composite,
        composite_attempt=later,
    )
