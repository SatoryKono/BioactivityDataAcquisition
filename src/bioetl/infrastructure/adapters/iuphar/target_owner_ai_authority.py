"""The separately owner-accepted, source-bound AI scientific review protocol."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from bioetl.infrastructure.adapters.iuphar.target_owner_ai_run_receipt import (
    _object as _object,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_run_receipt import (
    _review_actor,
    verify_coordinator_attestation,
    verify_run,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    _sha,
    _utc,
    _value,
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
    return verify_run(raw, reviewer, pins, reviewer_kind=AI_REVIEWER_KIND)


def _verify_coordinator_attestation(
    review: Mapping[str, object],
    artifacts: OwnerAIReviewArtifacts,
    pins: Mapping[str, str],
    run: Mapping[str, object],
    owner: str,
    coordinator: str,
) -> dict[str, object]:
    return verify_coordinator_attestation(
        review,
        artifacts.coordinator_attestation,
        artifacts.ai_source_manifest,
        pins,
        run,
        owner,
        coordinator,
        owner_github_id=AI_POLICY_OWNER_GITHUB_ID,
    )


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
