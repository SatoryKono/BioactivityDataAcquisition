"""Pinned RF-005 #15266 per-ID receipts stay complete and BLOCKED."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence/15266"
MANIFEST = (
    ROOT / "reports/evidence/15156/replacement-criterion-v1/proposal-manifest.json"
)
EXPECTED_MANIFEST = "c657d5d3878d4496236aa57cee28058c17e86add906a506ecdd83ce189b2eac7"

pytestmark = pytest.mark.unit


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_rf005_15266_receipts_cover_named_cohorts() -> None:
    receipt = json.loads((EVIDENCE / "qualification-receipt.json").read_bytes())
    gold = _rows(EVIDENCE / "gold-43-receipt.csv")
    silver = _rows(EVIDENCE / "silver-1572-receipt.csv")
    sums = {
        line.split()[1]: line.split()[0]
        for line in (EVIDENCE / "SHA256SUMS").read_text(encoding="utf8").splitlines()
        if line.strip()
    }
    assert _digest(MANIFEST) == EXPECTED_MANIFEST
    assert receipt["manifest_sha256"] == EXPECTED_MANIFEST
    assert receipt["qualification_status"] == "BLOCKED"
    assert receipt["production_cutover"] is False
    assert receipt["closes_parent"] is False
    assert receipt["rf117"]["pass"] is False
    assert len(gold) == 43
    assert len({row["target_id"] for row in gold}) == 43
    assert len(silver) == 1572
    assert len({row["target_id"] for row in silver}) == 1572
    assert sum(row["in_431"] == "true" for row in silver) == 431
    assert sum(row["in_401"] == "true" for row in silver) == 401
    assert sum(row["in_no_component_2"] == "true" for row in silver) == 2
    named = {
        "CHEMBL5500294",
        "CHEMBL5500295",
        "CHEMBL3390824",
        "CHEMBL2065",
        "CHEMBL6067278",
        "CHEMBL2669",
    }
    assert named <= set(receipt["boundaries"])
    for target_id in ("CHEMBL5500294", "CHEMBL5500295", "CHEMBL3390824"):
        silver_row = next(row for row in silver if row["target_id"] == target_id)
        assert silver_row["target_silver_target_working_subclass"] == ""
        assert silver_row["target_silver_step8_reason"] == "INCOMPLETE_IDENTITY_KEY"
        assert silver_row["target_silver_fallback_legality"] == "not_variant_b"
    chembl2669 = next(row for row in gold if row["target_id"] == "CHEMBL2669")
    assert chembl2669["composite_gold_target_working_subclass"] == (
        "Uncharacterized proteins"
    )
    assert chembl2669["composite_gold_tier"] == "unresolved"
    assert sums["gold-43-receipt.csv"] == _digest(EVIDENCE / "gold-43-receipt.csv")
    assert sums["silver-1572-receipt.csv"] == _digest(
        EVIDENCE / "silver-1572-receipt.csv"
    )
    assert sums["qualification-receipt.json"] == _digest(
        EVIDENCE / "qualification-receipt.json"
    )
    remaining = {item["id"] for item in receipt["remaining_acceptance"]}
    assert "GOLD_22_RETAIN_LOST_ON_TARGET" in remaining
    assert "CHEMBL2669_COMPOSITE_MAPPED" in remaining
    assert "CHEMBL2065_CONTROL_VS_FULL" in remaining
