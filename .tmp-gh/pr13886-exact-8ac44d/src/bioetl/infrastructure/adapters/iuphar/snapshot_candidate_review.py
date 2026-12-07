"""Validate reviewed inputs for extended snapshot candidates."""

from __future__ import annotations

from ._manifest import object_document
from ._snapshot_extended_review import ReviewedReferenceCatalog
from .admission_policy import validate_admission_policy
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
)


def validate_candidate_review(
    reviewed_inputs: bytes, admission_policy: bytes, sources: dict[str, bytes]
) -> None:
    """Ensure the reviewed catalog complies with its admission policy."""
    policy = validate_admission_policy(object_document(admission_policy))
    if (
        object_document(reviewed_inputs).get("artifact")
        == "bioetl_iuphar_draft_observations"
    ):
        if policy.status not in {"DRAFT", "APPROVED"}:
            raise ValueError("draft observations require a draft or approved policy")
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
