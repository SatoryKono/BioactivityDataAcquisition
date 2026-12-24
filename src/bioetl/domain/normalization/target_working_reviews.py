"""Exact working-subclass reviews for the isolated Target candidate."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_tokens import SubclassReview

WORKING_REVIEW_SOURCE = "BioETL exact working subclass review"
WORKING_REVIEW_RULE = "reviewed-working-subclass-1.0.0"
WORKING_REVIEW_REASON = "independent_exact_protein_review"

# Remaining RF-004 SLC identities stay bound to the frozen RF-107 component form.
_RF004_SLC = ("CHEMBL2865", "CHEMBL3770")


def _reviews() -> dict[str, tuple[str, SubclassReview]]:
    from bioetl.domain.normalization.target_subclass_reviews import TRANSPORTER_REVIEWS

    reviews = {
        "CHEMBL3041": (
            "Receptor",
            SubclassReview(
                "P79350",
                "1368",
                "9913",
                "G protein-coupled receptors",
                ("UniProt:P79350", "PMID:10581406"),
                form="Mu-type opioid receptor",
            ),
        ),
        "CHEMBL4271": (
            "Transporter",
            TRANSPORTER_REVIEWS["CHEMBL4271"]._replace(
                form="Synaptic vesicular amine transporter"
            ),
        ),
    }
    for key in _RF004_SLC:
        reviews[key] = ("Transporter", TRANSPORTER_REVIEWS[key])
    return reviews


def reviewed_working_subclass(
    evidence: Mapping[str, object], parent: object
) -> SubclassReview | None:
    """Resolve a reviewed family using the parent and exact component identity."""
    target = evidence.get("target_id")
    if not isinstance(target, str):
        return None
    scoped = _reviews().get(target)
    if scoped is None:
        return None
    expected_parent, review = scoped
    actual = (
        parent,
        evidence.get("entity"),
        evidence.get("accession"),
        evidence.get("component_id"),
        evidence.get("taxon"),
    )
    expected = (
        expected_parent,
        "SINGLE PROTEIN",
        review.accession,
        review.component_id,
        review.taxon,
    )
    return review if actual == expected else None


def valid_reviewed_working_subclass(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    """Reject a local assignment whose exact review does not match the row."""
    review = reviewed_working_subclass(evidence, row.get("effective_class"))
    if review is None:
        return False
    actual = (
        row.get("target_subclass_status"),
        row.get("decision_status"),
        row.get("target_working_subclass"),
        row.get("target_subgroup"),
        evidence.get("source"),
        evidence.get("rule_version"),
        evidence.get("reason"),
        evidence.get("admission"),
        evidence.get("form"),
        evidence.get("references"),
    )
    expected = (
        "local",
        "resolved",
        review.label,
        review.subgroup,
        WORKING_REVIEW_SOURCE,
        WORKING_REVIEW_RULE,
        WORKING_REVIEW_REASON,
        "candidate",
        review.form,
        list(review.references),
    )
    return actual == expected


def _decoded_components(raw: object) -> object:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _single_component(raw: object) -> object:
    value = _decoded_components(raw)
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _component_form(business: Mapping[str, object]) -> str | None:
    raw = _single_component(business.get("target_components"))
    if not isinstance(raw, Mapping):
        return None
    form = raw.get("component_description")
    return form if isinstance(form, str) else None


def _parsed_evidence(projection: Mapping[str, object]) -> dict[str, object] | None:
    raw = projection.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return None
    evidence = json.loads(raw)
    return evidence if isinstance(evidence, dict) else None


def _canonical_review_ready(
    business: Mapping[str, object],
    projection: Mapping[str, object],
    evidence: Mapping[str, object],
    review: SubclassReview,
) -> bool:
    return all(
        (
            projection.get("decision_status") == "resolved",
            projection.get("target_subclass_status") == "unassigned",
            evidence.get("release") == "2026.3.1",
            evidence.get("reason") in {"source_unavailable", "not_found"},
            business.get("pref_name") == review.form,
            _component_form(business) == review.form,
        )
    )


def project_canonical_working_review(
    business: Mapping[str, object], projection: Mapping[str, object]
) -> dict[str, str | None]:
    """Fill a reviewed working subclass after the parent class is canonical."""
    if projection.get("target_working_subclass") is not None:
        return {}
    evidence = _parsed_evidence(projection)
    if evidence is None:
        return {}
    review = reviewed_working_subclass(evidence, projection.get("effective_class"))
    if review is None or not _canonical_review_ready(
        business, projection, evidence, review
    ):
        return {}
    evidence.update(
        source=WORKING_REVIEW_SOURCE,
        rule_version=WORKING_REVIEW_RULE,
        reason=WORKING_REVIEW_REASON,
        references=list(review.references),
        form=review.form,
        admission="candidate",
    )
    return {
        "target_working_subclass": review.label,
        "target_subclass_status": "local",
        "target_subgroup": review.subgroup,
        "effective_subclasses": serialize_json_canonical([review.label]),
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }
