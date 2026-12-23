"""The separately owner-accepted, source-bound AI scientific review protocol."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    _sha,
    _utc,
    _value,
    strict_json,
)

AI_REVIEW_SCHEMA = "bioetl_owner_independent_ai_review_v1"
AI_REVIEW_AUTHORITY = "owner-accepted-ai-source-bound-scientific-adjudication"
AI_REVIEWER_KIND = "ai-source-bound-independent"
AI_REVIEW_TYPE = "AI_EVIDENCE_ASSESSMENT"
# Exact owner adoption of the protocol, without release or write approval.
AI_POLICY_PIN = "269f84efc84e49ff41e19894c057dc80461ca5737fbca39e9c3c0776f214171b"  # pragma: allowlist secret
AI_BLINDED_ZIP_PIN = "9492275f9a49b91ebe65a99030fe5c6ba818268e6fda49b8ba4cc4589ef6dbe8"  # pragma: allowlist secret
AI_POLICY_OWNER_GITHUB_ID = 13055362
_ORIGINAL_DECISION_PIN = "c5eeb49ffa242eb8696e2fb040a9fad5ea5419240c51e30f85a11f5eaa83d8e6"  # pragma: allowlist secret
_POLICY_PROPOSAL_SHA256 = "fff19e529cd256ae1700c7e4ea218a377aefe8ddacde7ce171dba2907b053426"  # pragma: allowlist secret


@dataclass(frozen=True, slots=True)
class OwnerAIReviewArtifacts:
    """Exact AI review bytes, without a human-signed result or statement."""

    blinded_archive: bytes
    blinded_cards_csv: bytes
    case_map: bytes
    authority_evidence: bytes
    policy_approval: bytes
    coordinator_attestation: bytes
    ai_run_receipt: bytes
    ai_primary_output: bytes
    ai_card_evidence: bytes
    ai_mapped_output: bytes
    ai_mapped_evidence: bytes
    ai_source_manifest: bytes
    ai_source_bundle: bytes


AI_ARTIFACT_FILES = (
    "blinded-intake.zip",
    "private-case-map.json",
    "authority-evidence.json",
    "policy-approval.json",
    "coordinator-attestation.json",
    "ai-run-receipt.json",
    "ai-primary-output.csv",
    "ai-card-evidence.jsonl",
    "ai-mapped-output.csv",
    "ai-mapped-evidence.jsonl",
    "ai-source-manifest.json",
    "ai-source-bundle.zip",
)


def ai_blinded_cards(archive: bytes) -> bytes:
    """Extract the exact versioned original intake's blank CSV, in memory."""
    if _sha(archive) != AI_BLINDED_ZIP_PIN:
        raise ValueError("AI policy requires the exact frozen 982-card archive")
    try:
        with ZipFile(BytesIO(archive)) as zipped:
            if sorted(zipped.namelist()) != [
                "blind-review-v4.csv",
                "review-protocol-v4.md",
            ]:
                raise ValueError("Unexpected AI blinded reviewer ZIP members")
            return zipped.read("blind-review-v4.csv")
    except BadZipFile as exc:
        raise ValueError("Invalid AI blinded review archive") from exc


