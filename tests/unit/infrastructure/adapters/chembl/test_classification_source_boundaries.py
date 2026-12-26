"""Keep classification snapshot metadata bound to a valid ChEMBL source."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.chembl.fetch_adapter_mixin import (
    ChemblFetchAdapterMixin,
)
from bioetl.infrastructure.adapters.chembl.protein_classification_source_manifest import (
    load_status_receipt,
    source_manifest,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, -1])
async def test_nonpositive_limit_stops_before_filter_batching(limit: int) -> None:
    adapter = ChemblFetchAdapterMixin()
    records = adapter._fetch_filtered(
        "target", limit, ["CHEMBL227"], "target_chembl_id"
    )
    assert [row async for row in records] == []


@pytest.mark.parametrize(
    ("content", "reason"),
    [("{", "unreadable"), ("[]", "must be a JSON object")],
)
def test_status_receipt_requires_a_json_object(
    tmp_path: Path, content: str, reason: str
) -> None:
    path = tmp_path / "status.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        load_status_receipt(path)


@pytest.mark.parametrize(
    ("receipt", "reason"),
    [
        ({"status": "DOWN", "chembl_db_version": "35"}, "not UP"),
        ({"status": "UP", "chembl_db_version": "  "}, "lacks chembl_db_version"),
    ],
)
def test_invalid_status_is_rejected_at_both_manifest_entry_points(
    tmp_path: Path, receipt: dict[str, str], reason: str
) -> None:
    path = tmp_path / "status.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        load_status_receipt(path)
    with pytest.raises(ValueError, match=reason):
        source_manifest(
            target_rows=(),
            target_component_rows=(),
            protein_class_rows=(),
            status_receipt=receipt,
        )
