"""Lock the blinded family qualification packet and scoring result."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts.engineering.qa.iuphar_family_score import calculate

_EVIDENCE = Path(__file__).resolve().parents[2] / "reports/evidence/13858"


@pytest.mark.architecture
def test_iuphar_family_qualification_packet_reproduces():
    for line in (_EVIDENCE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        content = (_EVIDENCE / relative).read_bytes()
        assert hashlib.sha256(content).hexdigest() == digest, relative

    expected = json.loads((_EVIDENCE / "metrics.json").read_bytes())
    actual = json.loads(json.dumps(calculate()))
    assert actual == expected
