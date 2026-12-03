"""Load pinned IUPHAR snapshots and offline candidates."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.reference_annotations import ExactScopeReference

from ._manifest import (
    checked_bytes,
    checked_document,
    header,
    referenced_path,
    text,
)
from ._manifest import object_document as object_document
from ._snapshot_family_names import _load_family_names
from ._snapshot_payloads import parse_target_payloads as parse_target_payloads
from ._snapshot_review_validation import (
    _FAMILY_CSV,
    _TARGET_CSV,
    _validate_reviewed_document,
)
from .snapshot_candidate import (
    verify_extended_snapshot_bundle as verify_extended_snapshot_bundle,
)
from .snapshot_candidate_base_loader import (
    attach_official_hgnc as attach_official_hgnc,
)
from .snapshot_candidate_base_loader import (
    load_snapshot_manifest as load_snapshot_manifest,
)
from .snapshot_candidate_loader import (
    LoadedIupharCandidate as LoadedIupharCandidate,
)
from .snapshot_candidate_loader import (
    load_extended_candidate as load_extended_candidate,
)
from .snapshot_candidate_review import (
    ACQUISITION_TARGETS_SOURCE as ACQUISITION_TARGETS_SOURCE,
)
from .snapshot_candidate_source_verification import _validate_candidate_reference_rows
from .snapshot_evidence import load_source_evidence as load_source_evidence
from .snapshot_models import (
    OUTPUT_NAMES as OUTPUT_NAMES,
)
from .snapshot_models import (
    REQUIRED_ACCEPTANCE_CHECKS as REQUIRED_ACCEPTANCE_CHECKS,
)
from .snapshot_models import (
    LoadedIupharProfile as LoadedIupharProfile,
)
from .snapshot_models import (
    LoadedIupharSnapshot as LoadedIupharSnapshot,
)
from .snapshot_reviewed_inputs import parse_extended_reviewed_inputs
from .supplemental_csv import SupplementalCsv as SupplementalCsv
from .supplemental_csv import SupplementalRecord as SupplementalRecord
from .supplemental_csv import parse_supplemental_csv


def _validate_reviewed_rows(raw: bytes, parsed: dict[str, SupplementalCsv]) -> None:
    """Decode the pinned review before validating its source records."""
    _validate_reviewed_document(object_document(raw), parsed)


def _load_candidate_reference(
    doc: dict[str, object], root: Path, snapshot: LoadedIupharSnapshot
) -> ExactScopeReference:
    if set(doc) != {
        "artifact",
        "schema_version",
        "snapshot_id",
        "snapshot_manifest_sha256",
        "candidate",
    }:
        raise ValueError("invalid candidate reference bundle fields")
    if (
        text(doc, "snapshot_id") != snapshot.snapshot.snapshot_id
        or doc.get("snapshot_manifest_sha256") != snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("reference bundle belongs to a different snapshot")
    candidate_path, candidate_hash = referenced_path(root, doc["candidate"])
    candidate = load_extended_candidate(candidate_path, candidate_hash)
    if (
        candidate.base.snapshot_manifest_sha256 != snapshot.snapshot_manifest_sha256
        or candidate.base.snapshot.snapshot_id != snapshot.snapshot.snapshot_id
    ):
        raise ValueError("candidate reference belongs to a different snapshot")
    if candidate.admission_policy.status != "APPROVED":
        raise ValueError("candidate reference requires an approved policy")
    reference = candidate.to_exact_scope_reference()
    _validate_candidate_reference_rows(
        candidate_path, candidate_hash, candidate.base, verify_extended_snapshot_bundle
    )
    if {item.family_id for item in reference.catalog.memberships} - {
        item.family_id for item in reference.family_names
    }:
        raise ValueError("accepted family name dictionary is incomplete")
    return reference


def load_reference_bundle(
    path: Path, expected_sha256: str, *, snapshot: LoadedIupharSnapshot
) -> ExactScopeReference:
    """Load a pinned exact-scope bundle; verified source bytes are not approval.

    Bundle v1 pins reviewed inputs directly; v2 pins a verified candidate and
    rechecks its reviewed facts against the source records before projection.
    The profile and its acceptance receipt independently bind this bundle hash.
    """
    path = path.resolve()
    doc = checked_document(path, expected_sha256)
    header(doc, "bioetl_iuphar_exact_scope_reference", versions=(1, 2))
    if doc["schema_version"] == 2:
        return _load_candidate_reference(doc, path.parent, snapshot)
    if set(doc) != {
        "artifact",
        "schema_version",
        "snapshot_id",
        "snapshot_manifest_sha256",
        "dictionary_version",
        "reviewed_inputs",
        "sources",
        "family_names",
    }:
        raise ValueError("invalid exact-scope reference bundle fields")
    if (
        text(doc, "snapshot_id") != snapshot.snapshot.snapshot_id
        or doc.get("snapshot_manifest_sha256") != snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("reference bundle belongs to a different snapshot")
    refs = doc.get("sources")
    if not isinstance(refs, dict) or set(refs) != {
        _TARGET_CSV,
        _FAMILY_CSV,
    }:
        raise ValueError("reference bundle requires both supplemental sources")
    sources = {}
    hashes = {}
    parsed = {}
    for name, ref in refs.items():
        source_path, digest = referenced_path(path.parent, ref)
        sources[name] = checked_bytes(source_path, digest)
        hashes[name] = digest
        parsed[name] = parse_supplemental_csv(sources[name], name)
    review_path, review_hash = referenced_path(path.parent, doc.get("reviewed_inputs"))
    review_raw = checked_bytes(review_path, review_hash)
    catalog = parse_extended_reviewed_inputs(review_raw, sources=sources)
    _validate_reviewed_rows(review_raw, parsed)
    raw_names = doc.get("family_names")
    if not isinstance(raw_names, list) or len(raw_names) > catalog.limits.max_records:
        raise ValueError("invalid family name dictionary")
    names = _load_family_names(raw_names, hashes, parsed)
    if {item.family_id for item in catalog.memberships} - {
        item.family_id for item in names
    }:
        raise ValueError("accepted family name dictionary is incomplete")
    return ExactScopeReference(
        snapshot.snapshot.snapshot_id,
        text(doc, "dictionary_version"),
        catalog,
        tuple(names),
    )


__all__ = [
    "OUTPUT_NAMES",
    "REQUIRED_ACCEPTANCE_CHECKS",
    "LoadedIupharCandidate",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "load_extended_candidate",
    "load_reference_bundle",
    "load_snapshot_manifest",
    "parse_target_payloads",
]
