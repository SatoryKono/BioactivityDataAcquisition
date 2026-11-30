"""Shared helpers for engineering-facing script modules."""

import os

# Select once at process startup. The unchanged lock uses the original implementation.
_TOOLKIT_PILOT = os.environ.get("BIOETL_RF002_TOOLKIT") == "1"

if _TOOLKIT_PILOT:
    from research_devkit import ProjectContext as ProjectContext
