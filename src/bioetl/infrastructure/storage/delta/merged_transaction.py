"""Translate merged transaction identity to Delta commit metadata."""

from __future__ import annotations

from dataclasses import asdict
from json import JSONDecodeError

from deltalake import CommitProperties, DeltaTable
from deltalake.exceptions import DeltaError

from bioetl.domain.types.merged_transaction import MergedTransactionMetadata


def merged_commit_properties(
    metadata: MergedTransactionMetadata | None, *, layer: str, table: str
) -> CommitProperties | None:
    """Validate the physical target and bind its identity to the commit."""
    if metadata is None:
        return None
    if metadata.layer != layer or metadata.table != table:
        raise ValueError(
            "Merged transaction metadata target does not match write target"
        )
    if not metadata.run_id or not metadata.attempt_id or not metadata.seal_digest:
        raise ValueError("Merged transaction identity fields must be nonempty")
    return CommitProperties(custom_metadata=asdict(metadata))


def _identity_fields_match(
    silver: MergedTransactionMetadata, gold: MergedTransactionMetadata
) -> bool:
    return (silver.run_id, silver.attempt_id, silver.seal_digest) == (
        gold.run_id,
        gold.attempt_id,
        gold.seal_digest,
    )


def _latest_commit_matches(uri: str, expected: MergedTransactionMetadata) -> bool:
    table = DeltaTable(uri)
    history = list(table.history(1))
    if not history or history[0].get("version") != table.version():
        return False
    return all(history[0].get(key) == value for key, value in asdict(expected).items())


def verify_merged_commits(
    silver_uri: str,
    gold_uri: str,
    *,
    silver: MergedTransactionMetadata,
    gold: MergedTransactionMetadata,
) -> bool:
    """Verify both latest physical commits; unreadable history is not proof.

    This is a point-in-time check, not a lock against subsequent writes.
    """
    if silver.layer != "silver" or gold.layer != "gold" or silver_uri == gold_uri:
        return False
    if any(
        not value for metadata in (silver, gold) for value in asdict(metadata).values()
    ):
        return False
    if not _identity_fields_match(silver, gold):
        return False
    try:
        return _latest_commit_matches(silver_uri, silver) and _latest_commit_matches(
            gold_uri, gold
        )
    except (DeltaError, OSError, JSONDecodeError):
        # Unavailable or corrupt storage cannot establish a commit.
        return False
    except BaseException as error:
        # delta-rs 0.25 can report a corrupt log as a raw Python Exception.
        # Keep fail-closed only for that exact type; every other error propagates.
        if type(error) is Exception and str(error).startswith("Json error:"):
            return False
        raise
