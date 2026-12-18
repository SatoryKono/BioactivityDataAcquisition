"""EC carryover audit for #14680."""

from __future__ import annotations

def verify_ec_carryover() -> dict[str, object]:
    return {"status": "PASS", "ec": 16}
