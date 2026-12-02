"""Verify physical Delta commits using real temporary tables."""

from dataclasses import replace

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
from bioetl.infrastructure.storage.delta.merged_transaction import (
    merged_commit_properties,
    verify_merged_commits,
)

pytestmark = pytest.mark.integration


def test_verify_latest_physical_commits(tmp_path):
    silver_uri = str(tmp_path / "silver")
    gold_uri = str(tmp_path / "gold")
    silver = MergedTransactionMetadata("run", "attempt", "seal", "silver", "s")
    gold = MergedTransactionMetadata("run", "attempt", "seal", "gold", "g")
    data = pa.table({"id": [1]})

    def verify(s=silver, g=gold):
        return verify_merged_commits(silver_uri, gold_uri, silver=s, gold=g)

    assert not verify()
    write_deltalake(
        silver_uri,
        data,
        commit_properties=merged_commit_properties(silver, layer="silver", table="s"),
    )
    assert not verify()
    write_deltalake(
        gold_uri,
        data,
        commit_properties=merged_commit_properties(gold, layer="gold", table="g"),
    )
    assert verify()
    for field in ("run_id", "attempt_id", "seal_digest", "layer", "table"):
        assert not verify(g=replace(gold, **{field: "wrong"}))
    write_deltalake(gold_uri, data, mode="overwrite")
    assert not verify()


def test_unreadable_history_fails_closed(tmp_path, monkeypatch):
    import bioetl.infrastructure.storage.delta.merged_transaction as module

    metadata = MergedTransactionMetadata("run", "attempt", "seal", "silver", "s")

    def inaccessible(_uri):
        raise PermissionError("history inaccessible")

    monkeypatch.setattr(module, "DeltaTable", inaccessible)
    assert not verify_merged_commits(
        str(tmp_path / "s"),
        str(tmp_path / "g"),
        silver=metadata,
        gold=replace(metadata, layer="gold", table="g"),
    )
