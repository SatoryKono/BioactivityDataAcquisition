"""Validate reviewed inputs for extended snapshot candidates."""

from __future__ import annotations

from collections.abc import Mapping

from ._manifest import object_document
from ._snapshot_extended_review import ReviewedReferenceCatalog
from .admission_policy import validate_admission_policy
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
)

SUPPLEMENTAL_SOURCE_NAMES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})
ACQUISITION_TARGETS_SOURCE = "acquisition:targets_csv"


def candidate_review_sources(
    reviewed_inputs: bytes,
    supplemental_sources: Mapping[str, bytes],
    raw_artifacts: Mapping[str, bytes],
) -> dict[str, bytes]:
    """Resolve only explicitly pinned review sources from the verified acquisition."""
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
        if document.get("schema_version") != 3:
            raise ValueError("acquisition review source requires reviewed schema 3")
        raw = raw_artifacts.get("targets_csv")
        if not isinstance(raw, bytes):
            raise ValueError("reviewed acquisition source is missing")
        sources[ACQUISITION_TARGETS_SOURCE] = raw
    return sources


def validate_candidate_review(
    reviewed_inputs: bytes, admission_policy: bytes, sources: dict[str, bytes]
) -> None:
    """Ensure the reviewed catalog complies with its admission policy."""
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
