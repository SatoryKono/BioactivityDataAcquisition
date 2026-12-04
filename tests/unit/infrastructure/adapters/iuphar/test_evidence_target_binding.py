"""Physical target bindings must be sealed before verified recovery."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
from threading import Event

import pytest

from bioetl.domain.types.merged_transaction import MergedTransactionTargets
from bioetl.infrastructure.adapters.iuphar.evidence_store import (
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock

pytestmark = pytest.mark.unit


def test_targets_are_bound_and_recovery_rejects_drift(tmp_path):
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256="a" * 64,
        profile_sha256="b" * 64,
    )
    targets = MergedTransactionTargets(
        str(tmp_path / "silver"), str(tmp_path / "gold"), "s", "g"
    )
    store.begin_attempt(run_id="run", attempt_id="attempt")
    digest = store.seal_attempt(
        run_id="run", attempt_id="attempt", rows=(), targets=targets
    )
    seal = (tmp_path / "evidence/run/attempts/attempt/seal.json").read_bytes()
    assert sha256(seal).hexdigest() == digest
    assert json.loads(seal)["targets"] == asdict(targets)
    restarted = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256="a" * 64,
        profile_sha256="b" * 64,
    )
    assert restarted.sealed_targets(run_id="run", attempt_id="attempt") == targets
    foreign = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256="a" * 64,
        profile_sha256="c" * 64,
    )
    with pytest.raises(ValueError, match="seal mismatch"):
        foreign.sealed_targets(run_id="run", attempt_id="attempt")
    for changed in (
        replace(targets, silver_uri=str(tmp_path / "other-silver")),
        replace(targets, gold_uri=str(tmp_path / "other-gold")),
        replace(targets, silver_table="other-s"),
        replace(targets, gold_table="other-g"),
    ):
        with pytest.raises(ValueError, match="targets mismatch"):
            store.recover_verified_run(
                run_id="run",
                attempt_id="attempt",
                **asdict(changed),
                verify=lambda *a, **k: pytest.fail("verified drift"),
            )
    assert (
        store.recover_verified_run(
            run_id="run",
            attempt_id="attempt",
            **asdict(targets),
            verify=lambda *a, **k: True,
        )
        == ()
    )
    assert (
        restarted.recover_verified_run(
            run_id="run",
            attempt_id="attempt",
            **asdict(targets),
            verify=lambda *a, **k: pytest.fail("committed seal was re-verified"),
        )
        == ()
    )


def test_uncertain_recovery_waits_for_a_competing_writer(tmp_path):
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256="a" * 64,
        profile_sha256="b" * 64,
    )
    targets = MergedTransactionTargets(
        str(tmp_path / "silver"), str(tmp_path / "gold"), "s", "g"
    )
    store.begin_attempt(run_id="run", attempt_id="attempt")
    store.seal_attempt(run_id="run", attempt_id="attempt", rows=(), targets=targets)
    started = Event()
    verified = Event()

    def verify(*args, **kwargs):
        verified.set()
        return True

    def recover():
        started.set()
        return store.recover_verified_run(
            run_id="run", attempt_id="attempt", **asdict(targets), verify=verify
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        with merged_write_lock(targets.silver_uri, targets.gold_uri):
            future = executor.submit(recover)
            assert started.wait(timeout=2)
            assert not verified.wait(timeout=0.1)
        assert future.result(timeout=2) == ()
    assert verified.is_set()


@pytest.mark.parametrize(
    "silver,gold",
    [("relative", "/gold"), ("/same", "/same"), ("/tmp/../tmp/silver", "/gold")],
)
def test_invalid_physical_paths_rejected(silver, gold):
    with pytest.raises(ValueError):
        MergedTransactionTargets(silver, gold, "s", "g")
