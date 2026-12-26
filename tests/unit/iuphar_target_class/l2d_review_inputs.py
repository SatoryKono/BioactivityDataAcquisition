"""Resolve the L2D edition bound by the RF-109 and RF-110 reviews."""

from hashlib import sha256
from pathlib import Path


def reviewed_l2d_input(evidence: Path, path: Path) -> Path:
    """Check the reissued summary and return the copy from ac43efccb54 for replay."""
    run = evidence / "14804"
    if path != run / "summary.json":
        return path
    # #15293 rechecked the target configuration after both reviews. Keep the
    # published edition bound to its own manifest and verify the old bytes
    # independently against each review's original digest at the call site.
    hashes = (run / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    if f"{sha256(path.read_bytes()).hexdigest()}  summary.json" not in hashes:
        raise ValueError("Current L2D summary differs from its published checksum")
    return run / "inputs/summary-before-15293.json"
