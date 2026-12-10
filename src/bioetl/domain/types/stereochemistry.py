"""Shared types and bounds for stereochemistry settings."""

from __future__ import annotations

from enum import StrEnum

__all__ = ["MAX_STEREO_RANDOM_SEED", "StereoEmbeddingMode"]

MAX_STEREO_RANDOM_SEED = 2**31 - 1


class StereoEmbeddingMode(StrEnum):
    """When a stereochemistry calculation may attempt embedding."""

    NEVER = "never"
    POLYCYCLIC = "polycyclic"
    ALWAYS = "always"
