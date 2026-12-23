"""Compact Composite V200 provenance for the canonical channel-priority rule."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from bioetl.domain.config.composite_classification_features import (
    composite_classification_row_id,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.reference_ids import agreed_target_id

CHANNEL_PRIORITY_SOURCE = "channel_priority"
CHANNEL_PRIORITY_RULE = "ion_channel_over_enzyme"
CHANNEL_PRIORITY_PROOF = "channel_priority"
_ION_CHANNEL = "Ion Channel"
V200_EFFECTIVE_SOURCES = (
    "iuphar_normalized",
    "local_rule",
    "ec_rule",
    "keyword_rule",
    "none",
    CHANNEL_PRIORITY_SOURCE,
)
_SCOPE = ("target_id", "component_id", "accession", "taxon", "profile_sha256")
_DECISION = ("iuphar_class", "local_class", "effective_class", "decision_status")
_PROOF_KEYS = frozenset(
    {
        "scope",
        "decision",
        "provider_target_id",
        "class_candidates",
        "rule_id",
        "policy_evidence_ids",
    }
)
type Row = Mapping[str, object]


def _is_enzyme(label: object) -> bool:
    return isinstance(label, str) and (label == "Enzyme" or label.startswith("Enzyme."))


def _conflicting_classes(confirmed: set[object]) -> bool:
    enzyme_classes = {label for label in confirmed if _is_enzyme(label)}
    return (
        _ION_CHANNEL in confirmed
        and bool(enzyme_classes)
        and confirmed <= {_ION_CHANNEL, None, *enzyme_classes}
    )


def _class_conflict(proof: Row) -> bool:
    candidates = proof["class_candidates"]
    decision = proof["decision"]
    if not isinstance(candidates, list) or not isinstance(decision, dict):
        return False
    if candidates != sorted(set(candidates)):
        return False
    return _conflicting_classes(
        {decision["iuphar_class"], decision["local_class"], *candidates}
    )


def _matching_witness_id(value: object, prefix: str) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(prefix + r"[0-9]{4,}", value) is not None
    )


def _valid_witness_ids(proof: Row, target: str) -> bool:
    ids = proof["policy_evidence_ids"]
    prefix = re.escape(
        f"{composite_classification_row_id(target)}/local_rule/{CHANNEL_PRIORITY_RULE}/"
    )
    return (
        isinstance(ids, list)
        and bool(ids)
        and all(_matching_witness_id(value, prefix) for value in ids)
        and ids == sorted(set(ids))
    )


def _matches_proof(row: Row, evidence: Row, target: str) -> bool:
    proof = evidence.get(CHANNEL_PRIORITY_PROOF)
    if not isinstance(proof, dict) or proof.keys() != _PROOF_KEYS:
        return False
    return all(
        (
            proof["rule_id"] == CHANNEL_PRIORITY_RULE,
            proof["scope"] == {key: evidence[key] for key in _SCOPE},
            evidence["target_id"] == target,
            row.get("entity_id") in (None, f"chembl:{target}"),
            evidence["profile_sha256"] == row.get("target_class_profile_sha256"),
            proof["provider_target_id"] == row.get("iuphar_target_id"),
            proof["decision"] == {key: row.get(key) for key in _DECISION},
            row.get("effective_class") == _ION_CHANNEL,
            _class_conflict(proof),
            _valid_witness_ids(proof, target),
        )
    )


def _compact_priority_matches(row: Row, target: str, raw: str) -> bool:
    evidence = json.loads(raw)
    return (
        isinstance(evidence, dict)
        and raw == serialize_json_canonical(evidence)
        and _matches_proof(row, evidence, target)
    )


def valid_channel_priority(row: Row) -> bool:
    """Check compact proof ownership; the full candidate replay verifies its source."""
    if row.get("effective_source") != CHANNEL_PRIORITY_SOURCE:
        return True
    try:
        target = agreed_target_id(row)
        raw = row.get("target_subclass_evidence")
        return (
            target is not None
            and isinstance(raw, str)
            and _compact_priority_matches(row, target, raw)
        )
    except (KeyError, TypeError, ValueError):
        return False
