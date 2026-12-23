"""Exact RF-117 source admission for the isolated Composite 2.0 contract."""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType

from bioetl.domain.normalization.json import serialize_json_canonical, stable_json_hash
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import row_component_id

CHANNEL_PRIORITY_SOURCE = "channel_priority"
V200_EFFECTIVE_SOURCES = (
    "iuphar_normalized",
    "local_rule",
    "ec_rule",
    "keyword_rule",
    "none",
    CHANNEL_PRIORITY_SOURCE,
)

# Exact canonical underlying provider evidence on both pinned V37 joined Silver
# and the observed V40 Target Gold records. Only the deterministic candidate
# terminal audit is new in V40; its semantics must also match exactly.
CHANNEL_PRIORITY_BASE_EVIDENCE_SHA256 = MappingProxyType(
    {
        "CHEMBL1250412": "771ddcb3923b95382eeba3a6bf5ab4f1ef8396878289d7f50357acf134884797",  # pragma: allowlist secret
        "CHEMBL1628470": "828acbe51c135065bb551495770a8f6cf4d6f1a4c4fef561f7212490dddeb840",  # pragma: allowlist secret
        "CHEMBL3714706": "130ecceb66841bd1ab1addaa6cbeaae564b923b1c15e53466cd929d138ad596e",  # pragma: allowlist secret
        "CHEMBL3721309": "a47a146da45859027a2fd592b378baf6a9d5d239e328f3e7ad24a097c839dc9d",  # pragma: allowlist secret
    }
)
CHANNEL_PRIORITY_TERMINAL = MappingProxyType(
    {
        "decision": "preserve_nullable",
        "reason": "SUBCLASS_REVIEW_REQUIRED",
    }
)

CHANNEL_PRIORITY_STATE = MappingProxyType(
    {
        "effective_class": "Ion Channel",
        "decision_status": "requires_review",
        "local_class": "Enzyme",
        "iuphar_class": None,
        "iuphar_match_status": "matched",
        "iuphar_annotation_status": "conflicting",
        "target_subclass_status": "conflicting",
        "target_working_subclass": None,
        "target_subgroup": None,
        "effective_subclasses": "[]",
        "ec_assignment_status": "single_group",
        "effective_subclass_projection_version": "1.2.0",
    }
)

type Row = Mapping[str, object]


def _matches_base_priority(evidence: Row, target: str) -> bool:
    base = dict(evidence)
    terminal = base.pop("candidate_step8", None)
    return terminal == CHANNEL_PRIORITY_TERMINAL and stable_json_hash(
        base
    ) == CHANNEL_PRIORITY_BASE_EVIDENCE_SHA256.get(target)


def _pinned_subclass_evidence(row: Row, target: str) -> Row | None:
    raw = row.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return None
    evidence = json.loads(raw)
    if not isinstance(evidence, dict) or raw != serialize_json_canonical(evidence):
        return None
    return evidence if _matches_base_priority(evidence, target) else None


def _optional_component_matches(row: Row, evidence: Row) -> bool:
    return all(
        (
            row.get("taxonomy_id") is None
            or normalize_target_taxon_id(row.get("taxonomy_id")) == evidence["taxon"],
            row.get("primary_component_id") is None
            or row_component_id(row) == evidence["component_id"],
            row.get("uniprot_accession") in (None, evidence["accession"]),
        )
    )


def _matches_priority_identity(row: Row, evidence: Row, ec: Row, target: str) -> bool:
    return all(
        (
            evidence["target_id"] == ec["target_id"] == target,
            row.get("entity_id") == f"chembl:{target}",
            evidence["profile_sha256"] == row.get("target_class_profile_sha256"),
            evidence["provider_target_id"] == row.get("iuphar_target_id"),
            all(
                evidence[key] == ec[key]
                for key in ("component_id", "accession", "taxon")
            ),
            _optional_component_matches(row, evidence),
        )
    )


def _matches_priority_evidence(row: Row, target: str) -> bool:
    evidence = _pinned_subclass_evidence(row, target)
    if evidence is None or not valid_ec_decision(row):
        return False
    ec = json.loads(str(row["ec_evidence"]))
    return isinstance(ec, dict) and _matches_priority_identity(
        row, evidence, ec, target
    )


def valid_channel_priority(row: Row) -> bool:
    """Admit only the four exact source-bound RF-117 conflicts on Composite V200."""
    if row.get("effective_source") != CHANNEL_PRIORITY_SOURCE:
        return True
    if not CHANNEL_PRIORITY_STATE.items() <= row.items():
        return False
    try:
        return _matches_priority_evidence(row, str(row["target_id"]))
    except (KeyError, TypeError, ValueError):
        return False
