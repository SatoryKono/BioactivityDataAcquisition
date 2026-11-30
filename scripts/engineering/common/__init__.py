"""Shared helpers for engineering-facing script modules."""

import os
from typing import TYPE_CHECKING

# Select once at process startup. The unchanged lock uses the original implementation.
_TOOLKIT_PILOT = os.environ.get("BIOETL_RF002_TOOLKIT") == "1"

if not TYPE_CHECKING and _TOOLKIT_PILOT:
    from research_devkit import ProjectContext as ProjectContext
