"""Working Other Protein Target groups from exact, independently reviewed proteins."""

from __future__ import annotations

from collections.abc import Mapping

from .other_protein_review import REVIEWED_PROTEINS
from .primary_component import primary_component_form

_RULE_VERSION = "other-protein-groups-1.0.0"


def reviewed_other_group(
    business: Mapping[str, object],
    evidence: Mapping[str, object],
    family: Mapping[str, object],
    effective_class: str | None,
) -> tuple[str | None, dict[str, object]] | None:
    """Bind a local assertion to the reviewed target, protein, taxon and form."""
    target = evidence.get("target_id")
    review = REVIEWED_PROTEINS.get(target) if isinstance(target, str) else None
    if review is None or family.get("status") == "official":
        return None
    scope = (
        evidence.get("taxon"),
        evidence.get("accession"),
        evidence.get("component_id"),
        evidence.get("entity"),
        primary_component_form(business),
        business.get("pref_name"),
    )
    if scope != (
        "9606",
        review.accession,
        review.component,
        "SINGLE PROTEIN",
        review.form,
        review.target_name,
    ):
        return None
    reason = review.hold
    if family.get("status") == "conflicting":
        reason = "conflicting_family_evidence"
    elif effective_class != "Other Protein Target":
        reason = reason or "parent_class_unconfirmed"
    facts = {
        "source": "BioETL reviewed protein group",
        "release": "ChEMBL_37 / Swiss-Prot entry " + str(review.entry_version),
        "rule_version": _RULE_VERSION,
        "reason": reason or "independent_exact_protein_review",
        "family_status": family.get("status"),
        "family_reason": family.get("reason"),
        "form": review.form,
        "sequence_sha256": review.sequence_sha256,
        "uniprot_record_sha256": review.uniprot_sha256,
        "chembl_component_sha256": review.chembl_sha256,
        "uniprot_record": "https://www.ebi.ac.uk/proteins/api/proteins/"
        + review.accession,
        "chembl_component": "https://www.ebi.ac.uk/chembl/api/data/target_component/"
        + review.component
        + ".json",
        "reviewed_group": review.group,
        "admission": "No-Go" if reason else "candidate",
    }
    return (None if reason else review.group), facts
