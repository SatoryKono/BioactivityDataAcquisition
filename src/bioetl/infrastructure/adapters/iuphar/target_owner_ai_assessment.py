"""Verify provider identity and exact scientific support for an AI assessment."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    AIReviewSourceBundle,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_review import OwnerReview


def _provider_records(
    raw: Mapping[str, object], sources: AIReviewSourceBundle
) -> tuple[dict[str, object], dict[str, object]] | None:
    assessment = raw.get("identity_assessment")
    records = raw.get("source_records")
    if (
        not isinstance(assessment, dict)
        or assessment.get("provider_identity_match") is not True
        or not isinstance(records, dict)
    ):
        return None
    chembl_ref, uniprot_ref = records.get("chembl"), records.get("uniprot")
    if not isinstance(chembl_ref, dict) or not isinstance(uniprot_ref, dict):
        return None
    chembl = sources.reference(chembl_ref)
    uniprot = sources.reference(uniprot_ref)
    if not isinstance(chembl, dict) or not isinstance(uniprot, dict):
        return None
    return chembl, uniprot


def _chembl_identity_matches(
    card: Mapping[str, str], chembl: Mapping[str, object]
) -> bool:
    components = chembl.get("target_components")
    if (
        not isinstance(components, list)
        or len(components) != 1
        or not isinstance(components[0], dict)
    ):
        return False
    return (
        chembl.get("target_chembl_id") == card["target_id"]
        and str(chembl.get("tax_id")) == card["taxon"]
        and chembl.get("target_type") == card["type"] == "SINGLE PROTEIN"
        and str(components[0].get("component_id")) == card["component_id"]
        and components[0].get("accession") == card["accession"]
    )


def _uniprot_identity_matches(
    card: Mapping[str, str], uniprot: Mapping[str, object]
) -> bool:
    organism = uniprot.get("organism")
    return (
        isinstance(organism, dict)
        and uniprot.get("primaryAccession") == card["accession"]
        and str(organism.get("taxonId")) == card["taxon"]
    )


def _provider_identity_matches(
    card: Mapping[str, str], raw: Mapping[str, object], sources: AIReviewSourceBundle
) -> bool:
    records = _provider_records(raw, sources)
    if records is None:
        return False
    chembl, uniprot = records
    return _chembl_identity_matches(card, chembl) and _uniprot_identity_matches(
        card, uniprot
    )


def _exact_variant_evidence(
    assessment: Mapping[str, object],
    parent: str | None,
    label: str,
    bound_references: Callable[[object], int],
) -> bool:
    candidates = assessment.get("candidate_variants")
    if not isinstance(candidates, list):
        return False
    return any(
        isinstance(candidate, dict)
        and candidate.get("parent") == parent
        and candidate.get("subclass") == label
        and type(candidate.get("evidence_tier")) is int
        and candidate["evidence_tier"] >= 2
        and isinstance(candidate.get("evidence"), list)
        and bound_references(candidate["evidence"]) > 0
        for candidate in candidates
    )


def _supports_activity(
    assessment: Mapping[str, object],
    prior: OwnerReview,
    bound_references: Callable[[object], int],
) -> bool:
    # Activity-only support must retain the original multifunctional assignment.
    groups = assessment.get("ec_group_assessment")
    if (
        prior.activity is None
        or prior.request.previous_working_subclass != "Multifunctional"
        or not isinstance(groups, dict)
    ):
        return False
    matching = [
        group
        for group in groups.values()
        if isinstance(group, dict) and group.get("label") == prior.activity
    ]
    return (
        len(matching) == 1
        and isinstance(matching[0].get("explicit_ec"), list)
        and bool(matching[0]["explicit_ec"])
        and matching[0].get("explicit_reaction") is True
        and matching[0].get("direct_ec") is True
        and _exact_variant_evidence(
            assessment, "Enzyme", prior.activity, bound_references
        )
    )


def _supports_classification(
    assessment: Mapping[str, object],
    prior: OwnerReview,
    bound_references: Callable[[object], int],
) -> bool:
    supported = assessment.get("supported_exact_variants")
    if not isinstance(supported, list) or not all(
        isinstance(v, dict) for v in supported
    ):
        return False
    primary = [v for v in supported if v.get("superseded_by") == []]
    req = prior.request
    return (
        len(primary) == 1
        and primary[0].get("parent") == req.proposed_class
        and primary[0].get("subclass") == prior.approved_label
        and assessment.get("candidate_parent") == req.proposed_class
        and assessment.get("candidate_primary_subclass") == prior.approved_label
        and req.proposed_subclasses == frozenset({prior.approved_label})
        and _exact_variant_evidence(
            assessment, req.proposed_class, prior.approved_label, bound_references
        )
    )
