"""Formal blinded review, signed reconciliation and separate write admission guards."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace

import pytest

from bioetl.domain.normalization.target_owner_review import OWNER_REVIEW_SHA256
from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
    verify_owner_release,
)
from tests.unit.iuphar_target_class._owner_signed_review_fixtures import (
    _OWNER,
    _bytes,
    _canonical,
    _csv,
    _receipt_fixture,
    _sha,
    _verify,
)
from tests.unit.iuphar_target_class.test_target_candidate_policy import policy as policy

pytestmark = pytest.mark.unit


def test_independent_review_and_separate_write_gate_bind_all_frozen_rows(policy):
    receipt, gate, selected, frozen, artifacts = _receipt_fixture(policy)
    approved = _verify(policy, receipt, gate, artifacts).authorizations
    assert len(approved) == len(frozen) == 979
    assert {
        target for target, grant in approved.items() if grant.verdict == "APPLY"
    } == set(selected.values())
    assert all(item.request.review_status == "HOLD" for item in frozen.values())
    assert _sha(_OWNER.read_bytes().replace(b"\r\n", b"\n")) == OWNER_REVIEW_SHA256


@pytest.mark.parametrize(
    "case",
    [
        "preliminary",
        "self_review",
        "missing_row",
        "wrong_operation",
        "duplicate",
        "reused_id",
    ],
)
def test_refuse_incomplete_or_unauthorized_receipt(policy, case):
    receipt, gate, _, _, artifacts = _receipt_fixture(policy)
    row = receipt["decisions"][0]
    if case == "preliminary":
        receipt["authority"] = "preliminary-blinded-ai"
    elif case == "self_review":
        receipt["independent_reviewer"] = receipt["owner_actor"]
    elif case == "missing_row":
        receipt["decisions"].pop()
    elif case == "wrong_operation":
        row["operation"] = "CORRECT_PARENT"
    elif case == "duplicate":
        receipt["decisions"].append(dict(row))
    elif case == "reused_id":
        row["decision_id"] = row["supersedes"]
    gate["review_release_sha256"] = _sha(_bytes(receipt))
    with pytest.raises(ValueError):
        _verify(policy, receipt, gate, artifacts)


@pytest.mark.parametrize(
    "case", ["identity_hold", "no_op", "missing_owner_gate", "same_writer", "pin"]
)
def test_refuse_invalid_separate_write_gate(policy, case):
    receipt, gate, _, frozen, artifacts = _receipt_fixture(policy)
    if case in {"identity_hold", "no_op"}:
        target = next(
            key
            for key, item in frozen.items()
            if (
                item.identity_status != "MATCHED_RF112"
                if case == "identity_hold"
                else item.request.operation == "ANNOTATE_ACTIVITY"
                and item.activity is None
            )
        )
        receipt, gate, _, _, artifacts = _receipt_fixture(
            policy, extra_approved={target}
        )
        forbidden = next(
            record for record in receipt["decisions"] if record["target_id"] == target
        )
        gate["approved_decision_ids"].append(forbidden["decision_id"])
    elif case == "missing_owner_gate":
        gate.pop("owner_approval_reference")
    elif case == "same_writer":
        gate["write_admission_actor"] = receipt["independent_reviewer"]
    elif case == "pin":
        receipt["review_reference"] = "changed after gate"
    with pytest.raises(ValueError):
        _verify(policy, receipt, gate, artifacts)


def _repin_gate(review, gate):
    gate["review_release_sha256"] = _sha(_bytes(review))


@pytest.mark.parametrize(
    "case",
    [
        "wrong_blind",
        "missing_signed_result",
        "wrong_signed_result",
        "wrong_access_log",
        "wrong_authority",
        "missing_signed_reference",
        "preliminary_kind",
    ],
)
def test_refuse_unbound_formal_artifacts(policy, case):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    if case == "wrong_blind":
        artifacts = replace(artifacts, blinded_archive=b"not the agreed archive")
    elif case == "missing_signed_result":
        artifacts = replace(artifacts, signed_result=b"")
    elif case == "wrong_signed_result":
        artifacts = replace(artifacts, signed_result=b"changed post-freeze result")
    elif case == "wrong_access_log":
        artifacts = replace(artifacts, access_log=b"different access log")
    elif case == "wrong_authority":
        artifacts = replace(artifacts, authority_evidence=b"unverified authority")
    elif case == "missing_signed_reference":
        review.pop("signed_reference")
    elif case == "preliminary_kind":
        review["reviewer_kind"] = "preliminary-ai"
    _repin_gate(review, gate)
    with pytest.raises(ValueError):
        _verify(policy, review, gate, artifacts)


def test_relabelled_ai_access_log_never_authorizes_human_review(policy):
    # Even matching artifact hashes and a newly labelled formal envelope are insufficient.
    review, gate, _, _, artifacts = _receipt_fixture(policy, role="preliminary_ai")
    with pytest.raises(ValueError, match="independent scientific reviewer role"):
        _verify(policy, review, gate, artifacts)


@pytest.mark.parametrize(
    "case",
    [
        "missing_independence",
        "not_frozen",
        "disclosure_mismatch",
        "blank_access_declaration",
        "bad_chronology",
        "self_attested_coordinator",
    ],
)
def test_formal_role_disclosure_and_freeze_guards(policy, case):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    authority = json.loads(artifacts.authority_evidence)
    access = json.loads(artifacts.access_log)
    record = access["records"][0]
    if case == "missing_independence":
        authority.pop("independence_verified")
    elif case == "not_frozen":
        authority["result_frozen_before_reconciliation"] = False
    elif case == "disclosure_mismatch":
        authority["access_record"]["prior_exposure"] = "different declaration"
    elif case == "blank_access_declaration":
        record["source_dependency"] = ""
        authority["access_record"] = record
    elif case == "bad_chronology":
        record["received_at_utc"] = "2026-12-22T07:00:00Z"
        authority["access_record"] = record
    elif case == "self_attested_coordinator":
        authority["coordinator_actor"] = authority["independent_reviewer"]
    raw = _bytes(access)
    review["access_log_sha256"] = authority["access_log_sha256"] = _sha(raw)
    proof = _bytes(authority)
    review["authority_evidence_sha256"] = _sha(proof)
    artifacts = replace(artifacts, access_log=raw, authority_evidence=proof)
    _repin_gate(review, gate)
    with pytest.raises(ValueError):
        _verify(policy, review, gate, artifacts)


def test_canonical_access_log_csv_is_accepted_and_only_human_fixture_is_admitted(
    policy,
):
    review, gate, selected, _, artifacts = _receipt_fixture(policy, csv_log=True)
    result = _verify(policy, review, gate, artifacts)
    assert {
        target
        for target, grant in result.authorizations.items()
        if grant.verdict == "APPLY"
    } == set(selected.values())


@pytest.mark.parametrize("which", ["review", "write", "authority", "access-log"])
def test_duplicate_external_json_fields_fail_closed(policy, which):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    if which == "authority":
        authority = b'{"schema":"relabelled",' + artifacts.authority_evidence[1:]
        artifacts = replace(artifacts, authority_evidence=authority)
        review["authority_evidence_sha256"] = _sha(authority)
    elif which == "access-log":
        log = b'{"records":[],' + artifacts.access_log[1:]
        authority = json.loads(artifacts.authority_evidence)
        review["access_log_sha256"] = authority["access_log_sha256"] = _sha(log)
        proof = _bytes(authority)
        review["authority_evidence_sha256"] = _sha(proof)
        artifacts = replace(artifacts, authority_evidence=proof, access_log=log)
    _repin_gate(review, gate)
    review_raw = _bytes(review)
    write_raw = _bytes(gate)
    if which == "review":
        review_raw = b'{"schema":"preliminary",' + review_raw[1:]
    elif which == "write":
        write_raw = b'{"schema":"duplicate",' + write_raw[1:]
    with pytest.raises(ValueError, match="Duplicate key"):
        verify_owner_release(
            _OWNER.read_bytes(),
            policy,
            review_raw=review_raw,
            review_sha256=_sha(review_raw),
            write_raw=write_raw,
            write_sha256=_sha(write_raw),
            artifacts=artifacts,
        )


def _certify_reconciliation(review, gate, artifacts):
    # Synthetic coordinator attestation, deliberately repinned to exercise semantic mismatch checks.
    authority = json.loads(artifacts.authority_evidence)
    pins = {
        "normalized_decisions_sha256": _sha(
            _canonical(sorted(review["decisions"], key=lambda row: row["target_id"]))
        ),
        "case_map_sha256": _sha(artifacts.case_map),
    }
    review.update(pins)
    authority.update(pins)
    proof = _bytes(authority)
    review["authority_evidence_sha256"] = _sha(proof)
    _repin_gate(review, gate)
    return replace(artifacts, authority_evidence=proof)


@pytest.mark.parametrize("case", ["HOLD", "REJECT"])
def test_unchanged_signed_nonapproval_cannot_be_upgraded_even_with_reissued_pins(
    policy, case
):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    row = next(item for item in review["decisions"] if item["verdict"] == case)
    row.update(
        verdict="APPROVED",
        reason="Synthetic form scope",
        reason_source_field="scope_reason",
    )
    gate["approved_decision_ids"].append(row["decision_id"])
    certified = _certify_reconciliation(review, gate, artifacts)
    assert certified.signed_result == artifacts.signed_result
    assert certified.case_map == artifacts.case_map
    with pytest.raises(ValueError, match="contradicts signed human disposition"):
        _verify(policy, review, gate, certified)


@pytest.mark.parametrize(
    "case",
    [
        "swapped_card",
        "wrong_form",
        "wrong_owner_record",
        "wrong_evidence",
        "wrong_neutral_tuple",
        "wrong_supplement",
        "missing_case",
    ],
)
def test_coordinator_map_cannot_substitute_cards_or_source_records(policy, case):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    cases = json.loads(artifacts.case_map)
    if case == "swapped_card":
        cases[0]["review_card_id"], cases[1]["review_card_id"] = (
            cases[1]["review_card_id"],
            cases[0]["review_card_id"],
        )
    elif case == "wrong_form":
        cases[0]["expected_form_sha256"] = "1" * 64
    elif case == "wrong_owner_record":
        cases[0]["source_record_sha256"] = "2" * 64
    elif case == "wrong_evidence":
        cases[0]["source_evidence_hash"] = "3" * 64
    elif case == "wrong_neutral_tuple":
        cases[0]["neutral_tuple_sha256"] = "4" * 64
    elif case == "wrong_supplement":
        cases[-1]["cohort"] = "RF-003"
    elif case == "missing_case":
        cases.pop()
    certified = _certify_reconciliation(
        review, gate, replace(artifacts, case_map=_canonical(cases))
    )
    with pytest.raises(ValueError):
        _verify(policy, review, gate, certified)


@pytest.mark.parametrize(
    "case",
    ["wrong_card", "wrong_signed_evidence", "missing_reason", "fabricated_reason"],
)
def test_normalized_decision_provenance_and_reason_are_signed_card_bound(policy, case):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    row = next(item for item in review["decisions"] if item["verdict"] == "HOLD")
    if case == "wrong_card":
        row["review_card_id"] = review["decisions"][-1]["review_card_id"]
    elif case == "wrong_signed_evidence":
        row["independent_evidence_sha256"] = "1" * 64
    elif case == "missing_reason":
        row.pop("reason")
    elif case == "fabricated_reason":
        row["reason"] = "Invented coordinator rationale"
    certified = _certify_reconciliation(review, gate, artifacts)
    with pytest.raises(ValueError):
        _verify(policy, review, gate, certified)


def test_formal_approval_without_write_gate_retains_signed_reason(policy):
    review, gate, selected, _, artifacts = _receipt_fixture(policy)
    gate["approved_decision_ids"] = []
    result = _verify(policy, review, gate, artifacts).authorizations
    for target in selected.values():
        grant = result[target]
        assert (
            grant.verdict == "APPROVED_NO_WRITE_GATE"
            and grant.formal_verdict == "APPROVED"
        )
        assert grant.reason == "Synthetic form scope"
        assert grant.reason_source_field == "scope_reason"


def test_signed_csv_cannot_change_neutral_identity_even_with_new_attested_hash(policy):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    reader = csv.DictReader(io.StringIO(artifacts.signed_result.decode()))
    signed = list(reader)
    signed[0]["component_id"] = "99999999"
    result = _csv(reader.fieldnames, signed)
    authority = json.loads(artifacts.authority_evidence)
    access = json.loads(artifacts.access_log)
    access["records"][0]["result_sha256"] = _sha(result)
    access_log = _bytes(access)
    pins = {"signed_result_sha256": _sha(result), "access_log_sha256": _sha(access_log)}
    review.update(pins)
    authority.update(pins)
    authority["statement_result_sha256"] = pins["signed_result_sha256"]
    authority["access_record"] = access["records"][0]
    proof = _bytes(authority)
    review["authority_evidence_sha256"] = _sha(proof)
    _repin_gate(review, gate)
    changed = replace(
        artifacts, signed_result=result, access_log=access_log, authority_evidence=proof
    )
    with pytest.raises(ValueError, match="substituted a frozen neutral card"):
        _verify(policy, review, gate, changed)


@pytest.mark.parametrize("signed, relabelled", [("HOLD", "REJECT"), ("REJECT", "HOLD")])
def test_signed_nonapproval_kind_is_preserved(policy, signed, relabelled):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    row = next(item for item in review["decisions"] if item["verdict"] == signed)
    row["verdict"] = relabelled
    certified = _certify_reconciliation(review, gate, artifacts)
    with pytest.raises(ValueError, match="contradicts signed human disposition"):
        _verify(policy, review, gate, certified)


def _resigned_fixture(review, gate, artifacts, card_id, **changes):
    reader = csv.DictReader(io.StringIO(artifacts.signed_result.decode()))
    signed = list(reader)
    card = next(item for item in signed if item["review_card_id"] == card_id)
    card.update(changes)
    decisions = next(
        item for item in review["decisions"] if item["review_card_id"] == card_id
    )
    decisions["independent_evidence_sha256"] = _sha(_canonical(card))
    result = _csv(reader.fieldnames, signed)
    authority = json.loads(artifacts.authority_evidence)
    access = json.loads(artifacts.access_log)
    access["records"][0]["result_sha256"] = _sha(result)
    access_log = _bytes(access)
    pins = {"signed_result_sha256": _sha(result), "access_log_sha256": _sha(access_log)}
    review.update(pins)
    authority.update(pins)
    authority["statement_result_sha256"] = pins["signed_result_sha256"]
    authority["access_record"] = access["records"][0]
    proof = _bytes(authority)
    review["authority_evidence_sha256"] = _sha(proof)
    return _certify_reconciliation(
        review,
        gate,
        replace(
            artifacts,
            signed_result=result,
            access_log=access_log,
            authority_evidence=proof,
        ),
    )


@pytest.mark.parametrize("noop", [False, True])
def test_activity_set_must_exactly_support_frozen_single_action_or_noop(policy, noop):
    review, gate, selected, frozen, artifacts = _receipt_fixture(policy)
    if noop:
        target = next(
            key
            for key, item in frozen.items()
            if item.request.operation == "ANNOTATE_ACTIVITY" and item.activity is None
        )
        review, gate, selected, frozen, artifacts = _receipt_fixture(
            policy, extra_approved={target}
        )
    else:
        target = selected["ANNOTATE_ACTIVITY"]
    row = next(item for item in review["decisions"] if item["target_id"] == target)
    activities = (
        ["Synthetic unrelated activity"]
        if noop
        else [frozen[target].activity, "Synthetic unrelated activity"]
    )
    certified = _resigned_fixture(
        review,
        gate,
        artifacts,
        row["review_card_id"],
        independent_activity_json=json.dumps(activities),
    )
    with pytest.raises(ValueError, match="contradicts signed human disposition"):
        _verify(policy, review, gate, certified)
    row["verdict"] = "HOLD"
    if row["decision_id"] in gate["approved_decision_ids"]:
        gate["approved_decision_ids"].remove(row["decision_id"])
    certified = _certify_reconciliation(review, gate, certified)
    grant = _verify(policy, review, gate, certified).authorizations[target]
    assert grant.verdict == "HOLD" and grant.formal_verdict == "HOLD"
    assert grant.signed_verdicts["approval"] == "APPROVED"
    assert grant.reconciliation_reason == "UNSUPPORTED_OPERATION"


@pytest.mark.parametrize(
    "verdict, expected", [("REJECT", "REJECT"), ("ABSTAIN", "HOLD")]
)
def test_relevant_parent_verdict_cannot_be_upgraded_by_overall_approval(
    policy, verdict, expected
):
    review, gate, selected, _, artifacts = _receipt_fixture(policy)
    target = selected["CORRECT_SUBCLASS"]
    row = next(item for item in review["decisions"] if item["target_id"] == target)
    reason_field = "counterevidence" if verdict == "REJECT" else "abstention_reason"
    reason = "Synthetic signed parent limitation"
    certified = _resigned_fixture(
        review,
        gate,
        artifacts,
        row["review_card_id"],
        parent_verdict=verdict,
        **{reason_field: reason},
    )
    with pytest.raises(ValueError, match="contradicts signed human disposition"):
        _verify(policy, review, gate, certified)
    row.update(verdict=expected, reason_source_field=reason_field, reason=reason)
    gate["approved_decision_ids"].remove(row["decision_id"])
    certified = _certify_reconciliation(review, gate, certified)
    grant = _verify(policy, review, gate, certified).authorizations[target]
    assert grant.verdict == expected and grant.reason == reason
    assert (
        grant.signed_verdicts["parent_verdict"] == verdict
        and grant.signed_verdicts["approval"] == "APPROVED"
    )


def test_verbatim_multiline_signed_rationale_is_preserved(policy):
    review, gate, selected, _, artifacts = _receipt_fixture(policy)
    target = selected["SYNC_WORKING_SUBCLASS"]
    row = next(item for item in review["decisions"] if item["target_id"] == target)
    reason = "  Synthetic exact molecular form.\nPreserve trailing whitespace.  "
    row["reason"] = reason
    certified = _resigned_fixture(
        review, gate, artifacts, row["review_card_id"], scope_reason=reason
    )
    result = _verify(policy, review, gate, certified).authorizations[target]
    assert result.reason == reason and result.verdict == "APPLY"


def test_substituted_extracted_blank_csv_fails_attested_member_hash(policy):
    review, gate, _, _, artifacts = _receipt_fixture(policy)
    changed = replace(artifacts, blinded_cards_csv=artifacts.blinded_cards_csv + b"\n")
    with pytest.raises(ValueError, match="source bytes"):
        _verify(policy, review, gate, changed)
