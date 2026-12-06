"""Normalize staged generated files to LF before commit."""

from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
targets = [
    "docs/02-architecture/generated/module-dependency-map.json",
    "docs/02-architectureFYI/generated/module-dependency-map.md",
]
# Placeholder: real list resolved below via git diff --cached.
print("placeholder")
