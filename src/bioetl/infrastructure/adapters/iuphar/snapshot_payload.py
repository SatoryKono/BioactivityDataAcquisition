"""Deterministic offline publication of a source-verified species snapshot."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    MATCHING_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._manifest import (
    checked_bytes,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
)
from ._official_target_projection import project_official_export
from ._official_targets_csv import OfficialProjection
from .admission_policy import validate_admission_policy
from .snapshot_evidence import SourceEvidence, load_source_evidence
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
    parse_reviewed_inputs,
)
from .supplemental_csv import parse_supplemental_csv

SNAPSHOT_FORMAT = "gtopdb_target_species_payload_v2"
_SNAPSHOT_JSON = "snapshot.json"
_BASE_SNAPSHOT_JSON = "base-snapshot.json"
_PROFILE_JSON = "profile.json"
_REVIEWED_INPUTS_JSON = "reviewed-inputs.json"
EXTENDED_SNAPSHOT_FORMAT = "gtopdb_extended_candidate_v1"
_EXTENDED_SOURCES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})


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


def compile_extended_snapshot_bundle(
    evidence: SourceEvidence,
    *,
    reviewed_inputs: bytes,
    admission_policy: bytes,
    supplemental_csvs: Mapping[str, bytes],
    normalization_sha256: str,
) -> SnapshotBundle:
    """Compile an offline candidate, not an accepted or live-loadable profile."""
    require_sha256(normalization_sha256)
    if set(supplemental_csvs) != _EXTENDED_SOURCES:
        raise ValueError("extended candidate requires the two supported source names")
    for name, raw in supplemental_csvs.items():
        parse_supplemental_csv(raw, name)
    policy = validate_admission_policy(object_document(admission_policy))
    if (
        object_document(reviewed_inputs).get("artifact")
        == "bioetl_iuphar_draft_observations"
    ):
        if policy.status != "DRAFT":
            raise ValueError("draft observations require a draft policy")
        catalog = parse_draft_observations(
            reviewed_inputs, sources=supplemental_csvs, limits=policy.limits
        )
    else:
        catalog = parse_extended_reviewed_inputs(
            reviewed_inputs, sources=supplemental_csvs
        )
    if catalog.limits != policy.limits:
        raise ValueError("reviewed catalog and admission policy limits differ")
    if policy.status == "DRAFT" and (
        catalog.identity_edges
        or catalog.memberships
        or catalog.family_graph
        or catalog.type_assertions
        or catalog.coverage
        or any(entry.decision != "unresolved" for entry in catalog.ledger)
    ):
        raise ValueError("draft policy cannot admit reviewed facts or coverage")
    base = compile_snapshot_bundle(evidence)
    files = dict(base.files)
    files[_BASE_SNAPSHOT_JSON] = files.pop(_SNAPSHOT_JSON)
    files.pop(_PROFILE_JSON)
    files[_REVIEWED_INPUTS_JSON] = reviewed_inputs
    files["admission-policy.json"] = admission_policy
    source_refs = {}
    for name, raw in sorted(supplemental_csvs.items()):
        path = f"sources/reviewed/{name}"
        files[path] = raw
        source_refs[name] = _reference(path, raw)
    snapshot = {
        "artifact": "bioetl_iuphar_extended_snapshot_candidate",
        "schema_version": 1,
        "format": EXTENDED_SNAPSHOT_FORMAT,
        "base_snapshot": _reference(_BASE_SNAPSHOT_JSON, files[_BASE_SNAPSHOT_JSON]),
        "reviewed_inputs": _reference(_REVIEWED_INPUTS_JSON, reviewed_inputs),
        "admission_policy": _reference("admission-policy.json", admission_policy),
        "supplemental_csvs": source_refs,
        "normalization_sha256": normalization_sha256,
    }
    files[_SNAPSHOT_JSON] = canonical_json_bytes(snapshot)
    files[_PROFILE_JSON] = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_extended_candidate_profile",
            "schema_version": 1,
            "snapshot": _reference(_SNAPSHOT_JSON, files[_SNAPSHOT_JSON]),
            "acceptance": None,
        }
    )
    return SnapshotBundle(
        MappingProxyType(files),
        sha256(files[_SNAPSHOT_JSON]),
        sha256(files[_PROFILE_JSON]),
    )


def verify_extended_snapshot_bundle(root: Path, profile_sha256: str) -> SnapshotBundle:
    """Reload and recompile every candidate dependency using an externally pinned profile."""
    root = root.resolve()
    profile = object_document(checked_bytes(root / _PROFILE_JSON, profile_sha256))
    if (
        set(profile) != {"artifact", "schema_version", "snapshot", "acceptance"}
        or profile["artifact"] != "bioetl_iuphar_extended_candidate_profile"
        or type(profile["schema_version"]) is not int
        or profile["schema_version"] != 1
        or profile["acceptance"] is not None
    ):
        raise ValueError("unsupported extended candidate profile")
    path, digest = referenced_path(root, profile["snapshot"])
    snapshot = object_document(checked_bytes(path, digest))
    if (
        set(snapshot)
        != {
            "artifact",
            "schema_version",
            "format",
            "base_snapshot",
            "reviewed_inputs",
            "admission_policy",
            "supplemental_csvs",
            "normalization_sha256",
        }
        or snapshot["artifact"] != "bioetl_iuphar_extended_snapshot_candidate"
        or type(snapshot["schema_version"]) is not int
        or snapshot["schema_version"] != 1
        or snapshot["format"] != EXTENDED_SNAPSHOT_FORMAT
    ):
        raise ValueError("unsupported extended candidate snapshot")

    def read_ref(reference: object) -> bytes:
        ref_path, ref_hash = referenced_path(root, reference)
        return checked_bytes(ref_path, ref_hash)

    base = object_document(read_ref(snapshot["base_snapshot"]))
    acq, acq_hash = referenced_path(root, base.get("acquisition"))
    coverage, coverage_hash = referenced_path(root, base.get("coverage"))
    evidence = load_source_evidence(acq, acq_hash, coverage, coverage_hash)
    refs = snapshot["supplemental_csvs"]
    if not isinstance(refs, dict) or set(refs) != _EXTENDED_SOURCES:
        raise ValueError("unsupported extended candidate sources")
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=read_ref(snapshot["reviewed_inputs"]),
        admission_policy=read_ref(snapshot["admission_policy"]),
        supplemental_csvs={name: read_ref(ref) for name, ref in refs.items()},
        normalization_sha256=require_sha256(snapshot["normalization_sha256"]),
    )
    for name, content in bundle.files.items():
        if checked_bytes(root / name, sha256(content)) != content:
            raise ValueError("extended candidate differs from recompiled bytes")
    return bundle


def publish_extended_snapshot_bundle(bundle: SnapshotBundle, output_dir: Path) -> None:
    """Publish atomically without replacing an existing destination (Linux)."""
    output = output_dir.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".iuphar-candidate-", dir=output.parent))
    try:
        for relative, content in sorted(bundle.files.items()):
            dest = staging / relative
            if not dest.resolve().is_relative_to(staging.resolve()):
                raise ValueError("snapshot output escapes the bundle directory")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(content)
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise OSError(errno.ENOTSUP, "atomic no-replace rename unavailable")
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(staging), -100, os.fsencode(output), 1) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(output))
    finally:
        if staging.exists():
            shutil.rmtree(staging)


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


def verify_snapshot_sources(
    document: Mapping[str, object], root: Path, targets: bytes
) -> tuple[SourceEvidence, OfficialProjection, bytes | None]:
    """Recompute published projections; manifest flags cannot establish admission."""
    acquisition, acquisition_hash = referenced_path(root, document.get("acquisition"))
    coverage, coverage_hash = referenced_path(root, document.get("coverage"))
    evidence = load_source_evidence(
        acquisition, acquisition_hash, coverage, coverage_hash
    )
    projection = project_official_export(evidence)
    if targets != projection.targets:
        raise ValueError(
            "snapshot targets differ from the verified official source projection"
        )
    if (
        document.get("provider_release") != evidence.provider_release
        or document.get("retrieved_at") != evidence.retrieved_at
    ):
        raise ValueError(
            "snapshot release or timestamp differs from acquisition evidence"
        )
    if document.get("annotation_capability") != "family_only":
        raise ValueError("snapshot claims unsupported direct target-type capability")
    reviewed_inputs = None
    if "reviewed_inputs" in document:
        review, review_hash = referenced_path(root, document["reviewed_inputs"])
        reviewed_inputs = checked_bytes(review, review_hash)
        _verify_supplemental_files(document, root, reviewed_inputs)
    identity = _snapshot_identity(evidence, projection.targets, reviewed_inputs)
    if (
        document.get("snapshot_id")
        != "gtopdb:" + evidence.provider_release + ":" + identity
    ):
        raise ValueError("snapshot identity differs from source-derived bytes")
    return evidence, projection, reviewed_inputs


def _verify_supplemental_files(
    document: Mapping[str, object], root: Path, reviewed_inputs: bytes
) -> None:
    references = document.get("supplemental_csvs", {})
    hashes = parse_reviewed_inputs(reviewed_inputs).source_hashes
    if not isinstance(references, Mapping) or references.keys() != hashes.keys():
        raise ValueError("snapshot supplemental CSV manifest differs from review")
    for name, expected_hash in hashes.items():
        path, digest = referenced_path(root, references[name])
        if digest != expected_hash:
            raise ValueError("snapshot supplemental CSV digest differs from review")
        checked_bytes(path, digest)


def _snapshot_identity(
    evidence: SourceEvidence, targets: bytes, reviewed_inputs: bytes | None
) -> str:
    source_bytes = evidence.acquisition_bytes + evidence.coverage_bytes + targets
    if reviewed_inputs is not None:
        source_bytes += b"\x00reviewed-inputs\x00" + bytes.fromhex(
            sha256(reviewed_inputs)
        )
    return sha256(source_bytes)


def build_snapshot_bundle(
    *,
    acquisition: Path,
    acquisition_sha256: str,
    coverage: Path,
    coverage_sha256: str,
    output_dir: Path,
    matching_policy_version: str = MATCHING_POLICY_VERSION,
    reviewed_inputs: Path | None = None,
    reviewed_inputs_sha256: str | None = None,
    supplemental_csv_dir: Path | None = None,
) -> SnapshotBundle:
    """Write a new immutable bundle only after all input/source checks succeed."""
    evidence = load_source_evidence(
        acquisition, acquisition_sha256, coverage, coverage_sha256
    )
    if (reviewed_inputs is None) != (reviewed_inputs_sha256 is None):
        raise ValueError("reviewed inputs require a path and SHA-256")
    review = (
        checked_bytes(reviewed_inputs, reviewed_inputs_sha256)
        if reviewed_inputs is not None and reviewed_inputs_sha256 is not None
        else None
    )
    if review is None and supplemental_csv_dir is not None:
        raise ValueError("supplemental CSV directory requires reviewed inputs")
    sources = (
        {
            name: checked_bytes(supplemental_csv_dir / name, digest)
            for name, digest in parse_reviewed_inputs(review).source_hashes.items()
        }
        if review is not None and supplemental_csv_dir is not None
        else None
    )
    bundle = compile_snapshot_bundle(
        evidence,
        matching_policy_version=matching_policy_version,
        reviewed_inputs=review,
        supplemental_csvs=sources,
    )
    output = output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for relative, content in sorted(bundle.files.items()):
        destination = output / relative
        if not destination.resolve().is_relative_to(output):
            raise ValueError("snapshot output escapes the bundle directory")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(content)
    return bundle
