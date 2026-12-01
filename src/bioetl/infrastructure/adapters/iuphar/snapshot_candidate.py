"""Offline extended snapshot candidate construction and publication."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from iuphar_target_class import (
    identifier_normalization,
    identifier_roles,
    identity_channels,
    normalization,
    policy,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._manifest import (
    checked_bytes,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
)
from ._snapshot_extended_review import ReviewedReferenceCatalog
from .admission_policy import validate_admission_policy
from .snapshot_candidate_base import SnapshotBundle, compile_snapshot_bundle
from .snapshot_evidence import SourceEvidence, load_source_evidence
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
)
from .supplemental_csv import parse_supplemental_csv

_SNAPSHOT_JSON = "snapshot.json"
_BASE_SNAPSHOT_JSON = "base-snapshot.json"
_PROFILE_JSON = "profile.json"
_REVIEWED_INPUTS_JSON = "reviewed-inputs.json"
EXTENDED_SNAPSHOT_FORMAT = "gtopdb_extended_candidate_v1"
_EXTENDED_SOURCES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})


def normalization_fingerprint() -> str:
    """Bind the candidate to the installed normalization implementation and policy.

    Hash complete source modules rather than a manually maintained version label:
    normalization uses identifier parsers, channel projections, and policy.
    This is separate from the EX-007 literal CSV candidate format.
    """
    modules = (
        identifier_normalization,
        identifier_roles,
        identity_channels,
        normalization,
        policy,
    )
    sources = {}
    for module in modules:
        loader = module.__spec__.loader if module.__spec__ else None
        get_source = getattr(loader, "get_source", None)
        source = get_source(module.__name__) if get_source else None
        if source is None:
            raise ValueError(f"normalization source unavailable: {module.__name__}")
        sources[module.__name__] = sha256(source.encode("utf-8"))
    return sha256(canonical_json_bytes(sources))


def _reference(path: str, payload: bytes) -> dict[str, str]:
    return {"path": path, "sha256": sha256(payload)}


def compile_extended_snapshot_bundle(
    evidence: SourceEvidence,
    *,
    reviewed_inputs: bytes,
    admission_policy: bytes,
    supplemental_csvs: Mapping[str, bytes],
    normalization_sha256: str | None = None,
) -> SnapshotBundle:
    """Compile an offline candidate, not an accepted or live-loadable profile."""
    actual_normalization = normalization_fingerprint()
    if normalization_sha256 is not None and (
        require_sha256(normalization_sha256) != actual_normalization
    ):
        raise ValueError(
            "normalization fingerprint does not match installed implementation"
        )
    sources = dict(supplemental_csvs)
    if set(sources) != _EXTENDED_SOURCES:
        raise ValueError("extended candidate requires the two supported source names")
    for name, raw in sources.items():
        parse_supplemental_csv(raw, name)
    policy = validate_admission_policy(object_document(admission_policy))
    if (
        object_document(reviewed_inputs).get("artifact")
        == "bioetl_iuphar_draft_observations"
    ):
        if policy.status != "DRAFT":
            raise ValueError("draft observations require a draft policy")
        catalog = parse_draft_observations(
            reviewed_inputs, sources=sources, limits=policy.limits
        )
    else:
        catalog = parse_extended_reviewed_inputs(reviewed_inputs, sources=sources)
    if catalog.limits != policy.limits:
        raise ValueError("reviewed catalog and admission policy limits differ")
    if policy.status == "DRAFT" and (
        catalog.identity_edges
        or catalog.memberships
        or catalog.family_graph
        or catalog.type_assertions
        or catalog.coverage
        or (
            isinstance(catalog, ReviewedReferenceCatalog)
            and (catalog.family_definitions or catalog.type_pairs)
        )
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
    for name, raw in sorted(sources.items()):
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
        "normalization_sha256": actual_normalization,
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


def _validate_profile(profile: dict[str, object]) -> None:
    if (
        set(profile) != {"artifact", "schema_version", "snapshot", "acceptance"}
        or profile["artifact"] != "bioetl_iuphar_extended_candidate_profile"
        or type(profile["schema_version"]) is not int
        or profile["schema_version"] != 1
        or profile["acceptance"] is not None
    ):
        raise ValueError("unsupported extended candidate profile")


def _validate_snapshot(snapshot: dict[str, object]) -> None:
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


def _checked_under_root(root: Path, relative: str, expected_sha256: str) -> bytes:
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("IUPHAR artifact reference escapes its manifest directory")
    return checked_bytes(path, expected_sha256)


def verify_extended_snapshot_bundle(root: Path, profile_sha256: str) -> SnapshotBundle:
    """Reload and recompile every candidate dependency using an externally pinned profile."""
    root = root.resolve()
    profile = object_document(_checked_under_root(root, _PROFILE_JSON, profile_sha256))
    _validate_profile(profile)
    path, digest = referenced_path(root, profile["snapshot"])
    snapshot = object_document(checked_bytes(path, digest))
    _validate_snapshot(snapshot)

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
    if bundle.profile_sha256 != profile_sha256:
        raise ValueError("extended candidate profile differs from pinned profile")
    for name, content in bundle.files.items():
        if _checked_under_root(root, name, sha256(content)) != content:
            raise ValueError("extended candidate differs from recompiled bytes")
    return bundle


def publish_extended_snapshot_bundle(bundle: SnapshotBundle, output_dir: Path) -> None:
    """Publish atomically without replacing an existing destination."""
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
        _publish_directory(staging, output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _publish_directory(staging: Path, output: Path) -> None:
    # Windows rename refuses an existing destination; POSIX rename does not.
    if os.name == "nt":
        staging.rename(output)
        return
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
