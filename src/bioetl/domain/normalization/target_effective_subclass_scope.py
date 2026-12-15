"""Read component identity and transporter subgroup from subclass inputs."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization._reference_id_support import _parse_json_array
from bioetl.domain.normalization.target_subclass_reviews import (
    TRANSPORTER_REVIEWS,
    SubclassReview,
    valid_reviewed_working_subclass,
)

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
    if review is None or evidence.get("entity") != "SINGLE PROTEIN":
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
