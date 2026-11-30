"""Load pinned profiles without treating a caller's completeness flag as proof."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from iuphar_target_class.identifier_roles import normalize_hgnc_ids
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_catalog import ReferenceCatalog
from iuphar_target_class.reviewed_catalog import merge_reviewed_catalog
from iuphar_target_class.snapshot import Completeness, assess_completeness

from ._manifest import (
    checked_bytes,
    checked_document,
    header,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
    text,
)
from ._official_targets_csv import _groups, _read_export
from ._snapshot_payloads import (
    identifier,
    parse_target_payloads,
    parse_target_species_payloads,
)
from .admission_policy import AdmissionPolicy, validate_admission_policy
from .snapshot_models import (
    OUTPUT_NAMES,
    REQUIRED_ACCEPTANCE_CHECKS,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
)
from .snapshot_payload import (
    SNAPSHOT_FORMAT,
    verify_extended_snapshot_bundle,
    verify_snapshot_sources,
)
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
    parse_reviewed_inputs,
)


@dataclass(frozen=True, slots=True)
class LoadedIupharCandidate:
    """Verified offline candidate; it is not an admitted live profile."""

    base: LoadedIupharSnapshot
    reference_catalog: ReferenceCatalog
    admission_policy: AdmissionPolicy
    profile_sha256: str
    snapshot_sha256: str


def load_extended_candidate(path: Path, expected_sha256: str) -> LoadedIupharCandidate:
    """Load a candidate for qualification only, after rebuilding its entire closure."""
    path = path.resolve()
    if path.name != "profile.json":
        raise ValueError("extended candidate profile must be named profile.json")
    bundle = verify_extended_snapshot_bundle(path.parent, expected_sha256)
    sources = {
        name: bundle.files[f"sources/reviewed/{name}"]
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    review = bundle.files["reviewed-inputs.json"]
    policy = validate_admission_policy(
        object_document(bundle.files["admission-policy.json"])
    )
    if object_document(review).get("artifact") == "bioetl_iuphar_draft_observations":
        catalog = parse_draft_observations(
            review, sources=sources, limits=policy.limits
        )
    else:
        catalog = parse_extended_reviewed_inputs(review, sources=sources)
    return LoadedIupharCandidate(
        base=load_snapshot_manifest(
            path.parent / "base-snapshot.json",
            sha256(bundle.files["base-snapshot.json"]),
        ),
        reference_catalog=catalog,
        admission_policy=policy,
        profile_sha256=bundle.profile_sha256,
        snapshot_sha256=bundle.snapshot_sha256,
    )


def _required_strings(document: Mapping[str, object], key: str) -> tuple[str, ...]:
    values = document.get(key)
    if (
        not isinstance(values, list)
        or not values
        or any(not isinstance(item, str) or not item for item in values)
    ):
        raise ValueError(f"expected a nonempty string list: {key}")
    if len(values) != len(set(values)):
        raise ValueError(f"duplicate scope entry: {key}")
    return tuple(values)


def _completeness(
    document: Mapping[str, object],
    snapshot_rows: int,
    actual_types: frozenset[str],
) -> Completeness:
    expected = document.get("expected_target_count")
    if isinstance(expected, bool) or not isinstance(expected, int) or expected <= 0:
        raise ValueError("snapshot needs a positive expected target count")
    required_types = frozenset(_required_strings(document, "required_target_types"))
    return assess_completeness(
        coverage_approved=_has_reference(document, "coverage_approval_reference"),
        required_types_loaded=required_types.issubset(actual_types),
        pagination_complete=document.get("pagination_complete") is True,
        transport_or_schema_errors=False,
        totals_match=expected == snapshot_rows,
        provider_versions=text(document, "provider_versions"),
        version_limitation_recorded=_has_reference(
            document, "version_limitation_reference"
        ),
    )


def _has_reference(document: Mapping[str, object], key: str) -> bool:
    value = document.get(key)
    if value is None:
        return False
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid IUPHAR approval reference: {key}")
    return True


def load_snapshot_manifest(path: Path, expected_sha256: str) -> LoadedIupharSnapshot:
    """Validate bytes, scope and projections before indexing the pinned release."""
    path = path.resolve()
    document = checked_document(path, expected_sha256)
    header(document, "bioetl_iuphar_snapshot", versions=(1, 2))
    if document["schema_version"] == 2:
        return _load_current_snapshot(path, expected_sha256, document)
    if document.get("format") != "gtopdb_target_payload_v1":
        raise ValueError("unsupported frozen target payload format")
    targets_path, targets_hash = referenced_path(path.parent, document.get("targets"))
    catalog, annotations = parse_target_payloads(
        checked_bytes(targets_path, targets_hash)
    )
    species = frozenset(
        identifier(item) for item in _required_strings(document, "species_taxon_ids")
    )
    if any(row.species not in species for row in catalog):
        raise ValueError("provider target lies outside declared snapshot species")
    completeness = _completeness(
        document,
        len(catalog),
        frozenset(
            item.type_raw.strip().lower()
            for item in annotations.values()
            if item.type_raw
        ),
    )
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=text(document, "snapshot_id"),
        release=text(document, "provider_release"),
        complete=completeness.complete,
        catalog=catalog,
        annotations=annotations,
    )
    return LoadedIupharSnapshot(
        snapshot,
        completeness,
        require_sha256(expected_sha256),
        path.as_uri(),
        text(document, "retrieved_at"),
        species,
        MappingProxyType(document),
    )


def attach_official_hgnc(
    catalog: tuple[CatalogTarget, ...], source: bytes, release: str
) -> tuple[CatalogTarget, ...]:
    """Bind HGNC IDs and full names from the same verified provider rows."""
    groups = _groups(_read_export(source, release))
    result = []
    for target in catalog:
        row = groups[target.target_id][0][1]
        abbreviations = {
            (row.get("Target abbreviated name") or "").casefold(),
            (target.gene_symbol or "").casefold(),
        }
        full_names = tuple(
            name
            for key in ("Target name", "Target systematic name")
            if (name := row.get(key)) and name.casefold() not in abbreviations
        )
        result.append(
            replace(
                target,
                full_names=full_names,
                hgnc_ids=normalize_hgnc_ids(row.get("HGNC id"))
                if target.species == "9606"
                else target.hgnc_ids,
            )
        )
    return tuple(result)


def _load_current_snapshot(
    path: Path, expected_sha256: str, document: Mapping[str, object]
) -> LoadedIupharSnapshot:
    if document.get("format") != SNAPSHOT_FORMAT:
        raise ValueError("unsupported source-verified snapshot format")
    targets_path, targets_hash = referenced_path(path.parent, document.get("targets"))
    raw = checked_bytes(targets_path, targets_hash)
    evidence, projection, reviewed_inputs = verify_snapshot_sources(
        document, path.parent, raw
    )
    audit_path, audit_hash = referenced_path(
        path.parent, document.get("projection_audit")
    )
    if checked_bytes(audit_path, audit_hash) != projection.audit:
        raise ValueError("snapshot projection audit differs from source accounting")
    catalog, annotations = parse_target_species_payloads(raw)
    projected_official_species = frozenset(taxon for _, taxon in annotations)
    catalog = attach_official_hgnc(
        catalog, evidence.raw_artifacts["targets_csv"], evidence.provider_release
    )
    reviewed = parse_reviewed_inputs(reviewed_inputs) if reviewed_inputs else None
    anchors = {}
    if reviewed is not None:
        merged = merge_reviewed_catalog(
            catalog, annotations, reviewed.catalog, reviewed.annotations
        )
        catalog, annotations, anchors = (
            merged.catalog,
            merged.annotations,
            merged.anchor_refs,
        )
    completeness = Completeness(
        True,
        True,
        False,
        projection.allows_not_found,
        "verified reviewed family-only scope; global absence "
        + ("covered" if projection.allows_not_found else "not established"),
    )
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=text(document, "snapshot_id"),
        release=evidence.provider_release,
        complete=completeness.allows_not_found,
        admission_complete=completeness.complete,
        catalog=catalog,
        annotations={},
        species_annotations=annotations,
        reviewed_classes=reviewed.local_classes if reviewed is not None else None,
    )
    official_species = frozenset(
        identifier(value)
        for value in _required_strings(evidence.scope, "species_taxon_ids")
    )
    if anchors:
        snapshot = replace(
            snapshot,
            reviewed_anchors=anchors,
            official_species=projected_official_species,
        )
    return LoadedIupharSnapshot(
        snapshot,
        completeness,
        require_sha256(expected_sha256),
        path.as_uri(),
        evidence.retrieved_at,
        official_species,
        MappingProxyType(dict(document)),
    )


__all__ = [
    "OUTPUT_NAMES",
    "REQUIRED_ACCEPTANCE_CHECKS",
    "LoadedIupharCandidate",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "load_extended_candidate",
    "load_snapshot_manifest",
    "parse_target_payloads",
]
