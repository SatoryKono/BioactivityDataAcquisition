"""P6.2.03 diagnostic scenarios. These counts confer no authority to write."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from bioetl.infrastructure.audit.gold_v13_audit import Row, _index, tier

SCHEMA = "pre-step8-v1"


def _reason(row: Row, disposition: str | None) -> str:
    evidence = json.loads(row.get("target_subclass_evidence") or "{}")
    terminal = (evidence.get("candidate_step8") or {}).get("reason")
    working = (row.get("target_working_subclass") or "").strip()
    held = "owner_review_hold" in evidence or terminal == "OWNER_REVIEW_HOLD"
    refused = (
        disposition not in {None, "APPLY"} or "owner_review_disposition" in evidence
    )
    if not working:
        if held:
            return "empty_hold"
        if terminal == "SUBCLASS_REVIEW_REQUIRED":
            return "review"
        return "terminal_null"
    if "candidate_step8" in evidence:
        return "step8"
    step = (evidence.get("candidate_cascade") or {}).get("step")
    if step == 7 or evidence.get("reason") == "candidate_step_7":
        return "step7"
    status = row.get("target_subclass_status")
    if status == "fallback":
        return "fallback"
    if (
        status not in {"official", "local", "owner_approved"}
        or working == "Uncharacterized proteins"
        or working.startswith("Unresolved ")
    ):
        return "unresolved"
    if held:
        return "filled_hold"
    if refused:
        return "disposition_only"
    if not row.get("effective_class") or not evidence.get("reason"):
        return "unverified"
    if status == "owner_approved":
        return (
            "clear"
            if disposition == "APPLY" and evidence.get("owner_admission")
            else "unverified"
        )
    return "clear" if evidence.get("source") else "unverified"


def compare_credit(
    rows: Iterable[Row], *, expected_ids: set[str], dispositions: Mapping[str, str]
) -> dict[str, dict[str, object]]:
    """Compare the historical, explicit-HOLD and conservative scenarios by ID.

    Rows must be the selected physical cohort. Supply the verified review log
    for this exact layer. An operation refusal leaves the old label untouched.
    """
    indexed = _index(rows)
    if not expected_ids or indexed.keys() != expected_ids:
        raise ValueError("pre-step8 cohort mismatch")
    result = {}
    for key, row in sorted(indexed.items()):
        disposition = dispositions.get(key)
        reason = _reason(row, disposition)
        result[key] = {
            "target_id": key,
            "reason": reason,
            "disposition": disposition,
            "working": row.get("target_working_subclass"),
            "status": row.get("target_subclass_status"),
            "array_tier": tier(row),
            "historical": reason in {"clear", "filled_hold", "disposition_only"},
            "without_explicit_hold": reason in {"clear", "disposition_only"},
            "conservative": reason == "clear",
        }
    return result
