"""Validate reviewed input provenance pins and admission decisions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from iuphar_target_class.stage0.io import sha256_bytes as sha256

from ._artifact_fields import require_sha256


def _decision(
    row: Mapping[str, object],
) -> Literal["accepted", "rejected_with_proof", "unresolved"]:
    decision = row["decision"]
    if decision == "accepted":
        return "accepted"
    if decision == "rejected_with_proof":
        return "rejected_with_proof"
    if decision == "unresolved":
        return "unresolved"
    raise ValueError("invalid admission decision")


def _pinned_sources(
    doc: dict[str, object], sources: Mapping[str, bytes]
) -> dict[str, str]:
    pins = doc["source_sha256"]
    if (
        not isinstance(pins, dict)
        or not pins
        or any(not isinstance(k, str) or not k.strip() for k in pins)
    ):
        raise ValueError("extended reviewed inputs require named source digests")
    hashes = {name: require_sha256(digest) for name, digest in pins.items()}
    if set(sources) != set(hashes) or any(
        not isinstance(sources[name], bytes) or sha256(sources[name]) != digest
        for name, digest in hashes.items()
    ):
        raise ValueError("extended reviewed source digest mismatch")
    return hashes
