"""RF-007 input integrity, independently of any classifier answer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import zstandard

from tests.unit.iuphar_target_class import rf007_business
from tests.unit.iuphar_target_class.rf007_business import _batch_lines, load_business

pytestmark = pytest.mark.unit

_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "fixtures/iuphar/target-classification-rf002/business.jsonl"
)
_KEYS = ("CHEMBL1785", "CHEMBL1786", "CHEMBL1807", "CHEMBL3610", "CHEMBL5216")
_CASES = [
    {"case_id": str(n), "target_id": key} for n, key in enumerate((*_KEYS, _KEYS[0]))
]
_SHA = "f0e211fdf6c831184c9069bc67e909eb514738ad8c56c561d5efb2af390141a1"


def test_snapshot_reuses_one_row_for_multiple_scenarios() -> None:
    rows = load_business(_FIXTURE.read_bytes(), _CASES, expected=_SHA)
    assert len(rows) == 5
    assert [rows[c["target_id"]]["target_id"] for c in _CASES] == [*_KEYS, _KEYS[0]]


def test_snapshot_rejects_missing_duplicate_foreign_and_changed_rows() -> None:
    raw = _FIXTURE.read_bytes()
    first, rest = raw.split(b"\n", 1)
    with pytest.raises(ValueError, match="set mismatch"):
        load_business(rest, _CASES, expected=_SHA)
    with pytest.raises(ValueError, match="duplicate"):
        load_business(first + b"\n" + raw, _CASES, expected=_SHA)
    with pytest.raises(ValueError, match="set mismatch"):
        load_business(raw.replace(b"CHEMBL1785", b"CHEMBL9999"), _CASES, expected=_SHA)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_business(b" " + raw, _CASES, expected=_SHA)


def test_snapshot_rejects_projection_even_with_matching_digest() -> None:
    first, rest = _FIXTURE.read_bytes().split(b"\n", 1)
    row = {**json.loads(first), "effective_class": "Receptor"}
    raw = json.dumps(row).encode() + b"\n" + rest
    with pytest.raises(ValueError, match="non-business"):
        load_business(raw, _CASES, expected=hashlib.sha256(raw).hexdigest())


def test_bronze_batch_checks_compressed_and_decoded_bytes(tmp_path: Path) -> None:
    raw = b'{"target_chembl_id":"CHEMBL1785"}\n'
    blob = zstandard.ZstdCompressor().compress(raw)
    batch = tmp_path / "batch.jsonl.zst"
    batch.write_bytes(blob)
    entry = {
        "relative_path": batch.name,
        "bytes": str(len(blob)),
        "rows": "1",
        "sha256": hashlib.sha256(blob).hexdigest(),
        "jsonl_sha256": hashlib.sha256(raw).hexdigest(),
    }
    assert _batch_lines(tmp_path, entry) == raw.splitlines()
    for field in ("sha256", "jsonl_sha256"):
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            _batch_lines(tmp_path, {**entry, field: "0" * 64})


@pytest.mark.asyncio
async def test_capture_stops_before_projection_and_keeps_lineage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = {
        "target_chembl_id": "CHEMBL1785",
        "target_type": "SINGLE PROTEIN",
        "pref_name": "Example",
        "effective_class": "must not be copied",
    }
    raw = json.dumps(record).encode()
    entry = {
        "relative_path": "chembl/target/example",
        "batch_id": "00000000-0000-4000-8000-000000000001",
    }
    monkeypatch.setattr(rf007_business, "_registry", lambda *_: [entry])
    monkeypatch.setattr(
        rf007_business,
        "_batch_lines",
        lambda *_: [b'{"target_chembl_id":"CHEMBL2"}', raw],
    )
    data, sources = await rf007_business._capture(tmp_path, [_CASES[0], _CASES[-1]])
    row = json.loads(data)
    assert row["target_id"] == "CHEMBL1785"
    assert "effective_class" not in row
    assert sources == {
        "CHEMBL1785": {
            "batch_id": entry["batch_id"],
            "line": 2,
            "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "business_sha256": hashlib.sha256(data).hexdigest(),
        }
    }
    monkeypatch.setattr(rf007_business, "_batch_lines", lambda *_: [raw, raw])
    with pytest.raises(ValueError, match="duplicate Bronze"):
        await rf007_business._capture(tmp_path, [_CASES[0]])
