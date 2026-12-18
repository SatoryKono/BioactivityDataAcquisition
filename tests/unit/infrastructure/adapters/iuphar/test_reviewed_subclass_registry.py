"""Tests for versioned 979 registry (RF-101)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_registry import (
    EXPECTED_PACKETS,
    EXPECTED_RAW_SHA,
    EXPECTED_SORTED_KEYS_SHA,
    load_reviewed_subclass_registry,
)

REGISTRY = Path("configs/reference/iuphar/reviewed-subclasses/v1")


def test_manifest_pins_expected_hashes() -> None:
    manifest = json.loads((REGISTRY / "manifest.json").read_bytes().decode())
    assert manifest["input_sha256"] == EXPECTED_RAW_SHA
    assert manifest["sorted_keys_sha256"] == EXPECTED_SORTED_KEYS_SHA
    assert manifest["total"] == 979
    assert manifest["packets"] == EXPECTED_PACKETS
    assert manifest["l2c_overlap"] == 6
    assert manifest["status"] == "BLOCKED"


def test_blocked_when_source_absent() -> None:
    reg = load_reviewed_subclass_registry(REGISTRY)
    assert reg.status == "BLOCKED"
    assert reg.decisions == ()
    assert reg.manifest.total == 979


def test_raw_bytes_sha_without_crlf_translation(tmp_path: Path) -> None:
    content = b"a,b\n1,2\r\n"
    p = tmp_path / "input.csv"
    p.write_bytes(content)
    raw_sha = hashlib.sha256(content).hexdigest()
    normalized = hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()
    assert raw_sha != normalized


def test_sorted_keys_and_canonical_are_order_independent() -> None:
    def _sorted_sha(ids: list[str]) -> str:
        payload = "".join(f"{k}\n" for k in sorted(ids)).encode()
        return hashlib.sha256(payload).hexdigest()

    ids_a = ["CHEMBL2", "CHEMBL1", "CHEMBL3"]
    ids_b = ["CHEMBL3", "CHEMBL1", "CHEMBL2"]
    assert _sorted_sha(ids_a) == _sorted_sha(ids_b)


def test_missing_manifest_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="missing manifest"):
        load_reviewed_subclass_registry(tmp_path)


def test_manifest_sha_mismatch_raises(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_bytes((REGISTRY / "manifest.json").read_bytes())
    with pytest.raises(ValueError, match="manifest SHA mismatch"):
        load_reviewed_subclass_registry(tmp_path, expected_manifest_sha256="0" * 64)
