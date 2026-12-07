"""Portable, source-bound bundles for isolated candidate qualification."""

from __future__ import annotations

import base64
from dataclasses import asdict
from pathlib import Path

from iuphar_target_class.reference_annotations import AcceptedReference
from iuphar_target_class.reference_catalog import Limits
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._extended_candidate import (
    IsolatedExtendedCandidate,
    _load_sources,
    _validate_profile,
    _verified_reference,
    load_isolated_extended_candidate,
)
from ._extended_candidate_rebuild import (
    _EXTENDED_FAMILY_CSV,
    _EXTENDED_TARGET_CSV,
    _rebuild_extended_candidate,
)
from ._manifest import checked_bytes, header, object_document, require_sha256, sha256


def _reference_bytes(reference: AcceptedReference) -> bytes:
    catalog = reference.catalog
    if (
        catalog.identity_edges
        or catalog.type_assertions
        or catalog.coverage
        or catalog.ledger
        or reference.family_aliases
    ):
        raise ValueError("unsupported isolated reference facts")
    return canonical_json_bytes(
        {
            "version": reference.version,
            "limits": asdict(catalog.limits),
            "families": [asdict(item) for item in reference.families],
            "memberships": [asdict(item) for item in catalog.memberships],
            "family_graph": [asdict(item) for item in catalog.family_graph],
        }
    )


def write_isolated_candidate_bundle(
    profile_path: Path, profile_sha256: str, destination: Path, *, limits: Limits
) -> str:
    """Write one immutable, fully source-bound qualification bundle."""
    candidate = load_isolated_extended_candidate(
        profile_path, profile_sha256, usage="isolated_qualification", limits=limits
    )
    profile = checked_bytes(profile_path, profile_sha256)
    profile_document = object_document(profile)
    sources, _ = _load_sources(profile_path.resolve(), profile_document)
    reference = _reference_bytes(candidate.reference)
    document = {
        "artifact": "bioetl_iuphar_isolated_candidate_bundle",
        "schema_version": 1,
        "acceptance": None,
        "profile": base64.b64encode(profile).decode("ascii"),
        "profile_sha256": profile_sha256,
        "snapshot": base64.b64encode(candidate.snapshot_bytes).decode("ascii"),
        "snapshot_sha256": candidate.snapshot_sha256,
        "sources": {
            name: base64.b64encode(raw).decode("ascii") for name, raw in sources.items()
        },
        "reference_sha256": sha256(reference),
        "limits": asdict(limits),
    }
    payload = canonical_json_bytes(document)
    with destination.open("xb") as stream:
        stream.write(payload)
    return sha256(payload)


def _decode_payload(
    document: dict[str, object],
) -> tuple[bytes, bytes, dict[str, bytes]]:
    try:
        profile_value = document["profile"]
        snapshot_value = document["snapshot"]
        if not isinstance(profile_value, str) or not isinstance(snapshot_value, str):
            raise ValueError("invalid bundle payload encoding")
        profile_raw = base64.b64decode(profile_value, validate=True)
        snapshot = base64.b64decode(snapshot_value, validate=True)
        encoded_sources = document["sources"]
        if not isinstance(encoded_sources, dict):
            raise ValueError("invalid bundle sources")
        if any(
            not isinstance(name, str) or not isinstance(raw, str)
            for name, raw in encoded_sources.items()
        ):
            raise ValueError("invalid bundle source encoding")
        sources = {
            name: base64.b64decode(raw, validate=True)
            for name, raw in encoded_sources.items()
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid isolated bundle payload") from exc
    return profile_raw, snapshot, sources


def _validate_source_digests(
    sources: dict[str, bytes], source_metadata: dict[str, object]
) -> None:
    if (
        set(sources) != {_EXTENDED_FAMILY_CSV, _EXTENDED_TARGET_CSV}
        or set(sources) != set(source_metadata)
        or any(
            not isinstance(metadata, dict)
            or metadata.get("path") != f"../2026.3.1/sources/reviewed/{name}"
            or sha256(sources[name]) != metadata.get("sha256")
            for name, metadata in source_metadata.items()
        )
    ):
        raise ValueError("isolated bundle source digest mismatch")


def load_isolated_candidate_bundle(
    path: Path, expected_sha256: str, *, usage: str, limits: Limits
) -> IsolatedExtendedCandidate:
    """Verify bundle, sources and computed reference without production admission."""
    if usage != "isolated_qualification":
        raise ValueError("extended candidate requires isolated_qualification usage")
    document = object_document(checked_bytes(path, expected_sha256))
    header(document, "bioetl_iuphar_isolated_candidate_bundle")
    if document.get("acceptance", False) is not None or document.get(
        "limits"
    ) != asdict(limits):
        raise ValueError("invalid isolated bundle acceptance or limits")
    profile_raw, snapshot, sources = _decode_payload(document)
    profile_hash = require_sha256(document.get("profile_sha256"))
    snapshot_hash = require_sha256(document.get("snapshot_sha256"))
    profile = object_document(profile_raw)
    header(profile, "bioetl_iuphar_extended_candidate_profile", versions=(2, 3))
    _validate_profile(profile)
    version = profile["schema_version"]
    assert type(version) is int
    source_metadata = profile.get("sources")
    snapshot_metadata = profile.get("snapshot")
    if not isinstance(source_metadata, dict) or not isinstance(snapshot_metadata, dict):
        raise ValueError("invalid candidate references")
    _validate_source_digests(sources, source_metadata)
    if (
        sha256(profile_raw) != profile_hash
        or sha256(snapshot) != snapshot_hash
        or snapshot_metadata.get("sha256") != snapshot_hash
        or snapshot
        != _rebuild_extended_candidate(sources, source_metadata, version=version)
    ):
        raise ValueError("isolated bundle candidate digest mismatch")
    reference = _verified_reference(snapshot, limits)
    if sha256(_reference_bytes(reference)) != require_sha256(
        document.get("reference_sha256")
    ):
        raise ValueError("isolated bundle reference digest mismatch")
    return IsolatedExtendedCandidate(snapshot, profile_hash, snapshot_hash, reference)
