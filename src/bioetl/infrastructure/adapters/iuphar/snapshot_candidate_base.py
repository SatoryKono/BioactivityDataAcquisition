"""Compile source-verified IUPHAR snapshot payloads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    GOLD_FAMILY_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
    REVIEWED_CLASS_POLICIES,
)
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_bytes

from .gold_family_approvals import GOLD_FAMILY_ROLE, GoldFamilyRegistry
from .snapshot_candidate_source_verification import _snapshot_identity
from .snapshot_evidence import SourceEvidence
from .snapshot_reviewed_inputs import parse_reviewed_inputs
from .snapshot_species_review import compile_species_projection, species_references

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
    return {"path": path, "sha256": sha256_bytes(payload)}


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


def _reviewed_references(
    files: dict[str, bytes],
    matching_policy: str,
    reviewed_inputs: bytes | None,
    supplemental_csvs: Mapping[str, bytes] | None,
) -> dict[str, object]:
    if reviewed_inputs is None:
        if supplemental_csvs:
            raise ValueError("supplemental CSVs require reviewed inputs")
        return {}
    if matching_policy not in REVIEWED_CLASS_POLICIES:
        raise ValueError("reviewed inputs require the reviewed matching policy")
    review = parse_reviewed_inputs(reviewed_inputs)
    sources = dict(supplemental_csvs or {})
    if {
        name: sha256_bytes(raw) for name, raw in sources.items()
    } != review.source_hashes:
        raise ValueError("supplemental CSV bytes differ from reviewed source digests")
    files[_REVIEWED_INPUTS_JSON] = reviewed_inputs
    result: dict[str, object] = {
        "reviewed_inputs": _reference(_REVIEWED_INPUTS_JSON, reviewed_inputs)
    }
    if sources:
        references = {}
        for name, raw in sorted(sources.items()):
            path = f"sources/reviewed/{name}"
            files[path] = raw
            references[name] = _reference(path, raw)
        result["supplemental_csvs"] = references
    return result


def _check_gold_inputs(
    matching_policy: str,
    registry: GoldFamilyRegistry | None,
    reviewed_inputs: bytes | None,
    species_review: bytes | None,
) -> None:
    if matching_policy == GOLD_FAMILY_POLICY_VERSION:
        if registry is None or reviewed_inputs is None:
            raise ValueError(
                "Gold family policy requires a pinned registry and reviewed inputs"
            )
    elif registry is not None or species_review is not None:
        raise ValueError(
            "Gold family approvals and species review require the Gold family policy"
        )


def compile_snapshot_bundle(
    evidence: SourceEvidence,
    *,
    matching_policy_version: str = MATCHING_POLICY_VERSION,
    reviewed_inputs: bytes | None = None,
    supplemental_csvs: Mapping[str, bytes] | None = None,
    gold_family_approvals: GoldFamilyRegistry | None = None,
    species_review: bytes | None = None,
) -> SnapshotBundle:
    """Derive every target/audit byte from verified raw acquisition and scope."""
    if matching_policy_version not in {
        MATCHING_POLICY_VERSION,
        *ANCHOR_PRIORITY_POLICIES,
    }:
        raise ValueError("unsupported IUPHAR matching policy")
    _check_gold_inputs(
        matching_policy_version, gold_family_approvals, reviewed_inputs, species_review
    )
    files = _source_files(evidence)
    reviewed = _reviewed_references(
        files, matching_policy_version, reviewed_inputs, supplemental_csvs
    )
    if gold_family_approvals is not None:
        files[gold_family_approvals.filename] = gold_family_approvals.payload
    projection = compile_species_projection(evidence, files, species_review)
    files.update(
        {"targets.json": projection.targets, "projection-audit.json": projection.audit}
    )
    identity = _snapshot_identity(
        evidence, projection.targets, reviewed_inputs, species_review
    )
    snapshot: dict[str, object] = {
        **reviewed,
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
    if species_review is not None:
        snapshot.update(species_references(files))
    files[_SNAPSHOT_JSON] = canonical_json_bytes(snapshot)
    profile: dict[str, object] = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 2,
        "snapshot": _reference(_SNAPSHOT_JSON, files[_SNAPSHOT_JSON]),
        "acceptance": None,
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": LOCAL_CATALOG_VERSION,
        "classification_schema_version": "3.1.0",
        "matching_policy_version": matching_policy_version,
    }
    if gold_family_approvals is not None:
        profile[GOLD_FAMILY_ROLE] = _reference(
            gold_family_approvals.filename, gold_family_approvals.payload
        )
    files[_PROFILE_JSON] = canonical_json_bytes(profile)
    return SnapshotBundle(
        MappingProxyType(files),
        sha256_bytes(files[_SNAPSHOT_JSON]),
        sha256_bytes(files[_PROFILE_JSON]),
    )
