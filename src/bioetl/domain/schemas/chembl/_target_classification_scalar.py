"""Compatibility re-export for the V33 scalar Pandera builder."""

from __future__ import annotations

from bioetl.domain.schemas.chembl.target import (
    build_target_classification_scalar_model as build_target_classification_scalar_model,
)

__all__ = ["build_target_classification_scalar_model"]
