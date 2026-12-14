"""Validate the EC-derived effective Enzyme subclass at the candidate boundary."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import cast

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_subclass_decision import valid_subclass_decision

ENZYME_SUBCLASS_PROJECTION_VERSION = "2.2.0"
ENZYME_SUBCLASS_RULE_VERSION = "enzyme-ec-subclasses-1.2.0"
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
EC_MULTIFUNCTIONAL_REASON = "multiple_confirmed_ec_subclasses"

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
_UMPS_REACTION_CODES = tuple(
    ".".join(map(str, levels)) for levels in _UMPS_REACTION_LEVELS
)
_UMPS_SCOPE = {
    "target_id": "CHEMBL5216",
    "taxon": "9606",
    "accession": "P11172",
    "component_id": "3516",
    "entity": "SINGLE PROTEIN",
    "component_form": "Uridine 5'-monophosphate synthase",
    "component_codes": list(_UMPS_REACTION_CODES),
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


def select_effective_enzyme_subclass(
    status: str,
    groups: list[int],
    *,
    verified_multifunctional: bool,
    allow_ec_mixture: bool = False,
) -> tuple[str | None, str, str]:
    """Resolve a subclass within a previously confirmed Enzyme class."""
    if status == "single_group":
        return _single_group_label(groups), "local", "confirmed_ec_group"
    if status == "multiple_groups":
        return _select_ec_mixture(groups, verified_multifunctional, allow_ec_mixture)
    subclass_status, reason = _ABSTENTIONS[status]
    return None, subclass_status, reason


def _recognized_mixture(groups: list[int]) -> bool:
    return len(set(groups)) >= 2 and all(
        type(group) is int and 1 <= group <= 7 for group in groups
    )


def _select_ec_mixture(
    groups: list[int], verified_multifunctional: bool, allow_ec_mixture: bool
) -> tuple[str | None, str, str]:
    if groups == [2, 4] and verified_multifunctional:
        return MULTIFUNCTIONAL_ENZYME_SUBCLASS, "local", "same_protein_reviewed_form"
    if allow_ec_mixture and _recognized_mixture(groups):
        return MULTIFUNCTIONAL_ENZYME_SUBCLASS, "local", EC_MULTIFUNCTIONAL_REASON
    subclass_status, reason = _ABSTENTIONS["multiple_groups"]
    return None, subclass_status, reason


def allows_ec_mixture(evidence: Mapping[str, object]) -> bool:
    """Require clean EC evidence from one identified, non-UMPS protein."""
    return (
        _has_single_protein_scope(evidence)
        and not _requires_umps_form_review(evidence)
        and _has_only_valid_ec_observations(evidence)
    )


def _has_single_protein_scope(evidence: Mapping[str, object]) -> bool:
    return (
        evidence.get("entity") == "SINGLE PROTEIN"
        and isinstance(evidence.get("target_id"), str)
        and all(
            evidence.get(field)
            for field in ("target_id", "component_id", "accession", "taxon")
        )
    )


def _requires_umps_form_review(evidence: Mapping[str, object]) -> bool:
    return evidence.get("target_id") == _UMPS_SCOPE["target_id"] or _matches_evidence(
        evidence, {field: _UMPS_SCOPE[field] for field in ("component_id", "accession")}
    )


def _has_only_valid_ec_observations(evidence: Mapping[str, object]) -> bool:
    sources = evidence.get("sources")
    return isinstance(sources, list) and all(
        map(_source_has_only_valid_tokens, sources)
    )


def _source_has_only_valid_tokens(source: object) -> bool:
    if not isinstance(source, Mapping):
        return False
    parsed = source.get("parsed")
    if not isinstance(parsed, list):
        return False
    return all(
        isinstance(token, Mapping) and token.get("valid") is True for token in parsed
    )


def _single_group_label(groups: list[int]) -> str:
    if len(groups) != 1 or not 1 <= groups[0] <= len(EC_ENZYME_SUBCLASS_LABELS):
        raise ValueError("single_group EC requires one recognized category")
    return EC_ENZYME_SUBCLASS_LABELS[groups[0] - 1]


def _matches_evidence(
    observed: Mapping[str, object], expected: Mapping[str, object]
) -> bool:
    return all(observed.get(key) == value for key, value in expected.items())


def _valid_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _valid_form_source_pins(pins: object) -> bool:
    return (
        isinstance(pins, dict)
        and pins.keys() >= _FORM_SOURCE_PINS
        and all(map(_valid_digest, pins.values()))
    )


def _confirmed_source_reactions(source: Mapping[str, object]) -> set[str]:
    tokens = cast("list[Mapping[str, object]]", source["parsed"])
    return {
        cast("list[str]", token["confirmed_levels"])[-1]
        for token in tokens
        if token.get("valid") is True
    }


def _matches_reviewed_reactions(ec_evidence: Mapping[str, object]) -> bool:
    sources = ec_evidence.get("sources")
    if not isinstance(sources, list):
        return False
    expected = set(_UMPS_REACTION_CODES)
    return all(
        _confirmed_source_reactions(source) == expected
        for source in sources
        if source.get("groups")
    )


def _matches_reviewed_form(
    enzyme_evidence: Mapping[str, object], ec_evidence: Mapping[str, object]
) -> bool:
    review = enzyme_evidence.get("form_review")
    return (
        isinstance(review, dict)
        and _matches_evidence(review, _UMPS_REVIEW)
        and _matches_evidence(ec_evidence, _UMPS_SCOPE)
        and _valid_form_source_pins(review.get("source_hashes"))
        and _matches_reviewed_reactions(ec_evidence)
    )


def _expected_ec_label(
    status: object,
    groups: list[int],
    evidence: Mapping[str, object],
    ec_evidence: Mapping[str, object],
) -> str | None:
    if not isinstance(status, str):
        return None
    verified_form = _matches_reviewed_form(evidence, ec_evidence)
    label, _, reason = select_effective_enzyme_subclass(
        status,
        groups,
        verified_multifunctional=verified_form,
        allow_ec_mixture=allows_ec_mixture(ec_evidence),
    )
    if reason == EC_MULTIFUNCTIONAL_REASON and {
        "form_review",
        "form_review_reason",
    }.intersection(evidence):
        return None
    return label if evidence.get("reason") == reason else None


def _valid_assigned_output(
    row: Mapping[str, object],
    groups: list[int],
    evidence: Mapping[str, object],
    ec_evidence: Mapping[str, object],
) -> bool:
    working = row.get("target_working_subclass")
    if not isinstance(working, str):
        return False
    return (
        row.get("target_subclass_status") == "local"
        and (evidence["component_id"], evidence["accession"])
        == (ec_evidence["component_id"], ec_evidence["accession"])
        and row.get("effective_subclasses") == serialize_json_canonical([working])
        and working
        == _expected_ec_label(
            row.get("ec_assignment_status"), groups, evidence, ec_evidence
        )
    )


def _valid_subclass_output(
    row: Mapping[str, object],
    groups: list[int],
    evidence: Mapping[str, object],
    ec_evidence: Mapping[str, object],
) -> bool:
    if row.get("effective_subclasses") == "[]":
        status = str(row.get("ec_assignment_status"))
        abstention = (row.get("target_subclass_status"), evidence.get("reason"))
        return (
            row.get("target_working_subclass") is None
            and (status != "multiple_groups" or not allows_ec_mixture(ec_evidence))
            and abstention == _ABSTENTIONS.get(status)
        )
    return _valid_assigned_output(row, groups, evidence, ec_evidence)


def _has_valid_ec_and_subclass_evidence(row: Mapping[str, object]) -> bool:
    required = (
        "ec_top_level_categories",
        "ec_assignment_status",
        "ec_evidence",
        "target_subclass_status",
        "target_subclass_evidence",
    )
    return (
        all(isinstance(row.get(key), str) for key in required)
        and valid_ec_decision(row)
        and valid_subclass_decision(row)
    )


def _valid_sealed_decision(row: Mapping[str, object]) -> bool:
    groups = json.loads(str(row["ec_top_level_categories"]))
    evidence = json.loads(str(row["target_subclass_evidence"]))
    ec_evidence = json.loads(str(row["ec_evidence"]))
    expected = {
        "rule_version": ENZYME_SUBCLASS_RULE_VERSION,
        "ec_assignment_status": row["ec_assignment_status"],
        "ec_sources": ec_evidence["sources"],
    }
    return _matches_evidence(evidence, expected) and _valid_subclass_output(
        row, groups, evidence, ec_evidence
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
    return _has_valid_ec_and_subclass_evidence(row) and _valid_sealed_decision(row)
