"""Synthetic-only coverage for the standalone RF113 scope and separate authority."""

from dataclasses import fields, replace
import json
from types import SimpleNamespace

import pytest

from bioetl.domain.normalization.target_classification_correction_contract import (
    CandidateCorrection,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_projection import project_owner
from bioetl.domain.normalization.target_owner_qualification import (
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_scope import ScopeAuthorization
from bioetl.infrastructure.adapters.iuphar import target_owner_scope_release as release
from tests.unit.iuphar_target_class.test_target_candidate_policy import (
    policy as policy,
    review as review,
)

pytestmark = pytest.mark.unit


def _scope_fixture(review, operation):
    req, row = review
    row = dict(row)
    req = replace(req, approvals=req.approvals | {"owner"})
    if operation != "SYNC_WORKING_SUBCLASS":
        req = CandidateCorrection(
            **{
                field.name: getattr(req, field.name)
                for field in fields(CandidateCorrection)
            }
        )
    if operation == "CORRECT_SUBCLASS":
        row["effective_subclasses"] = "[]"
        req = replace(req, operation=operation, previous_subclasses=frozenset())
    elif operation == "FILL_MISSING":
        row.update(
            effective_class=None,
            effective_source="none",
            effective_subclasses="[]",
            decision_status="unresolved",
        )
        req = replace(
            req,
            operation=operation,
            previous_subclasses=frozenset(),
            previous_class=None,
            proposed_class="Enzyme",
            proposed_subclasses=frozenset({"Enzyme-associated protein"}),
            previous_decision_status="unresolved",
        )
    return ScopeAuthorization(
        req,
        dict(row),
        ("target_silver", "target_gold"),
        "APPLY",
        "synthetic",
        "r",
        "w",
        {"target_silver": "s", "target_gold": "g"},
    ), row


@pytest.mark.parametrize(
    "operation", ["SYNC_WORKING_SUBCLASS", "CORRECT_SUBCLASS", "FILL_MISSING"]
)
def test_rf113_scope_exact_layer_projection_and_refusal(policy, review, operation):
    decision, row = _scope_fixture(review, operation)
    target = decision.request.target_id
    with _owner_qualification_rows({}, {target: decision}) as scope:
        assert project_owner(None, row, policy, composite=True) is None
        delta = project_owner(None, row, policy, composite=False)
        assert delta
        projected = {**row, **delta}
        assert projected["effective_class"] == decision.request.proposed_class
        assert (
            projected["target_working_subclass"] in decision.request.proposed_subclasses
        )
        assert projected["iuphar_class"] == row["iuphar_class"]
        for layer in decision.layers:
            assert scope.scope_dispositions[layer][target]["disposition"] == "APPLY"
            assert valid_effective_subclasses(
                projected,
                projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                owner_layer=layer,
            )
        assert not valid_effective_subclasses(
            projected,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="composite_silver_classification_projection",
        )
    assert not valid_effective_subclasses(
        projected,
        projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
        owner_layer="target_silver",
    )


@pytest.mark.parametrize(
    "changed",
    [
        {"effective_subclasses": '["different"]'},
        {"ec_assignment_status": "multiple_groups"},
        {"taxonomy_id": 10090},
        {"target_subclass_evidence": "{}"},
    ],
)
def test_rf113_scope_stale_or_wrong_before_state_cannot_write(policy, review, changed):
    decision, row = _scope_fixture(review, "FILL_MISSING")
    target = decision.request.target_id
    with _owner_qualification_rows({}, {target: decision}) as scope:
        assert project_owner(None, {**row, **changed}, policy, composite=False) == {}
        assert not scope.sealed
        assert (
            scope.scope_dispositions["target_silver"][target]["disposition"]
            == "CONFLICT_HOLD"
        )


def test_rf113_scope_missing_write_or_gold_guard_refuses(policy, review):
    decision, row = _scope_fixture(review, "CORRECT_SUBCLASS")
    target = decision.request.target_id
    with _owner_qualification_rows(
        {}, {target: replace(decision, verdict="APPROVED_NO_WRITE_GATE")}
    ) as scope:
        assert project_owner(None, row, policy, composite=False) is None
        assert not scope.sealed
    with _owner_qualification_rows(
        {}, {target: replace(decision, layers=("target_silver",))}
    ) as scope:
        assert project_owner(None, row, policy, composite=False)
        assert "target_gold" not in scope.sealed


def _receipt_fixture():
    # No production names, data, or admission receipts are written by this fixture.
    files = dict.fromkeys(release.SCOPE_FILES, b"synthetic")
    rows = [
        {"decision_id": "synthetic-good", "scope_verdict": "ELIGIBLE"},
        {"decision_id": "synthetic-hold", "scope_verdict": "HOLD_UNVERIFIED_EC_GROUPS"},
    ]
    base = SimpleNamespace(
        authorizations={
            "synthetic": SimpleNamespace(
                review_sha256="base-digest", reviewer_kind="ai-source-bound-independent"
            )
        }
    )
    common = {
        "owner_actor": "SatoryKono",
        "coordinator_actor": "SatoryKono",
        "reviewer_actor": "Codex AI, GPT-6; exact runtime model identifier unavailable",
        "base_review_release_sha256": "base-digest",
        "normalized_scope_decisions_sha256": release.canonical_scope_digest(rows),
        "artifact_sha256": {k: release.sha(v) for k, v in files.items()},
    }

    def encode(value):
        return json.dumps(value).encode()

    files["scope-attestation.json"] = encode(
        dict(
            **common,
            schema="bioetl_owner_rf113_scope_attestation_v1",
            decision="ATTEST_SOURCE_BOUND_SCOPE_RELEASE",
            policy_approval_sha256=release.POLICY_SHA256,
            qualification_write_approved=False,
            production_cutover_approved=False,
            attestation_reference="synthetic test only",
        )
    )
    files["scope-review.json"] = encode(
        dict(
            **common,
            schema="bioetl_target_rf113_qualification_scope_v1",
            authority="owner-accepted-rf113-bounded-source-corrections",
            status="FINAL",
            scope_attestation_sha256=release.sha(files["scope-attestation.json"]),
            decisions=rows,
        )
    )
    pin = release.sha(files["scope-review.json"])
    write = {
        "schema": "bioetl_owner_rf113_scope_write_admission_v1",
        "authority": "owner-approved-rf113-scope-qualification-write",
        "review_release_sha256": pin,
        "owner_actor": "SatoryKono",
        "write_admission_actor": "SatoryKono",
        "qualification_write_approved": True,
        "production_cutover_approved": False,
        "approval_reference": "synthetic test only",
        "approved_decision_ids": ["synthetic-good"],
    }
    return base, files, rows, pin, write


@pytest.mark.parametrize(
    "change",
    [
        None,
        {"write_admission_actor": "Codex AI"},
        {"approved_decision_ids": ["synthetic-hold"]},
        {"approved_decision_ids": ["synthetic-good", "synthetic-good"]},
        {"production_cutover_approved": True},
    ],
)
def test_rf113_scope_separate_write_gate(change):
    base, files, rows, pin, write = _receipt_fixture()
    release._verify_scope_review(base, files, rows, pin)
    files["scope-write-admission.json"] = json.dumps(
        {**write, **(change or {})}
    ).encode()
    write_pin = release.sha(files["scope-write-admission.json"])
    if change is None:
        assert release._verify_scope_gate(base, files, rows, pin, write_pin) == {
            "synthetic-good"
        }
    else:
        with pytest.raises(ValueError):
            release._verify_scope_gate(base, files, rows, pin, write_pin)


def test_rf113_scope_tampered_native_ledger_refuses():
    base, files, rows, pin, _ = _receipt_fixture()
    files["silver-prestate-ledger.json"] = b"replaced"
    with pytest.raises(ValueError, match="attestation"):
        release._verify_scope_review(base, files, rows, pin)


def test_rf113_scope_scientific_approval_does_not_waive_prior_no_go():
    rows = [{"decision_id": "synthetic", "target_id": "synthetic"}]
    native = {
        "synthetic": {
            "pre_owner_state": {"target_subclass_evidence": '{"admission":"No-Go"}'}
        }
    }
    release._require_admissible_prestate(rows, native, set())
    with pytest.raises(ValueError, match="No-Go"):
        release._require_admissible_prestate(rows, native, {"synthetic"})


def test_rf004_reserve_retains_original_hold_and_has_silver_seal_only(policy, review):
    decision, row = _scope_fixture(review, "FILL_MISSING")
    target = decision.request.target_id
    origin = {
        "original_case_id": "synthetic-rf004",
        "original_ai_disposition": "HOLD_FORM_SCOPE",
    }
    reserve = replace(
        decision,
        scope_version="rf113-original-rf004-reserve-v1",
        original_rf004_evidence=origin,
        layers=("target_silver",),
    )
    with _owner_qualification_rows({}, {target: reserve}) as scope:
        delta = project_owner(None, row, policy, composite=False)
        assert delta
        projected = {**row, **delta}
        admission = json.loads(projected["target_subclass_evidence"])["owner_admission"]
        assert admission["original_rf004_reconciliation"] == origin
        assert admission["scope_version"] == reserve.scope_version
        assert (
            scope.scope_dispositions["target_silver"][target]["scope_version"]
            == reserve.scope_version
        )
        assert valid_effective_subclasses(
            projected,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="target_silver",
        )
        assert not valid_effective_subclasses(
            projected,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="target_gold",
        )


def test_rf004_reserve_requires_distinct_receipt_versions():
    from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_release import (
        _RESERVE_V1,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_scope_gate import (
        verify_scope_write_contract,
    )

    base, _, rows, _, _ = _receipt_fixture()
    files = dict.fromkeys(_RESERVE_V1.evidence_files, b"synthetic-reserve")
    common = {
        "owner_actor": "SatoryKono",
        "coordinator_actor": "SatoryKono",
        "reviewer_actor": "Codex AI, GPT-6; exact runtime model identifier unavailable",
        "base_review_release_sha256": "base-digest",
        "normalized_scope_decisions_sha256": release.canonical_scope_digest(rows),
        "artifact_sha256": {key: release.sha(value) for key, value in files.items()},
    }
    files["reserve-attestation.json"] = json.dumps(
        {
            **common,
            "schema": _RESERVE_V1.attestation_schema,
            "decision": _RESERVE_V1.attestation_decision,
            "policy_approval_sha256": _RESERVE_V1.policy_sha256,
            "qualification_write_approved": False,
            "production_cutover_approved": False,
            "attestation_reference": "synthetic reserve only",
        }
    ).encode()
    files["reserve-review.json"] = json.dumps(
        {
            **common,
            "schema": _RESERVE_V1.review_schema,
            "authority": _RESERVE_V1.review_authority,
            "status": "FINAL",
            "reserve_attestation_sha256": release.sha(
                files["reserve-attestation.json"]
            ),
            "decisions": rows,
        }
    ).encode()
    review_pin = release.sha(files["reserve-review.json"])
    write = {
        "schema": _RESERVE_V1.write_schema,
        "authority": _RESERVE_V1.write_authority,
        "review_release_sha256": review_pin,
        "owner_actor": "SatoryKono",
        "write_admission_actor": "SatoryKono",
        "qualification_write_approved": True,
        "production_cutover_approved": False,
        "approval_reference": "synthetic reserve only",
        "approved_decision_ids": ["synthetic-good"],
    }
    files["reserve-write-admission.json"] = json.dumps(write).encode()
    assert verify_scope_write_contract(
        base,
        files,
        rows,
        review_pin,
        release.sha(files["reserve-write-admission.json"]),
        _RESERVE_V1,
    ) == {"synthetic-good"}
    write["schema"] = "bioetl_owner_rf113_scope_write_admission_v1"
    files["reserve-write-admission.json"] = json.dumps(write).encode()
    with pytest.raises(ValueError, match="write gate"):
        verify_scope_write_contract(
            base,
            files,
            rows,
            review_pin,
            release.sha(files["reserve-write-admission.json"]),
            _RESERVE_V1,
        )


def test_rf004_reserve_cli_requires_pair_and_forwards_distinct_pins(
    tmp_path, monkeypatch
):
    from scripts.ops import target_classification_migration as runner

    args = [
        "workflow",
        "--attempt-root",
        str(tmp_path),
        "--bronze-date",
        "2026-12-21",
        "--rf113-reserve-review-sha256",
        "r",
    ]
    calls = []

    def execute(*_args, **kwargs):
        calls.append(kwargs)
        return 0

    monkeypatch.setattr(runner, "_run_subclass_qualification", execute)
    with pytest.raises(SystemExit):
        runner._qualify_subclasses(args)
    assert calls == []
    assert runner._qualify_subclasses([*args, "--rf113-reserve-write-sha256", "w"]) == 0
    assert calls[0]["reserve_pins"] == ("r", "w")
    assert calls[0]["scope_pins"] is None


def test_rf004_reserve_composite_refuses_before_layout(tmp_path):
    from datetime import date

    from scripts.ops import target_classification_migration as runner

    with pytest.raises(ValueError, match="Composite before-state"):
        runner._run_subclass_qualification(
            "composite", tmp_path, date(2026, 12, 21), reserve_pins=("r", "w")
        )
