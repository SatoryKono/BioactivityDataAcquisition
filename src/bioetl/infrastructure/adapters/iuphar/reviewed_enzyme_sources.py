"""Obtain optional, explicitly scoped primary evidence for the Enzyme rule."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.reviewed_enzyme_evidence import (
    REVIEWED_ENZYME_SOURCE_FILES,
    ReviewedEnzymeEvidence,
    verify_reviewed_enzyme_sources,
)


def read_reviewed_enzyme_sources(root: Path) -> dict[str, bytes]:
    """Read only the reviewed filenames, preserving their original bytes."""
    sources: dict[str, bytes] = {}
    for filename in REVIEWED_ENZYME_SOURCE_FILES:
        path = root / filename
        if path.is_symlink() or path.is_junction():
            raise ValueError("reviewed enzyme source is redirected")
        if path.is_file():
            sources[filename] = path.read_bytes()
    return sources


def load_reviewed_enzyme_evidence(root: Path) -> ReviewedEnzymeEvidence:
    """Independently verify the retained class and active-form sources."""
    return verify_reviewed_enzyme_sources(read_reviewed_enzyme_sources(root))
