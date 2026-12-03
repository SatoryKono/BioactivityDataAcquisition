"""Source verification for published IUPHAR snapshots."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ._manifest import checked_bytes, object_document, referenced_path, sha256
from ._official_target_projection import project_official_export
from ._official_targets_csv import OfficialProjection, _official_record, _read_export
from ._snapshot_family_names import _load_family_names
from ._snapshot_review_validation import (
    _FAMILY_CSV,
    _TARGET_CSV,
    _validate_candidate_type_pairs,
    _validate_supplemental_candidate_assertion,
)
from .snapshot_candidate_review import (
    ACQUISITION_TARGETS_SOURCE,
    _official_identity_valid,
    _official_membership_valid,
)
from .snapshot_evidence import SourceEvidence, load_source_evidence
from .snapshot_reviewed_inputs import parse_reviewed_inputs
from .supplemental_csv import SupplementalCsv, parse_supplemental_csv

if TYPE_CHECKING:
    from .snapshot_candidate_base import SnapshotBundle
    from .snapshot_models import LoadedIupharSnapshot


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


def _validate_candidate_reference_rows(
    bundle: SnapshotBundle,
    root: Path,
    snapshot: LoadedIupharSnapshot,
) -> None:
    """Check a verified candidate's decisions against its pinned source records."""
    review = object_document(bundle.files["reviewed-inputs.json"])
    if review["coverage"] or review["ledger"]:
        raise ValueError("candidate coverage and ledger need separately verified proof")
    parsed = {
        name: parse_supplemental_csv(bundle.files[f"sources/reviewed/{name}"], name)
        for name in (_TARGET_CSV, _FAMILY_CSV)
    }
    acquisition, acquisition_hash = referenced_path(
        root, snapshot.manifest["acquisition"]
    )
    coverage, coverage_hash = referenced_path(root, snapshot.manifest["coverage"])
    evidence = load_source_evidence(
        acquisition, acquisition_hash, coverage, coverage_hash
    )
    raw = evidence.raw_artifacts.get("targets_csv")
    if raw is None:
        raise ValueError("candidate acquisition targets are missing")
    official = _read_export(raw, evidence.provider_release)
    _validate_candidate_assertions(review, parsed, official)
    _validate_candidate_family_names(review, parsed, official)
    _validate_candidate_type_pairs(review, parsed)


def validate_value_candidate_other_rows(
    review: dict[str, object], sources: Mapping[str, bytes], evidence: SourceEvidence
) -> None:
    """Recheck non-HGNC relations in a v4 candidate after value verification."""
    official = _read_export(
        sources[ACQUISITION_TARGETS_SOURCE], evidence.provider_release
    )
    parsed = {
        name: parse_supplemental_csv(sources[name], name)
        for name in (_TARGET_CSV, _FAMILY_CSV)
    }
    identities = cast("list[dict[str, object]]", review["identity_edges"])
    hgnc_scope = {
        "namespace": "hgnc",
        "field": "name",
        "taxon": "9606",
        "entity": "target",
        "component": None,
    }
    other = {
        **review,
        "identity_edges": [r for r in identities if r["scope"] != hgnc_scope],
    }
    _validate_candidate_assertions(other, parsed, official)
    _validate_candidate_family_names(review, parsed, official)
    _validate_candidate_type_pairs(review, parsed)


def _validate_candidate_assertions(
    review: dict[str, object],
    parsed: dict[str, SupplementalCsv],
    official: list[dict[str, str]],
) -> None:
    """Validate each reviewed relation against its own source and scope."""
    for kind in ("identity_edges", "memberships", "family_graph", "type_assertions"):
        assertions = review[kind]
        if not isinstance(assertions, list):
            raise ValueError("reviewed relations must be a list")
        for assertion in assertions:
            if not isinstance(assertion, dict):
                raise ValueError("reviewed relation must be an object")
            provenance = assertion.get("provenance")
            if not isinstance(provenance, dict):
                raise ValueError("reviewed provenance must be an object")
            if provenance.get("source") == ACQUISITION_TARGETS_SOURCE:
                _validate_official_candidate_assertion(
                    kind, assertion, official, assertions, review["identity_edges"]
                )
            else:
                _validate_supplemental_candidate_assertion(kind, assertion, parsed)


def _validate_official_candidate_assertion(
    kind: str,
    assertion: dict[str, object],
    official: list[dict[str, str]],
    assertions: list[dict[str, object]],
    identities: object,
) -> None:
    if kind == "identity_edges":
        valid = _official_identity_valid(assertion, official, assertions)
    elif kind == "memberships":
        valid = _official_membership_valid(assertion, official, assertions, identities)
    else:
        valid = False
    if not valid:
        raise ValueError(f"{kind} differs from its pinned official rows or scope")


def _validate_candidate_family_names(
    review: dict[str, object],
    parsed: dict[str, SupplementalCsv],
    official: list[dict[str, str]],
) -> None:
    hashes = {name: source.sha256 for name, source in parsed.items()}
    names = review["family_definitions"]
    limits = review["limits"]
    if (
        not isinstance(names, list)
        or not isinstance(limits, dict)
        or type(limits.get("max_records")) is not int
        or len(names) > limits["max_records"]
    ):
        raise ValueError("invalid candidate family name dictionary")
    supplemental_names: list[object] = []
    for item in names:
        if not isinstance(item, dict) or not isinstance(item.get("provenance"), dict):
            raise ValueError("invalid candidate family name provenance")
        if item["provenance"].get("source") == ACQUISITION_TARGETS_SOURCE:
            row = _official_record(item, official)
            if row is None or (item.get("family_id"), item.get("name")) != (
                row.get("Family id"),
                row.get("Family name"),
            ):
                raise ValueError("family name differs from its pinned official row")
        else:
            supplemental_names.append(item)
    _load_family_names(supplemental_names, hashes, parsed)