def read_ai_review_artifacts(read: Callable[[str], bytes]) -> OwnerAIReviewArtifacts:
    """Read the exact AI file set, deriving neutral CSV bytes from the archive."""
    raw = {name: read(name) for name in AI_ARTIFACT_FILES}
    archive = raw["blinded-intake.zip"]
    return OwnerAIReviewArtifacts(
        blinded_archive=archive,
        blinded_cards_csv=ai_blinded_cards(archive),
        case_map=raw["private-case-map.json"],
        authority_evidence=raw["authority-evidence.json"],
        policy_approval=raw["policy-approval.json"],
        coordinator_attestation=raw["coordinator-attestation.json"],
        ai_run_receipt=raw["ai-run-receipt.json"],
        ai_primary_output=raw["ai-primary-output.csv"],
        ai_card_evidence=raw["ai-card-evidence.jsonl"],
        ai_mapped_output=raw["ai-mapped-output.csv"],
        ai_mapped_evidence=raw["ai-mapped-evidence.jsonl"],
        ai_source_manifest=raw["ai-source-manifest.json"],
        ai_source_bundle=raw["ai-source-bundle.zip"],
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


def ai_input_pins(artifacts: OwnerAIReviewArtifacts) -> dict[str, str]:
    inputs = {
        "blinded_archive_sha256": artifacts.blinded_archive,
        "blinded_cards_sha256": artifacts.blinded_cards_csv,
        "case_map_sha256": artifacts.case_map,
        "policy_approval_sha256": artifacts.policy_approval,
        "coordinator_attestation_sha256": artifacts.coordinator_attestation,
        "ai_run_receipt_sha256": artifacts.ai_run_receipt,
        "ai_primary_output_sha256": artifacts.ai_primary_output,
        "ai_card_evidence_sha256": artifacts.ai_card_evidence,
        "ai_mapped_output_sha256": artifacts.ai_mapped_output,
        "ai_mapped_evidence_sha256": artifacts.ai_mapped_evidence,
        "ai_source_manifest_sha256": artifacts.ai_source_manifest,
        "ai_source_bundle_sha256": artifacts.ai_source_bundle,
    }
    if not all(inputs.values()):
        raise ValueError("Missing exact AI review input, evidence or output bytes")
    return {key: _sha(raw) for key, raw in inputs.items()}


def _verify_policy(raw: bytes, owner: str) -> None:
    if _sha(raw) != AI_POLICY_PIN:
        raise ValueError("AI review lacks this protocol's exact owner policy approval")
    policy = _object(raw, "policy approval")
    expected = {
        "schema": "bioetl_owner_ai_review_policy_approval_v1",
        "status": "APPROVED",
        "decision": "APPROVED_POLICY_IMPLEMENTATION_AND_ISSUE_CRITERIA",
        "owner_actor": owner,
        "owner_github_id": AI_POLICY_OWNER_GITHUB_ID,
        "original_decision_sha256": _ORIGINAL_DECISION_PIN,
        "proposal_sha256": _POLICY_PROPOSAL_SHA256,
        "scope_issues": [15158, 15159, 15151],
        "qualification_write_approved": False,
        "production_cutover_approved": False,
        "human_review_signature": False,
    }
    if any(policy.get(key) != value for key, value in expected.items()):
        raise ValueError("AI policy approval scope or owner identity differs")
    _value(policy, "owner_approval_reference")
    _utc(_value(policy, "decision_recorded_utc"))


def _verify_run(
    raw: bytes, reviewer: str, pins: Mapping[str, str]
) -> dict[str, object]:
    run = _object(raw, "run receipt")
    expected = {
        "schema": "bioetl_owner_ai_review_run_v1",
        "status": "FROZEN",
        "reviewer_kind": AI_REVIEWER_KIND,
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
    started, completed, frozen = (
        _run_instant(_value(run, key))
        for key in ("started_at_utc", "completed_at_utc", "frozen_at_utc")
    )
    if not started <= completed <= frozen:
        raise ValueError(
            "AI run chronology does not establish freeze before reconciliation"
        )
    return run


def _verify_coordinator_attestation(
    review: Mapping[str, object],
    artifacts: OwnerAIReviewArtifacts,
    pins: Mapping[str, str],
    run: Mapping[str, object],
    owner: str,
    coordinator: str,
) -> dict[str, object]:
    """Bind the concrete freeze decision, separately from policy and write approval."""
    record = _object(artifacts.coordinator_attestation, "owner/coordinator attestation")
    manifest = _object(artifacts.ai_source_manifest, "source manifest")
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
        "owner_github_id": AI_POLICY_OWNER_GITHUB_ID,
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


def verify_ai_authority(
    review: Mapping[str, object], artifacts: OwnerAIReviewArtifacts
) -> None:
    """Require explicit AI policy, source-bound run and independent coordinator."""
    pins = ai_input_pins(artifacts)
    if ai_blinded_cards(artifacts.blinded_archive) != artifacts.blinded_cards_csv:
        raise ValueError("AI blank cards differ from the exact blinded archive")
    expected_review = {
        "schema": AI_REVIEW_SCHEMA,
        "authority": AI_REVIEW_AUTHORITY,
        "reviewer_kind": AI_REVIEWER_KIND,
        "review_type": AI_REVIEW_TYPE,
        "authority_evidence_sha256": _sha(artifacts.authority_evidence),
        **pins,
    }
    if not expected_review.items() <= review.items() or len(set(pins.values())) != len(
        pins
    ):
        raise ValueError(
            "AI review release does not bind distinct exact artifact bytes"
        )
    owner = _review_actor(review, "owner_actor")
    reviewer = _review_actor(review, "independent_reviewer")
    coordinator = _review_actor(review, "coordinator_actor")
    if (
        reviewer.casefold() in {owner.casefold(), coordinator.casefold()}
        or _value(review, "scientific_reviewer") != reviewer
    ):
        raise ValueError("AI reviewer must be independent of the owner and coordinator")
    _verify_policy(artifacts.policy_approval, owner)
    run = _verify_run(artifacts.ai_run_receipt, reviewer, pins)
    if _review_actor(run, "primary_csv_reviewer").casefold() in {
        owner.casefold(),
        coordinator.casefold(),
    }:
        raise ValueError("AI reviewer display identity must remain independent")
    attestation = _verify_coordinator_attestation(
        review, artifacts, pins, run, owner, coordinator
    )
    authority = _object(artifacts.authority_evidence, "coordinator authority evidence")
    expected_authority = {
        "schema": "bioetl_owner_ai_review_authority_v1",
        "status": "VERIFIED",
        "reviewer_kind": AI_REVIEWER_KIND,
        "independence_verified": True,
        "result_frozen_before_reconciliation": True,
        "human_review_signature": False,
        "owner_actor": owner,
        "independent_reviewer": reviewer,
        "scientific_reviewer": reviewer,
        "coordinator_actor": coordinator,
        "normalized_decisions_sha256": _value(review, "normalized_decisions_sha256"),
        **pins,
    }
    if (
        not expected_authority.items() <= authority.items()
        or authority.get("independence_verified") is not True
        or authority.get("result_frozen_before_reconciliation") is not True
        or authority.get("human_review_signature") is not False
    ):
        raise ValueError(
            "Unverified AI coordinator authority or frozen result evidence"
        )
    _value(authority, "authority_reference")
    _value(authority, "reconciliation_reference")
    if _value(authority, "coordinator_attested_at_utc") != _value(
        attestation, "decided_at_utc"
    ):
        raise ValueError(
            "AI coordinator authority does not bind the actual attestation time"
        )
