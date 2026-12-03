"""Validate reviewed inputs for extended snapshot candidates."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ._manifest import object_document
from ._official_targets_csv import (
    ACQUISITION_TARGETS_SOURCE as ACQUISITION_TARGETS_SOURCE,
)
from ._official_targets_csv import _official_record
from ._snapshot_extended_review import (
    ReviewedReferenceCatalog,
    _validate_review_input_size,
)
from .admission_policy import validate_admission_policy
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
)

if TYPE_CHECKING:
    from iuphar_target_class.reference_catalog import ReferenceCatalog

    from .snapshot_evidence import SourceEvidence

SUPPLEMENTAL_SOURCE_NAMES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})


def candidate_review_sources(
    reviewed_inputs: bytes,
    supplemental_sources: Mapping[str, bytes],
    raw_artifacts: Mapping[str, bytes],
) -> dict[str, bytes]:
    """Resolve only explicitly pinned review sources from the verified acquisition."""
    _validate_review_input_size(reviewed_inputs)
    document = object_document(reviewed_inputs)
    pins = document.get("source_sha256")
    if (
        not isinstance(pins, dict)
        or set(supplemental_sources) != SUPPLEMENTAL_SOURCE_NAMES
    ):
        raise ValueError("extended candidate requires the two supplemental sources")
    names = set(pins)
    if names not in (
        SUPPLEMENTAL_SOURCE_NAMES,
        SUPPLEMENTAL_SOURCE_NAMES | {ACQUISITION_TARGETS_SOURCE},
    ):
        raise ValueError("unsupported extended reviewed source names")
    sources = dict(supplemental_sources)
    if ACQUISITION_TARGETS_SOURCE in names:
        if document.get("schema_version") not in (3, 4):
            raise ValueError(
                "acquisition review source requires reviewed schema 3 or 4"
            )
        raw = raw_artifacts.get("targets_csv")
        if not isinstance(raw, bytes):
            raise ValueError("reviewed acquisition source is missing")
        sources[ACQUISITION_TARGETS_SOURCE] = raw
    return sources


def _validate_draft_catalog(catalog: ReferenceCatalog) -> None:
    """Keep draft catalogs free of accepted facts or completeness claims."""
    if (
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


def validate_candidate_review(
    reviewed_inputs: bytes,
    admission_policy: bytes,
    sources: dict[str, bytes],
    *,
    source_evidence: SourceEvidence | None = None,
) -> None:
    """Ensure the reviewed catalog complies with its admission policy."""
    _validate_review_input_size(reviewed_inputs)
    policy = validate_admission_policy(object_document(admission_policy))
    document = object_document(reviewed_inputs)
    if document.get("artifact") == "bioetl_iuphar_draft_observations":
        if policy.status != "DRAFT":
            raise ValueError("draft observations require a draft policy")
        catalog = parse_draft_observations(
            reviewed_inputs, sources=sources, limits=policy.limits
        )
    else:
        if document.get("schema_version") == 4 and policy.status != "APPROVED":
            raise ValueError("schema 4 value claims require an approved review policy")
        catalog = parse_extended_reviewed_inputs(
            reviewed_inputs, sources=sources, source_evidence=source_evidence
        )
    if catalog.limits != policy.limits:
        raise ValueError("reviewed catalog and admission policy limits differ")
    if policy.status == "DRAFT":
        _validate_draft_catalog(catalog)


def _from_official_source(item: dict[str, object]) -> bool:
    provenance = item.get("provenance")
    return isinstance(provenance, dict) and (
        provenance.get("source") == ACQUISITION_TARGETS_SOURCE
    )


def _has_no_subunits(row: dict[str, str]) -> bool:
    return not row.get("Subunit id") and not row.get("Subunit name")


def _official_identity_row_matches(
    assertion: dict[str, object], row: dict[str, str], value: str
) -> bool:
    return bool(
        assertion.get("scope")
        == {
            "namespace": "ensembl",
            "field": "gene_id",
            "taxon": "9606",
            "entity": "target",
            "component": None,
        }
        and row.get("Target id") == assertion.get("target_id")
        and not row.get("Subunit id")
        and not row.get("Subunit name")
        and value in row.get("Human Ensembl Gene", "").split("|")
    )


def _official_identity_valid(
    assertion: dict[str, object],
    rows: list[dict[str, str]],
    assertions: list[dict[str, object]],
) -> bool:
    """Support only a human target-level Ensembl edge from the official export."""
    row = _official_record(assertion, rows)
    if row is None:
        return False
    value = assertion.get("value")
    if not isinstance(value, str) or not value:
        return False
    occurrences = [
        item for item in rows if value in item.get("Human Ensembl Gene", "").split("|")
    ]
    declared = {
        item.get("target_id")
        for item in assertions
        if isinstance(item, dict)
        and item.get("scope") == assertion.get("scope")
        and item.get("value") == value
        and _from_official_source(item)
    }
    return bool(
        _official_identity_row_matches(assertion, row, value)
        and all(
            item.get("Target id") in declared and _has_no_subunits(item)
            for item in occurrences
        )
    )


def _official_membership_row_mismatches(
    assertion: dict[str, object], row: dict[str, str], target: object
) -> bool:
    return bool(
        (assertion.get("taxon"), assertion.get("entity"), assertion.get("component"))
        != ("9606", "protein", None)
        or row.get("Target id") != target
        or row.get("Family id") != assertion.get("family_id")
        or not row.get("Family id")
        or not row.get("Human protein RefSeq")
        or row.get("Subunit id")
        or row.get("Subunit name")
    )


def _has_official_target_identity(
    identities: list[object], target: object, genes: list[str]
) -> bool:
    return any(
        isinstance(identity, dict)
        and identity.get("target_id") == target
        and identity.get("value") in genes
        and isinstance(identity.get("provenance"), dict)
        and identity["provenance"].get("source") == ACQUISITION_TARGETS_SOURCE
        for identity in identities
    )


def _official_membership_valid(
    assertion: dict[str, object],
    rows: list[dict[str, str]],
    memberships: list[dict[str, object]],
    identities: object,
) -> bool:
    """Require a human protein identity and every source family for the target."""
    row = _official_record(assertion, rows)
    if row is None or not isinstance(identities, list):
        return False
    target = assertion.get("target_id")
    if _official_membership_row_mismatches(assertion, row, target):
        return False
    genes = row.get("Human Ensembl Gene", "").split("|")
    if not _has_official_target_identity(identities, target, genes):
        return False
    relevant = [item for item in rows if item.get("Target id") == target]
    declared = {
        item.get("family_id")
        for item in memberships
        if item.get("target_id") == target
        and (item.get("taxon"), item.get("entity"), item.get("component"))
        == ("9606", "protein", None)
        and _from_official_source(item)
    }
    return bool(relevant) and all(
        _has_no_subunits(item)
        and item.get("Family id")
        and item.get("Family id") in declared
        for item in relevant
    )
