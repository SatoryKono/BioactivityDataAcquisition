"""In-memory synthetic fixtures for the exact blinded owner-review protocol."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile, ZipInfo

from bioetl.domain.normalization.target_candidate_policy import CANDIDATE_SHA256
from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
    REVIEW_PACKAGE_SHA256,
    verify_owner_release,
)
from bioetl.domain.normalization.target_owner_review import (
    OWNER_REVIEW_SHA256,
    owner_reviews,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    OwnerReviewArtifacts,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_reconciliation import (
    ANSWERS,
    NEUTRAL,
)

_OWNER = (
    Path(__file__).resolve().parents[3]
    / "configs/reference/iuphar/candidate-v4/owner-decisions-v1.jsonl"
)
_ROLES = frozenset(
    {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
)


def _bytes(doc):
    return json.dumps(doc, sort_keys=True).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode()


def _csv(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def _card_id(target):
    return str(UUID(bytes=hashlib.sha256(target.encode()).digest()[:16], version=4))


def _neutral_card(prior):
    req = prior.request
    return {
        "target_id": req.target_id,
        "entity_id": req.entity_id,
        "name": "Synthetic case",
        "organism": "Synthetic organism",
        "taxon": req.taxon,
        "type": req.entity,
        "component_id": req.component_id,
        "accession": req.accession,
        "component_description": "Synthetic blinded form",
        "species_group_flag": "0",
        "form_sha256": req.form_sha256,
    }


def _signed_card(blank, prior, approved, rejected):
    card = dict(blank)
    card.update(
        reviewer="synthetic-reviewer",
        review_type="human-formal-independent",
        review_date_utc="2026-12-22",
        signed_at="2026-12-22T10:05:00Z",
        identity_verdict="APPROVED" if approved else "HOLD",
        parent_verdict="APPROVED" if approved else "HOLD",
        subclass_verdict="APPROVED" if approved else "HOLD",
        approval="APPROVED" if approved else ("REJECT" if rejected else "HOLD"),
        scope_reason="Synthetic form scope",
    )
    if approved:
        req = prior.request
        card.update(
            independent_parent=req.proposed_class,
            independent_label=prior.approved_label,
            independent_subclasses_json=json.dumps(sorted(req.proposed_subclasses)),
            independent_activity_json=json.dumps(
                [prior.activity] if prior.activity else []
            ),
            primary_source="Synthetic source",
            source_id="synthetic-source-id",
            source_url="https://example.invalid/formal-fixture",
            source_version="test-only-v1",
            function_and_form="Synthetic reviewed molecular form",
        )
        if req.operation == "ANNOTATE_ACTIVITY":
            card.update(parent_verdict="HOLD", subclass_verdict="HOLD")
    elif rejected:
        card["counterevidence"] = "Synthetic signed rejection rationale"
    else:
        card["abstention_reason"] = "Synthetic signed abstention rationale"
        card["evidence_requirements"] = "Synthetic missing evidence"
    return card


def _owner_cards(frozen, approved):
    source_hashes = {
        json.loads(line)["request"]["target_id"]: _sha(line)
        for line in _OWNER.read_bytes().splitlines()
    }
    blank_cards, signed_cards, cases, decisions = [], [], [], []
    rejected = next(target for target in frozen if target not in approved)
    for target, prior in frozen.items():
        neutral = _neutral_card(prior)
        card_id = _card_id(target)
        blank = {"review_card_id": card_id, **neutral, **dict.fromkeys(ANSWERS, "")}
        signed = _signed_card(blank, prior, target in approved, target == rejected)
        blank_cards.append(blank)
        signed_cards.append(signed)
        req = prior.request
        cases.append(
            {
                "case_id": req.decision_id,
                "cohort": "RF-003",
                "target_id": target,
                "source_member": "RF-003/owner-decisions-v1.jsonl",
                "source_record_sha256": source_hashes[target],
                "source_evidence_hash": req.evidence_hash,
                "expected_form_sha256": req.form_sha256,
                "review_card_id": card_id,
                "neutral_tuple_sha256": _sha(_canonical(neutral)),
            }
        )
        reason_field = (
            "scope_reason"
            if target in approved
            else ("counterevidence" if target == rejected else "abstention_reason")
        )
        decisions.append(
            {
                "target_id": target,
                "review_card_id": card_id,
                "decision_id": f"synthetic:{target}",
                "supersedes": req.decision_id,
                "owner_evidence_sha256": req.evidence_hash,
                "operation": req.operation,
                "approved_label": prior.approved_label,
                "verdict": signed["approval"],
                "independent_evidence_sha256": _sha(_canonical(signed)),
                "reason_source_field": reason_field,
                "reason": signed[reason_field],
            }
        )
    return blank_cards, signed_cards, cases, decisions


def _supplement_cards(blank_cards, signed_cards, cases):
    for index in range(3):
        target = f"SYNTHETIC-RF004-{index}"
        neutral = dict.fromkeys(NEUTRAL, "synthetic")
        neutral.update(
            target_id=target,
            entity_id=f"chembl:{target}",
            form_sha256=_sha(target.encode()),
        )
        card_id = _card_id(target)
        blank = {"review_card_id": card_id, **neutral, **dict.fromkeys(ANSWERS, "")}
        signed = _signed_card(blank, None, False, False)
        blank_cards.append(blank)
        signed_cards.append(signed)
        cases.append(
            {
                "case_id": f"RF004:{target}",
                "cohort": "RF-004",
                "target_id": target,
                "source_member": "RF-004/source-evidence.jsonl",
                "source_record_sha256": _sha(b"synthetic record"),
                "source_evidence_hash": _sha(b"synthetic source"),
                "rf112_record_sha256": _sha(b"synthetic rf112"),
                "expected_form_sha256": neutral["form_sha256"],
                "review_card_id": card_id,
                "neutral_tuple_sha256": _sha(_canonical(neutral)),
            }
        )


def _formal_artifacts(frozen, approved, *, role="independent_reviewer", csv_log=False):
    blank_cards, signed_cards, cases, decisions = _owner_cards(frozen, approved)
    _supplement_cards(blank_cards, signed_cards, cases)
    columns = ("review_card_id", *NEUTRAL, *ANSWERS)
    buffer = io.BytesIO()
    blank_csv = _csv(columns, blank_cards)
    with ZipFile(buffer, "w") as archive:
        archive.writestr(ZipInfo("blind-review-v4.csv"), blank_csv)
        archive.writestr(ZipInfo("review-protocol-v4.md"), "Test-only blinded protocol")
    blinded = buffer.getvalue()
    result = _csv(columns, signed_cards)
    statement = (
        b"Synthetic signed human review statement fixture, not scientific evidence."
    )
    private_map = _canonical(cases)
    record = {
        "recipient_id": "synthetic-reviewer",
        "role": role,
        "authority": "synthetic-human-reviewer-appointment",
        "affiliation": "synthetic-affiliation",
        "independence_declaration": "synthetic verified independence",
        "prior_exposure": "declared none",
        "source_dependency": "declared none",
        "issued_at_utc": "2026-12-22T08:00:00Z",
        "archive_sha256": _sha(blinded),
        "received_at_utc": "2026-12-22T10:00:00Z",
        "result_sha256": _sha(result),
        "freeze_approver": "synthetic-coordinator",
        "signed_at": "2026-12-22T10:10:00Z",
    }
    access_log = (
        _csv(list(record), [record]) if csv_log else _bytes({"records": [record]})
    )
    pins = {
        "blinded_archive_sha256": _sha(blinded),
        "blinded_cards_sha256": _sha(blank_csv),
        "signed_result_sha256": _sha(result),
        "signed_statement_sha256": _sha(statement),
        "case_map_sha256": _sha(private_map),
        "access_log_sha256": _sha(access_log),
        "normalized_decisions_sha256": _sha(
            _canonical(sorted(decisions, key=lambda row: row["target_id"]))
        ),
    }
    authority = {
        "schema": "bioetl_owner_review_authority_v1",
        "status": "VERIFIED",
        "reviewer_kind": "human-formal-independent",
        "review_type": "human-formal-independent",
        "independence_verified": True,
        "result_frozen_before_reconciliation": True,
        "signed_statement_verified": True,
        "signed_statement_signer": "synthetic-reviewer",
        "statement_archive_sha256": pins["blinded_archive_sha256"],
        "statement_result_sha256": pins["signed_result_sha256"],
        **pins,
        "owner_actor": "synthetic-owner",
        "independent_reviewer": "synthetic-reviewer",
        "scientific_reviewer": "synthetic-reviewer",
        "signed_at": record["signed_at"],
        "signed_reference": "synthetic signed reference",
        "coordinator_actor": "synthetic-coordinator",
        "authority_reference": "synthetic verified human role",
        "reconciliation_reference": "synthetic post-freeze reconciliation",
        "access_record": record,
    }
    raw = _bytes(authority)
    fields = {
        **pins,
        "authority_evidence_sha256": _sha(raw),
        "reviewer_kind": authority["reviewer_kind"],
        "review_type": authority["review_type"],
        "signed_at": authority["signed_at"],
        "signed_reference": authority["signed_reference"],
    }
    return (
        OwnerReviewArtifacts(
            blinded, blank_csv, result, statement, private_map, access_log, raw
        ),
        fields,
        decisions,
    )


def _receipt_fixture(
    policy, *, role="independent_reviewer", csv_log=False, extra_approved=frozenset()
):
    frozen = owner_reviews(_OWNER.read_bytes(), policy, layer="target_gold")
    selected = {}
    for target, entry in frozen.items():
        if entry.identity_status != "MATCHED_RF112" or (
            entry.request.operation == "ANNOTATE_ACTIVITY" and entry.activity is None
        ):
            continue
        selected.setdefault(entry.request.operation, target)
    artifacts, formal_fields, decisions = _formal_artifacts(
        frozen, set(selected.values()) | extra_approved, role=role, csv_log=csv_log
    )
    review = {
        **formal_fields,
        "schema": "bioetl_owner_independent_review_v2",
        "authority": "formal-independent-scientific-adjudication",
        "status": "FINAL",
        "owner_release_sha256": OWNER_REVIEW_SHA256,
        "review_package_sha256": REVIEW_PACKAGE_SHA256,
        "candidate_sha256": CANDIDATE_SHA256,
        "baseline_sha256": policy.baseline_sha256,
        "profile_sha256": policy.profile_sha256,
        "owner_actor": "synthetic-owner",
        "independent_reviewer": "synthetic-reviewer",
        "scientific_reviewer": "synthetic-reviewer",
        "review_reference": "test-only-adjudication",
        "decisions": decisions,
    }
    gate = {
        "schema": "bioetl_owner_write_admission_v2",
        "authority": "owner-approved-qualification-write",
        "owner_actor": "synthetic-owner",
        "owner_approval_reference": "test-only-owner-approval",
        "write_admission_actor": "synthetic-owner",
        "write_admission_reference": "test-only-write",
        "review_release_sha256": _sha(_bytes(review)),
        "approved_decision_ids": [
            f"synthetic:{target}" for target in selected.values()
        ],
    }
    return review, gate, selected, frozen, artifacts


def _verify(policy, review, gate, artifacts):
    # Test-only bytes. No receipts are persisted or made available to qualification.
    raw = _bytes(review)
    write = _bytes(gate)
    return verify_owner_release(
        _OWNER.read_bytes(),
        policy,
        review_raw=raw,
        review_sha256=_sha(raw),
        write_raw=write,
        write_sha256=_sha(write),
        artifacts=artifacts,
    )
