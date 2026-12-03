"""Centralized ``BIOETL_CONFIGS_ROOT`` environment access.

Kept as a leaf module so ``config_root`` can honor the overlay env var without
importing Settings (``_base``) and closing a runtime import SCC.
"""

from __future__ import annotations

import os

__all__ = ["BIOETL_CONFIGS_ROOT_ENV", "read_bioetl_configs_root_env"]

BIOETL_CONFIGS_ROOT_ENV = "BIOETL_CONFIGS_ROOT"


def read_bioetl_configs_root_env() -> str:
    """Return the stripped ``BIOETL_CONFIGS_ROOT`` value when set."""
    return os.environ.get(BIOETL_CONFIGS_ROOT_ENV, "").strip()
