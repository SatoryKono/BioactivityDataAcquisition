"""Read component identity and transporter subgroup from subclass inputs."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization._reference_id_support import (
    _parse_json_array,
    _parse_json_object,
)
from bioetl.domain.normalization.reference_ids import target_scope_taxon_id
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_subclass_reviews import (
    OTHER_PROTEIN_REVIEWS,
    TRANSPORTER_REVIEWS,
    SubclassReview,
    valid_reviewed_working_subclass,
)

_SPPL2A = "CHEMBL4105913"
_SINGLE_PROTEIN = "SINGLE PROTEIN"
# Public SHA-256 of v37-offline-l2a/profile-offline.template.json.
L2A_PROFILE = "7a64a7b0b00fd4923d7d845603fc1c58a53cc34cfaf620b3b2b7c0fd6b486db4"  # pragma: allowlist secret
_LEDGER = "569c0da7f933c81c1823060cfd40ed4ac7a6ac4fb39c80d667d601655cdec6a8"  # pragma: allowlist secret
_ACTIVITY = {
    _SPPL2A: SubclassReview(
        "D3ZNG3",
        "17765",
        "10116",
        "Hydrolase",
        (
            "UniProt:D3ZNG3",
            "RefSeq:NP_001101240.1",
            "PMID:29359565",
            f"rf001a-review.csv@sha256:{_LEDGER}#CHEMBL4105913",
        ),
        form="Signal peptide peptidase-like 2A",
    ),
}
_PARENT = {
    "effective_class": "Enzyme",
    "effective_source": "local_rule",
    "local_class": "Enzyme",
    "decision_status": "resolved",
    "iuphar_match_status": "source_unavailable",
    "conflict_codes": '["source_unavailable"]',
    "target_subclass_status": "unassigned",
    "ec_assignment_status": "unassigned",
    "iuphar_class": None,
    "iuphar_target_id": None,
    "target_working_subclass": None,
    "iuphar_subclasses": "[]",
    "local_subclasses": "[]",
    "target_class_profile_sha256": L2A_PROFILE,
}
_ACTIVITY_EVIDENCE = {
    "profile_sha256": L2A_PROFILE,
    "reason": "source_unavailable",
    "provider_target_id": None,
}
type _Row = Mapping[str, object]


# Reviewed GtoPdb 2026.3.1 family IDs, including narrower subfamilies.
_TRANSPORTER_SUBGROUPS = {
    "ABC": {"152": "ABCB", "153": "ABCC"},
    "SLC": {
        "176": "SLC6",
        "177": "SLC6",
        "180": "SLC8",
        "181": "SLC9",
        "184": "SLC12",
        "187": "SLC15",
        "189": "SLC17",
        "193": "SLC18",
        "194": "SLC19",
        "204": "SLC25",
        "206": "SLC25",
        "216": "SLC29",
        "1017": "SLC65",
    },
    "P-type ATPases": {
        "158": "Na+/K+-ATPase family",
        "159": "Ca2+-ATPase family",
        "160": "H+/K+-ATPase family",
    },
}


def _decode_accessions(value: object) -> object:
    if isinstance(value, tuple):
        return list(value)
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value) if value.lstrip().startswith("[") else [value]
    except ValueError:
        return None


def row_accessions(row: Mapping[str, object]) -> object:
    for column in ("chembl.target.component_accessions", "component_accessions"):
        if column in row:
            return _decode_accessions(row[column])
    return [row.get("uniprot_accession")]


def row_component_id(row: Mapping[str, object]) -> str:
    value = row.get(
        "chembl.target.primary_component_id", row.get("primary_component_id")
    )
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def transporter_subgroup(value: object, group: str) -> str | None:
    paths = _parse_json_array(value) or ()
    families = _TRANSPORTER_SUBGROUPS.get(group, {})
    approved = {
        families.get(path.get("family_id", ""))
        for path in paths
        if isinstance(path, dict)
    } - {None}
    return next(iter(approved)) if len(approved) == 1 else None


def scoped_subclass_review(
    row: Mapping[str, object],
    evidence: Mapping[str, object],
    reviews: Mapping[str, SubclassReview],
) -> SubclassReview | None:
    review = reviews.get(str(evidence.get("target_id")))
    if review is None or evidence.get("entity") != _SINGLE_PROTEIN:
        return None
    scope = (
        evidence.get("accession"),
        evidence.get("component_id"),
        evidence.get("taxon"),
    )
    row_component = (row_accessions(row), row_component_id(row))
    if scope == review[:3] and row_component == (
        [review.accession],
        review.component_id,
    ):
        return review
    return None


def verified_transporter_review(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> SubclassReview | None:
    if evidence.get("reason") not in {
        "source_unavailable",
        "not_found",
    } and not valid_reviewed_working_subclass(row, evidence):
        return None
    return scoped_subclass_review(row, evidence, TRANSPORTER_REVIEWS)


def _unassigned(row: _Row, evidence: _Row) -> bool:
    return (
        all(row.get(k) == v for k, v in _PARENT.items())
        and all(evidence.get(k) == v for k, v in _ACTIVITY_EVIDENCE.items())
        and row.get("effective_subclasses")
        in (None, "[]", '["Unresolved enzyme subclass"]', '["Hydrolase"]')
    )


def reviewed_activity(row: _Row, evidence: _Row, ec: _Row) -> SubclassReview | None:
    """Only supplement an abstention within the pinned component and form."""
    review = scoped_subclass_review(row, evidence, _ACTIVITY)
    if review is None or not _unassigned(row, evidence):
        return None
    if not _matches_form(row, ec, review) or not _component_columns(row, review):
        return None
    return review


def _component_columns(row: _Row, review: SubclassReview) -> bool:
    component = _parse_json_object(row.get("target_components"))
    identity = {
        "accession": review.accession,
        "component_id": int(review.component_id),
        "component_description": review.form,
        "component_type": "PROTEIN",
        "relationship": _SINGLE_PROTEIN,
    }
    if not component or any(component.get(k) != v for k, v in identity.items()):
        return False
    expected = {
        "component_ids": [int(review.component_id)],
        "component_descriptions": [review.form],
        "component_types": ["PROTEIN"],
        "component_relationships": [_SINGLE_PROTEIN],
    }
    return all(
        _parse_json_array(row.get(key)) == values for key, values in expected.items()
    )


def _matches_form(row: _Row, ec: _Row, review: SubclassReview) -> bool:
    expected: dict[str, object] = {
        "target_id": _SPPL2A,
        "entity": _SINGLE_PROTEIN,
        "taxon": review.taxon,
        "accession": review.accession,
        "component_id": review.component_id,
        "component_form": review.form,
        "component_codes": [],
    }
    return (
        _target_matches(row, review)
        and all(ec.get(k) == v for k, v in expected.items())
        and valid_ec_decision(row)
    )


def _target_matches(row: _Row, review: SubclassReview) -> bool:
    return (
        row.get("target_id") == _SPPL2A
        and row.get("target_type") == _SINGLE_PROTEIN
        and row.get("species_group_flag") is False
        and target_scope_taxon_id(row) == review.taxon
    )


# RF-004b. The profile hash is the public V37 L2B template digest.
L2B_PROFILE = "e964bae9ccf4c782f94163031183b1195beba013194c13839ce86677a592fd44"  # pragma: allowlist secret
_OPT_SNAPSHOT = (
    "gtopdb:2026.3.1:ee3a416be9f9484a90db32576a9887b8e5cfb4794604abaddd3d383f72e0c926"
)
_OPT_SPECIES = {
    "9031": "Gallus gallus",
    "10090": "Mus musculus",
    "10116": "Rattus norvegicus",
}
_OPT_PARENT = {
    "effective_class": "Other Protein Target",
    "local_class": "Other Protein Target",
    "effective_source": "local_rule",
    "local_rule_ids": '["reviewed_target_effective_class"]',
    "local_status": "supported",
    "decision_status": "resolved",
    "iuphar_match_status": "source_unavailable",
    "conflict_codes": '["source_unavailable"]',
    "target_subclass_status": "unassigned",
    "ec_assignment_status": "unassigned",
    "target_type": "SINGLE PROTEIN",
    "target_ec_numbers": "unknown",
}
_OPT_EMPTY = (
    "iuphar_class",
    "iuphar_target_id",
    "iuphar_annotation_status",
    "target_working_subclass",
    "target_subgroup",
)
_OPT_ARRAYS = (
    "iuphar_subclasses",
    "iuphar_family_ids",
    "iuphar_family_paths",
    "local_subclasses",
)


def _eligible_other_parent(row: _Row) -> bool:
    return (
        row.get("species_group_flag") is False
        and all(row.get(key) == value for key, value in _OPT_PARENT.items())
        and all(row.get(key) is None for key in _OPT_EMPTY)
        and all(row.get(key) == "[]" for key in _OPT_ARRAYS)
        and valid_ec_decision(row)
    )


def _exact_other_form(row: _Row, review: SubclassReview) -> bool:
    # The ChEMBL component description for rat STAT1 lacks the terminal numeral.
    name = f"{review.form} 1" if review.accession == "Q6P6Q7" else review.form
    return (
        row.get("pref_name") == name
        and target_scope_taxon_id(row) == review.taxon
        and row.get("organism") == _OPT_SPECIES[review.taxon]
        and _parse_json_array(row.get("component_accessions")) == [review.accession]
        and _component_columns(row, review)
    )


def _matches_other_source(row: _Row, evidence: _Row, review: SubclassReview) -> bool:
    ec = _parse_json_object(row.get("ec_evidence"))
    target = row.get("target_id")
    expected = {
        "profile_sha256": L2B_PROFILE,
        "scope": "target",
        "target_id": target,
        "provider_target_id": None,
        "source": None,
        "reason": "source_unavailable",
        "release": "2026.3.1",
        "snapshot_id": _OPT_SNAPSHOT,
        "rule_version": "target-subclass-1.0.0",
        "taxon": review.taxon,
        "entity": "SINGLE PROTEIN",
        "component_id": review.component_id,
        "accession": review.accession,
    }
    original = {k: v for k, v in evidence.items() if k != "effective_subclass"}
    return (
        original == expected
        and ec is not None
        and ec.get("target_id") == target
        and ec.get("component_form") == review.form
        and ec.get("accession") == review.accession
        and ec.get("taxon") == review.taxon
        and ec.get("component_id") == review.component_id
    )


def reviewed_other_family(row: _Row, evidence: _Row) -> SubclassReview | None:
    """Require a verified parent, exact primary component and unassigned subclass."""
    review = scoped_subclass_review(row, evidence, OTHER_PROTEIN_REVIEWS)
    if not review or not _eligible_other_parent(row):
        return None
    if not _exact_other_form(row, review) or not _matches_other_source(
        row, evidence, review
    ):
        return None
    return review
