"""Parent audit RF-102 for #14616."""

from __future__ import annotations

import json
from pathlib import Path

EVIDENCE = Path("reports/evidence/target-gold-v13")
QUAL = EVIDENCE / "qualification.json"

EXPECTED_685 = 685


def verify_parent_matrix() -> dict[str, object]:
    qual = json.loads(QUAL.read_bytes())
    ext = qual["extension_vs_original_gold_v11"]
    assert ext["added"] == EXPECTED_685
    assert ext["decision_status"]["requires_review"] == 72
    return {"status": "PASS", "added": EXPECTED_685}


def build_report() -> Path:
    out = Path("reports/quality/parent-audit.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(verify_parent_matrix(), indent=2), encoding="utf-8")
    return out
