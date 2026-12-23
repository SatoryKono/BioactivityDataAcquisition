"""Retain the independently replayable rule witness on Composite V200 only."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_channel_priority import (
    CHANNEL_PRIORITY_PROOF,
    CHANNEL_PRIORITY_SOURCE,
    valid_channel_priority,
)
from iuphar_target_class.effective_policy import CHANNEL_PRIORITY_RULE
from iuphar_target_class.evidence import require_class_chain
from iuphar_target_class.pipeline import RowResult


def channel_priority_evidence(
    business: Mapping[str, object],
    projection: Mapping[str, str | None],
    row: RowResult,
) -> str:
    """Bind actual policy witnesses and confirmed classes before the V4 seal."""
    result = row.result
    require_class_chain(result, annotation=row.annotation, table=row.evidence)
    if result.effective_source != CHANNEL_PRIORITY_SOURCE:
        raise ValueError("Missing canonical channel-priority decision")
    evidence = json.loads(str(projection["target_subclass_evidence"]))
    evidence[CHANNEL_PRIORITY_PROOF] = {
        "scope": {
            key: evidence[key]
            for key in (
                "target_id",
                "component_id",
                "accession",
                "taxon",
                "profile_sha256",
            )
        },
        "decision": {
            key: getattr(result, key)
            for key in (
                "iuphar_class",
                "local_class",
                "effective_class",
                "decision_status",
            )
        },
        "provider_target_id": result.matched_target_id,
        "class_candidates": sorted(set(result.iuphar_class_candidates)),
        "rule_id": CHANNEL_PRIORITY_RULE,
        "policy_evidence_ids": sorted(
            witness.evidence_id
            for witness in row.evidence.records
            if witness.source_id == CHANNEL_PRIORITY_RULE
            and witness.evidence_id in result.local_evidence_ids
        ),
    }
    payload = serialize_json_canonical(evidence)
    if not valid_channel_priority(
        {**business, **projection, "target_subclass_evidence": payload}
    ):
        raise ValueError("Channel-priority evidence does not match projected decision")
    return payload
