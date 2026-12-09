"""Verified seals, recovery and finalization checks for IUPHAR evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationResult,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from iuphar_target_class.stage0.io import canonical_json_bytes
from iuphar_target_class.stage0.io import sha256_bytes as sha256

from ._evidence_row_io import object_document, row_manifest, row_root, segment

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

_segment = segment
_row_root = row_root
_SEAL_NAME = "seal.json"
_OUTCOME_NAME = "outcome.json"
_INTENT_GLOB = "*/*.json"
_OWNERSHIP_ERROR = "classification write ownership is not established"
_COMMIT_ERROR = "classification attempt commit is not established"
_INCOMPLETE_INTENTS_ERROR = "classification evidence has incomplete durable intents"
_ROW_MANIFEST_NAME = "row-manifest.json"
_SEAL_TARGETS_ERROR = "classification attempt seal targets invalid"


def _seal(
    store: LocalTargetClassificationEvidenceStore, run_id: str, attempt_id: str
) -> bytes:
    """Load a seal and verify its identity, pins, targets and intents."""
    attempt = store._run_root(run_id) / "attempts" / _segment(attempt_id)
    path = attempt / _SEAL_NAME
    if not path.is_file():
        raise ValueError("classification attempt is not sealed")
    seal = path.read_bytes()
    document = object_document(seal)
    targets = document.get("targets")
    if "targets" in document:
        try:
            if not isinstance(targets, dict):
                raise ValueError("invalid targets")
            targets = asdict(MergedTransactionTargets(**targets))
        except (TypeError, ValueError) as exc:
            raise ValueError(_SEAL_TARGETS_ERROR) from exc
    intents = store._intents(run_id, attempt_id)
    paths = sorted((attempt / "intents").glob(_INTENT_GLOB))
    expected: dict[str, object] = {
        "run_id": run_id,
        "attempt_id": attempt_id,
        "pins": store._pins(),
        "rows": [
            list(item)
            for item in sorted((batch, row.input_row_id) for batch, row in intents)
        ],
        "intents": {
            p.relative_to(attempt).as_posix(): sha256(p.read_bytes()) for p in paths
        },
    }
    if "targets" in document:
        expected["targets"] = targets
    if document != expected:
        raise ValueError("classification attempt seal mismatch")
    return seal


def sealed_targets(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> MergedTransactionTargets:
    """Return targets only after validating the complete seal and its pins."""
    with store._lock:
        document = object_document(store._seal(run_id, attempt_id))
        targets = document.get("targets")
        if not isinstance(targets, dict):
            raise ValueError("classification attempt has no sealed targets")
        try:
            return MergedTransactionTargets(**targets)
        except (TypeError, ValueError) as exc:
            raise ValueError(_SEAL_TARGETS_ERROR) from exc


def commit_attempt(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> None:
    """Record a committed outcome for an owned, verified attempt."""
    with store._lock:
        if (run_id, attempt_id) not in store._owned_attempts:
            raise ValueError(_OWNERSHIP_ERROR)
        seal = store._seal(run_id, attempt_id)
        attempt = store._run_root(run_id) / "attempts" / _segment(attempt_id)
        store._write_same(
            attempt / _OUTCOME_NAME,
            canonical_json_bytes({"status": "committed", "seal_sha256": sha256(seal)}),
        )


def abandon_attempt(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> None:
    """Record an abandoned outcome for an attempt owned by this store."""
    with store._lock:
        if (run_id, attempt_id) not in store._owned_attempts:
            raise ValueError(_OWNERSHIP_ERROR)
        root = store._run_root(run_id)
        attempt = root / "attempts" / _segment(attempt_id)
        begin = attempt / "begin.json"
        if begin.is_symlink() or not begin.resolve().is_relative_to(root):
            raise ValueError("classification attempt path escapes run root")
        if not begin.is_file() or object_document(begin.read_bytes()) != {
            "run_id": run_id,
            "attempt_id": attempt_id,
            "pins": store._pins(),
        }:
            raise ValueError("classification attempt was not started or pins mismatch")
        store._write_same(
            attempt / _OUTCOME_NAME, canonical_json_bytes({"status": "abandoned"})
        )


def recover_run(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> tuple[str, ...]:
    """Replay only an explicitly committed and sealed write attempt."""
    with store._lock:
        seal = store._seal(run_id, attempt_id)
        outcome = (
            store._run_root(run_id) / "attempts" / _segment(attempt_id) / _OUTCOME_NAME
        )
        if not outcome.is_file() or object_document(outcome.read_bytes()) != {
            "status": "committed",
            "seal_sha256": sha256(seal),
        }:
            raise ValueError(_COMMIT_ERROR)
        store._verify_recovery_boundary(run_id)
        intents = store._intents(run_id, attempt_id)
        for batch_id, result in intents:
            store.publish_result(result, run_id=run_id, batch_id=batch_id)
        return tuple(sorted({result.input_row_id for _, result in intents}))


def recover_verified_run(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    attempt_id: str,
    silver_uri: str,
    gold_uri: str,
    silver_table: str,
    gold_table: str,
    verify: Callable[..., bool],
) -> tuple[str, ...]:
    """Reconcile an uncertain write only after both physical commits verify."""
    with store._lock:
        seal = store._seal(run_id, attempt_id)
        targets = MergedTransactionTargets(
            silver_uri, gold_uri, silver_table, gold_table
        )
        if object_document(seal).get("targets") != asdict(targets):
            raise ValueError("classification recovery targets mismatch")
        digest = sha256(seal)
        attempt = store._run_root(run_id) / "attempts" / _segment(attempt_id)
        outcome = attempt / _OUTCOME_NAME
        committed = {"status": "committed", "seal_sha256": digest}
        if outcome.is_file():
            if object_document(outcome.read_bytes()) != committed:
                raise ValueError(_COMMIT_ERROR)
            return store.recover_run(run_id=run_id, attempt_id=attempt_id)

    # Writers acquire the pair before the evidence store. Use that same order
    # while verifying the latest commits and recording the permanent outcome.
    with merged_write_lock(silver_uri, gold_uri), store._lock:
        if outcome.is_file():
            if object_document(outcome.read_bytes()) != committed:
                raise ValueError(_COMMIT_ERROR)
            return store.recover_run(run_id=run_id, attempt_id=attempt_id)
        store._verify_recovery_boundary(run_id)
        silver = MergedTransactionMetadata(
            run_id, attempt_id, digest, "silver", silver_table
        )
        gold = MergedTransactionMetadata(run_id, attempt_id, digest, "gold", gold_table)
        if verify(silver_uri, gold_uri, silver=silver, gold=gold) is not True:
            raise ValueError("classification physical commits are not established")
        store._write_same(outcome, canonical_json_bytes(committed))
        return store.recover_run(run_id=run_id, attempt_id=attempt_id)


def _committed_intents(
    store: LocalTargetClassificationEvidenceStore,
    run_root: Path,
    run_id: str,
) -> list[tuple[str, TargetClassificationResult]]:
    """Collect intents from verified committed attempts, ignoring abandoned ones."""
    intents: list[tuple[str, TargetClassificationResult]] = []
    seen_attempt = False
    committed_attempt = False
    for attempt in sorted((run_root / "attempts").glob("*")):
        if not attempt.is_dir():
            continue
        seen_attempt = True
        outcome = attempt / _OUTCOME_NAME
        if outcome.is_file() and object_document(outcome.read_bytes()) == {
            "status": "abandoned"
        }:
            continue
        seal = store._seal(run_id, attempt.name)
        if not outcome.is_file() or object_document(outcome.read_bytes()) != {
            "status": "committed",
            "seal_sha256": sha256(seal),
        }:
            raise ValueError(_COMMIT_ERROR)
        committed_attempt = True
        intents.extend(store._intents(run_id, attempt.name))
    if seen_attempt and not committed_attempt:
        raise ValueError(_COMMIT_ERROR)
    return intents


def validate_finalization_intents(
    store: LocalTargetClassificationEvidenceStore,
    run_root: Path,
    run_id: str,
    row_ids: set[str],
    expected_row_ids: tuple[str, ...],
) -> None:
    """Verify every committed durable intent against its published row."""
    intents = _committed_intents(store, run_root, run_id)
    intended = {result.input_row_id for _, result in intents}
    if not intended.issubset(row_ids) or not intended.issubset(expected_row_ids):
        raise ValueError(_INCOMPLETE_INTENTS_ERROR)
    for batch_id, result in intents:
        path = _row_root(run_root, result, batch_id) / _ROW_MANIFEST_NAME
        if not path.is_file():
            raise ValueError(_INCOMPLETE_INTENTS_ERROR)
        row_id, hashes = row_manifest(path, run_root, run_id, store._profile_hash)
        if row_id != result.input_row_id or hashes != {
            artifact.name: sha256(artifact.payload) for artifact in result.artifacts
        }:
            raise ValueError("classification evidence conflicts with durable intent")
