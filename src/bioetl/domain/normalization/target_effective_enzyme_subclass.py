"""Validate the EC-derived effective Enzyme subclass at the candidate boundary."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from bioetl.domain.config.target_classification import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_subclass_decision import valid_subclass_decision

EC_ENZYME_SUBCLASS_LABELS = (
    "Oxidoreductase",
    "Transferase",
    "Hydrolase",
    "Lyase",
    "Isomerase",
    "Ligase",
    "Translocase",
)
MULTIFUNCTIONAL_ENZYME_SUBCLASS = "Multifunctional"

_ABSTENTIONS = {
    "multiple_groups": ("unassigned", "unverified_multifunctional_form"),
    "conflicting_sources": ("conflicting", "ec_source_conflict"),
    "conflicting_activity_name": ("conflicting", "ec_activity_conflict"),
    "insufficient_evidence": ("unassigned", "no_bound_ec"),
    "unassigned": ("unassigned", "no_bound_ec"),
    "out_of_scope": ("out_of_scope", "unsupported_entity"),
}
_FORM_SOURCE_PINS = {
    "chembl-release.json",
    "chembl-target-5216.json",
    "chembl-component-3516.json",
    "P11172.ebi.json",
    "pmid-8631878.xml",
}
_UMPS_REACTION_LEVELS = ((2, 4, 2, 10), (4, 1, 1, 23))
_UMPS_SCOPE = {
    "target_id": "CHEMBL5216",
    "taxon": "9606",
    "accession": "P11172",
    "component_id": "3516",
    "entity": "SINGLE PROTEIN",
    "component_form": "Uridine 5'-monophosphate synthase",
    "component_codes": [".".join(map(str, levels)) for levels in _UMPS_REACTION_LEVELS],
}
_UMPS_REVIEW = {
    "chembl_target": "CHEMBL5216",
    "chembl_release": "ChEMBL_37",
    "taxon": "9606",
    "accession": "P11172",
    "component_id": "3516",
    "length": 480,
    "uniprot_entry_version": 249,
    "form_publication": "PMID:8631878",
}
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _matches_reviewed_form(
    enzyme_evidence: Mapping[str, object], ec_evidence: Mapping[str, object]
) -> bool:
    review = enzyme_evidence.get("form_review")
    if not isinstance(review, dict):
        return False
    if any(review.get(key) != value for key, value in _UMPS_REVIEW.items()):
        return False
    if any(ec_evidence.get(key) != value for key, value in _UMPS_SCOPE.items()):
        return False
    source_pins = review.get("source_hashes")
    return (
        isinstance(source_pins, dict)
        and source_pins.keys() >= _FORM_SOURCE_PINS
        and all(
            isinstance(digest, str) and _SHA256.fullmatch(digest) is not None
            for digest in source_pins.values()
        )
    )


def _valid_subclass_output(
    row: Mapping[str, object],
    groups: list[int],
    evidence: Mapping[str, object],
    ec_evidence: Mapping[str, object],
) -> bool:
    status = row.get("ec_assignment_status")
    reason = evidence.get("reason")
    working = row.get("target_working_subclass")
    subclasses = row.get("effective_subclasses")
    if subclasses == "[]":
        return working is None and (
            row.get("target_subclass_status"),
            reason,
        ) == _ABSTENTIONS.get(str(status))
    if row.get("target_subclass_status") != "local" or any(
        evidence[key] != ec_evidence[key] for key in ("component_id", "accession")
    ):
        return False
    if not isinstance(working, str) or subclasses != serialize_json_canonical(
        [working]
    ):
        return False
    if status == "single_group":
        return (
            reason == "confirmed_ec_group"
            and working == EC_ENZYME_SUBCLASS_LABELS[groups[0] - 1]
        )
    return (
        status == "multiple_groups"
        and groups == [2, 4]
        and working == MULTIFUNCTIONAL_ENZYME_SUBCLASS
        and reason == "same_protein_reviewed_form"
        and _matches_reviewed_form(evidence, ec_evidence)
    )


def valid_effective_enzyme_subclasses(row: Mapping[str, object]) -> bool:
    """Require a finished, versioned EC decision for every exact Enzyme row."""
    if (
        row.get("enzyme_subclass_projection_version")
        != ENZYME_SUBCLASS_PROJECTION_VERSION
    ):
        return False
    if row.get("effective_class") != "Enzyme":
        return True
    required = (
        "ec_top_level_categories",
        "ec_assignment_status",
        "ec_evidence",
        "target_subclass_status",
        "target_subclass_evidence",
    )
    if not all(isinstance(row.get(key), str) for key in required):
        return False
    if not valid_ec_decision(row) or not valid_subclass_decision(row):
        return False
    groups = json.loads(str(row["ec_top_level_categories"]))
    evidence = json.loads(str(row["target_subclass_evidence"]))
    ec_evidence = json.loads(str(row["ec_evidence"]))
    if (
        evidence.get("rule_version")
        != f"enzyme-ec-subclasses-{ENZYME_SUBCLASS_PROJECTION_VERSION}"
        or evidence.get("ec_assignment_status") != row.get("ec_assignment_status")
        or evidence.get("ec_sources") != ec_evidence["sources"]
    ):
        return False
    return _valid_subclass_output(row, groups, evidence, ec_evidence)
