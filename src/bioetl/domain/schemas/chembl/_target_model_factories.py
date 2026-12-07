"""Expose the additive writer and Gold target builders at their existing boundary."""

from __future__ import annotations

from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
)

__all__ = [
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
]
