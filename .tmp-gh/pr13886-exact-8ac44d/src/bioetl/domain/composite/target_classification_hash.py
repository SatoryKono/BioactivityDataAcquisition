"""Stable composite target identity and classification hash policy."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.behavior.identity_service import generate_content_hash
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.domain.types import JsonDict

SOURCE_HASH_FIELD = "_target_classification_source_hash"
TARGET_ID_COLUMNS = ("target_id", "chembl.target.target_id")


def _classification_payload(row: Mapping[str, object]) -> JsonDict:
    """Exclude technical fields while retaining the pinned source hash."""
    payload: JsonDict = {
        name: value
        for name, value in row.items()
        if name != "content_hash" and not name.startswith("_")
    }
    payload["source_content_hash"] = row[SOURCE_HASH_FIELD]
    return payload


def composite_target_classification_hash(row: Mapping[str, object]) -> str | None:
    """Bind classified output to its original merged-row hash."""
    if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
        value = row.get("content_hash")
        return value.strip() or None if isinstance(value, str) else None
    if SOURCE_HASH_FIELD not in row:
        raise ValueError("classified target row lacks source hash provenance")
    return str(generate_content_hash(_classification_payload(row), "composite_target"))
