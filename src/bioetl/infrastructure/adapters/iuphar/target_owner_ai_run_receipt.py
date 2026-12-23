"""Validation of frozen AI run and coordinator attestation evidence."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    _utc,
    _value,
    strict_json,
)


def _object(raw: bytes, kind: str) -> dict[str, object]:
    result = strict_json(raw)
    if not isinstance(result, dict):
        raise ValueError(f"AI {kind} must be an object")
    return result


def _review_actor(record: Mapping[str, object], name: str) -> str:
    actor = _value(record, name)
    if actor != actor.strip():
        raise ValueError("AI authority actor must have an exact normalized identity")
    return actor


def _run_instant(value: str) -> datetime:
    """Compare recorded runtime offsets as instants, retaining exact receipt bytes."""
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.utcoffset() is None:
        raise ValueError("AI run chronology must use timezone-aware timestamps")
    return instant.astimezone(UTC)


def _verify_runtime_information(run: Mapping[str, object]) -> None:
    """Check observed model identity and actual source retrieval provenance."""
    for key in (
        "model_name",
        "primary_csv_reviewer",
        "methodology",
        "conflict_disclosure",
    ):
        _value(run, key)
    if (
        not isinstance(run.get("runtime_environment"), dict)
        or not run["runtime_environment"]
    ):
        raise ValueError("AI run receipt lacks the observed runtime environment")
    model_status = run.get("runtime_model_id_status")
    if model_status == "VERIFIED":
        _value(run, "runtime_model_id")
    elif (
        model_status != "UNAVAILABLE"
        or "runtime_model_id" not in run
        or run["runtime_model_id"] is not None
    ):
        raise ValueError("AI model identity must be verified or explicitly unavailable")
    tools = run.get("source_tools")
    requests = run.get("actual_source_requests")
    if (
        not isinstance(tools, list)
        or not tools
        or not all(isinstance(tool, str) and tool.strip() for tool in tools)
        or type(requests) is not int
        or requests <= 0
    ):
        raise ValueError("AI run receipt lacks actual source retrieval provenance")


def verify_run(
    raw: bytes, reviewer: str, pins: Mapping[str, str], *, reviewer_kind: str
) -> dict[str, object]:
    run = _object(raw, "run receipt")
    expected = {
        "schema": "bioetl_owner_ai_review_run_v1",
        "status": "FROZEN",
        "reviewer_kind": reviewer_kind,
        "reviewer_actor": reviewer,
        "prior_exposure": "NO_OWNER_DECISIONS_OR_PRIVATE_MAP",
        "input_cards_count": 982,
        "human_review_signature": False,
        **{
            key: value
            for key, value in pins.items()
            if key
            not in {
                "case_map_sha256",
                "policy_approval_sha256",
                "coordinator_attestation_sha256",
                "ai_run_receipt_sha256",
            }
        },
    }
    if (
        not expected.items() <= run.items()
        or run.get("human_review_signature") is not False
    ):
        raise ValueError("AI run receipt does not bind the independent frozen evidence")
    _verify_runtime_information(run)
    started, completed, frozen = (
        _run_instant(_value(run, key))
        for key in ("started_at_utc", "completed_at_utc", "frozen_at_utc")
    )
    if not started <= completed <= frozen:
        raise ValueError(
            "AI run chronology does not establish freeze before reconciliation"
        )
    return run


def verify_coordinator_attestation(
    review: Mapping[str, object],
    attestation: bytes,
    source_manifest: bytes,
    pins: Mapping[str, str],
    run: Mapping[str, object],
    owner: str,
    coordinator: str,
    *,
    owner_github_id: int,
) -> dict[str, object]:
    """Bind the concrete freeze decision, separately from policy and write approval."""
    record = _object(attestation, "owner/coordinator attestation")
    manifest = _object(source_manifest, "source manifest")
    rows = review.get("decisions")
    members = manifest.get("files")
    if (
        not isinstance(rows, list)
        or not all(isinstance(row, dict) for row in rows)
        or not isinstance(members, dict)
    ):
        raise ValueError(
            "AI attestation cannot establish the actual decision and source counts"
        )
    expected = {
        "schema": "bioetl_owner_ai_release_coordinator_attestation_v1",
        "decision": "ATTEST_RUN_AND_ACCEPT_CONCRETE_RELEASE_AFTER_IMPLEMENTATION_VERIFICATION",
        "owner_actor": owner,
        "coordinator_actor": coordinator,
        "owner_github_id": owner_github_id,
        "policy_approval_sha256": pins["policy_approval_sha256"],
        "normalized_decisions_sha256": _value(review, "normalized_decisions_sha256"),
        "run_receipt_sha256": pins["ai_run_receipt_sha256"],
        "cards": 982,
        "source_members": len(members),
        "owner_rows": 979,
        "scientific_approved": sum(row.get("verdict") == "APPROVED" for row in rows),
        "scientific_hold": sum(row.get("verdict") == "HOLD" for row in rows),
        "human_review_signature": False,
        "qualification_write_approved": False,
        "production_cutover_approved": False,
    }
    if not expected.items() <= record.items() or any(
        record.get(key) is not False
        for key in (
            "human_review_signature",
            "qualification_write_approved",
            "production_cutover_approved",
        )
    ):
        raise ValueError(
            "AI concrete release attestation differs from frozen policy, roster or run"
        )
    for field in ("approval_text", "question_call_id", "prepared_release_draft_sha256"):
        _value(record, field)
    if _utc(_value(record, "decided_at_utc")) < _run_instant(
        _value(run, "frozen_at_utc")
    ):
        raise ValueError("AI concrete release attestation precedes the frozen run")
    return record
