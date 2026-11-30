"""Compile source-verified IUPHAR snapshot payloads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    MATCHING_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._manifest import (
    sha256,
)
from ._official_target_projection import project_official_export
from .snapshot_candidate_source_verification import _snapshot_identity
from .snapshot_evidence import SourceEvidence
from .snapshot_reviewed_inputs import parse_reviewed_inputs

SNAPSHOT_FORMAT = "gtopdb_target_species_payload_v2"
_SNAPSHOT_JSON = "snapshot.json"
_PROFILE_JSON = "profile.json"
_REVIEWED_INPUTS_JSON = "reviewed-inputs.json"


@dataclass(frozen=True, slots=True)
class SnapshotBundle:
    files: Mapping[str, bytes]
    snapshot_sha256: str
    profile_sha256: str


def _reference(path: str, payload: bytes) -> dict[str, str]:
    return {"path": path, "sha256": sha256(payload)}


def _source_files(evidence: SourceEvidence) -> dict[str, bytes]:
    files = {
        "sources/acquisition/acquisition.json": evidence.acquisition_bytes,
        "sources/coverage/coverage.json": evidence.coverage_bytes,
    }
    for directory, sources in (
        ("sources/acquisition", evidence.acquisition_files),
        ("sources/coverage", evidence.coverage_files),
    ):
        for relative, payload in sources.items():
            name = directory + "/" + relative
            if name in files:
                raise ValueError("source receipt path collides with a raw artifact")
            files[name] = payload
    return files


def compile_snapshot_bundle(
    evidence: SourceEvidence,
    *,
    matching_policy_version: str = MATCHING_POLICY_VERSION,
    reviewed_inputs: bytes | None = None,
    supplemental_csvs: Mapping[str, bytes] | None = None,
) -> SnapshotBundle:
    """Derive every target/audit byte from verified raw acquisition and scope."""
    if matching_policy_version not in {
        MATCHING_POLICY_VERSION,
        *ANCHOR_PRIORITY_POLICIES,
    }:
        raise ValueError("unsupported IUPHAR matching policy")
    projection = project_official_export(evidence)
    files = _source_files(evidence)
    files.update(
        {"targets.json": projection.targets, "projection-audit.json": projection.audit}
    )
    reviewed_sources = dict(supplemental_csvs or {})
    if reviewed_inputs is not None:
        if matching_policy_version != REVIEWED_CLASS_POLICY_VERSION:
            raise ValueError("reviewed inputs require the reviewed matching policy")
        review = parse_reviewed_inputs(reviewed_inputs)
        if {
            name: sha256(raw) for name, raw in reviewed_sources.items()
        } != review.source_hashes:
            raise ValueError(
                "supplemental CSV bytes differ from reviewed source digests"
            )
        files[_REVIEWED_INPUTS_JSON] = reviewed_inputs
    elif reviewed_sources:
        raise ValueError("supplemental CSVs require reviewed inputs")
    identity = _snapshot_identity(evidence, projection.targets, reviewed_inputs)
    snapshot = {
        "artifact": "bioetl_iuphar_snapshot",
        "schema_version": 2,
        "format": SNAPSHOT_FORMAT,
        "annotation_capability": "family_only",
        "snapshot_id": "gtopdb:" + evidence.provider_release + ":" + identity,
        "provider_release": evidence.provider_release,
        "retrieved_at": evidence.retrieved_at,
        "targets": _reference("targets.json", projection.targets),
        "projection_audit": _reference("projection-audit.json", projection.audit),
        "acquisition": _reference(
            "sources/acquisition/acquisition.json", evidence.acquisition_bytes
        ),
        "coverage": _reference(
            "sources/coverage/coverage.json", evidence.coverage_bytes
        ),
    }
    if reviewed_inputs is not None:
        snapshot["reviewed_inputs"] = _reference(_REVIEWED_INPUTS_JSON, reviewed_inputs)
        if reviewed_sources:
            references = {}
            for name, raw in sorted(reviewed_sources.items()):
                path = f"sources/reviewed/{name}"
                files[path] = raw
                references[name] = _reference(path, raw)
            snapshot["supplemental_csvs"] = references
    files[_SNAPSHOT_JSON] = canonical_json_bytes(snapshot)
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 2,
        "snapshot": _reference(_SNAPSHOT_JSON, files[_SNAPSHOT_JSON]),
        "acceptance": None,
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": LOCAL_CATALOG_VERSION,
        "classification_schema_version": "3.1.0",
        "matching_policy_version": matching_policy_version,
    }
    files[_PROFILE_JSON] = canonical_json_bytes(profile)
    return SnapshotBundle(
        MappingProxyType(files),
        sha256(files[_SNAPSHOT_JSON]),
        sha256(files[_PROFILE_JSON]),
    )
