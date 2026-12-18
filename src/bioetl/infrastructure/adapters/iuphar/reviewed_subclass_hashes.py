"""Deterministic hashes for the versioned subclass approval registry."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

from .reviewed_subclass_types import ReviewDecision


def raw_bytes_sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sorted_keys_sha256(ids: Sequence[str]) -> str:
    payload = "".join(f"{key}\n" for key in sorted(ids)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _decision_record(decision: ReviewDecision) -> dict[str, object]:
    return {
        "decision_id": decision.decision_id,
        "target_id": decision.target_id,
        "version": decision.version,
        "previous_class": decision.previous_class,
        "previous_subclasses": list(decision.previous_subclasses),
        "operation": decision.operation,
        "proposed_label": decision.proposed_label,
        "canonical_label": decision.canonical_label,
        "parent": decision.parent,
        "target_type": decision.target_type,
        "taxon": decision.taxon,
        "component_id": decision.component_id,
        "accession": decision.accession,
        "form": decision.form,
        "source_snapshot_id": decision.source_snapshot_id,
        "supersedes": decision.supersedes,
        "evidence_refs": list(decision.evidence_refs),
        "evidence_sha256": list(decision.evidence_sha256),
        "packet": decision.packet,
        "source_field": decision.source_field,
        "author": decision.author,
        "decided_at": decision.decided_at,
        "historical_label": decision.historical_label,
        "historical_review": decision.historical_review,
        "review_conflict": decision.review_conflict,
        "ec_candidate": decision.ec_candidate,
        "in_l2c": decision.in_l2c,
        "production_admitted": decision.production_admitted,
    }


def canonical_sha256(decisions: Sequence[ReviewDecision]) -> str:
    payload = json.dumps(
        [
            _decision_record(decision)
            for decision in sorted(decisions, key=lambda item: item.target_id)
        ],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
