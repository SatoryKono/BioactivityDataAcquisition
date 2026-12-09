"""Sealed digest and uncommitted attempt abandonment for evidence recovery."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict
from typing import TYPE_CHECKING

from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from iuphar_target_class.stage0.io import canonical_json_bytes
from iuphar_target_class.stage0.io import sha256_bytes as sha256

from ._evidence_row_io import object_document, segment

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

_OUTCOME_NAME = "outcome.json"


def sealed_digest(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> str:
    """Return the verified SHA-256 digest of a sealed classification attempt."""
    with store._lock:
        return sha256(store._seal(run_id, attempt_id))


def abandon_uncommitted_attempt(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    attempt_id: str,
    targets: MergedTransactionTargets,
    verify: Callable[..., bool],
    acquire_pair_lock: bool = True,
) -> None:
    """Record an abandoned outcome after proving both physical commits did not land."""
    abandoned = {"status": "abandoned"}
    with ExitStack() as stack:
        if acquire_pair_lock:
            stack.enter_context(merged_write_lock(targets.silver_uri, targets.gold_uri))
        stack.enter_context(store._lock)
        seal = store._seal(run_id, attempt_id)
        if object_document(seal).get("targets") != asdict(targets):
            raise ValueError("classification recovery targets mismatch")
        attempt = store._run_root(run_id) / "attempts" / segment(attempt_id)
        outcome = attempt / _OUTCOME_NAME
        if outcome.is_file():
            if object_document(outcome.read_bytes()) == abandoned:
                return
            raise ValueError("classification attempt is already committed")
        digest = sha256(seal)
        silver = MergedTransactionMetadata(
            run_id, attempt_id, digest, "silver", targets.silver_table
        )
        gold = MergedTransactionMetadata(
            run_id, attempt_id, digest, "gold", targets.gold_table
        )
        if (
            verify(targets.silver_uri, targets.gold_uri, silver=silver, gold=gold)
            is True
        ):
            raise ValueError(
                "classification physical commits are established; use recover_verified_run"
            )
        store._write_same(outcome, canonical_json_bytes(abandoned))
