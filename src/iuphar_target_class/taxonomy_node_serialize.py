"""Deterministic serialization and checksum for taxonomy snapshots."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from iuphar_target_class.taxonomy_node_identity import (
    TaxonomyIdentityError,
    require_supported_version,
)


def canonical_bytes(payload: Mapping[str, Any]) -> bytes:
    """Canonical UTF-8 JSON with sorted keys and stable separators."""
    return json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def payload_sha256(payload: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical payload without the checksum field."""
    body = {key: value for key, value in payload.items() if key != "graph_sha256"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def attach_checksum(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with the graph checksum filled in."""
    sealed = dict(payload)
    sealed["graph_sha256"] = payload_sha256(sealed)
    return sealed


def verify_snapshot(
    payload: Mapping[str, Any], *, expected_hash: str | None = None
) -> str:
    """Reject a substituted version or checksum."""
    version = str(payload.get("graph_version", ""))
    require_supported_version(version)
    actual = payload_sha256(payload)
    recorded = payload.get("graph_sha256")
    if recorded != actual:
        raise TaxonomyIdentityError("substituted graph hash")
    if expected_hash is not None and expected_hash != actual:
        raise TaxonomyIdentityError("graph hash does not match the expected checksum")
    return actual


def dumps_pretty(payload: Mapping[str, Any]) -> str:
    """Human-readable JSON with sorted keys for committed reports."""
    return json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
