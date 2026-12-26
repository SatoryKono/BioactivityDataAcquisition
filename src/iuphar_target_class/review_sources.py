"""Read inputs frozen for the RF-212 and RF-215 reviews before RF-005 step 8."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

# #15232 updated the live sources after the reviews. Keep both editions pinned.
_ARCHIVE = Path("reports/evidence/14830/before-rf005")
_REVISED = {
    "docs/02-architecture/decisions/ADR-068-multidimensional-target-taxonomy.md": (
        "4fcbd5c0613f95fe83ac62900ad289c7eadcd2beb4b57900ce5d71919e3cb7b9"  # pragma: allowlist secret
    ),
    "reports/evidence/target-gold-v13/rf211-compatibility.json": (
        "892ab452f295c2b6b853c648253515a064375f9d3ac9803b4486e6d717201ec9"  # pragma: allowlist secret
    ),
    "reports/evidence/target-gold-v13/rf211-taxonomy-inventory.json": (
        "edb4f45138f544f9745dbe11157591664c64b9627045018a33610d36429bbcb4"  # pragma: allowlist secret
    ),
}


def read_review_source(root: Path, name: str, digest: str) -> bytes:
    """Check the current edition and return only the bytes frozen at review."""
    path = root / name
    data = path.read_bytes()
    if name in _REVISED:
        if sha256(data).hexdigest() != _REVISED[name]:
            raise ValueError(f"current source checksum mismatch: {path.name}")
        filename = path.name + ".txt" if path.suffix == ".md" else path.name
        data = (root / _ARCHIVE / filename).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"review source checksum mismatch: {path.name}")
    return data
