"""Synthetic-only owner operation qualification, receipt and readback guards."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields, replace
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CANDIDATE_SHA256,
)
from bioetl.domain.normalization.target_classification_correction import (
    CandidateCorrection,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_projection import (
    OwnerAuthorization,
    _owner_qualification_rows,
    owner_qualification,
    project_owner,
)
from bioetl.domain.normalization.target_owner_release import (
    REVIEW_PACKAGE_SHA256,
    verify_owner_release,
)
from bioetl.domain.normalization.target_owner_review import (
    OWNER_REVIEW_SHA256,
    OwnerReview,
    owner_reviews,
)
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    prepare_ec_input,
)
from tests.unit.iuphar_target_class.test_target_candidate_policy import (
    policy as policy,
    review as review,
)

pytestmark = pytest.mark.unit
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


def _receipt_fixture(policy):
    frozen = owner_reviews(_OWNER.read_bytes(), policy, layer="target_gold")
    selected = {}
    for target, entry in frozen.items():
        if entry.identity_status != "MATCHED_RF112" or (
            entry.request.operation == "ANNOTATE_ACTIVITY" and entry.activity is None
        ):
            continue
        selected.setdefault(entry.request.operation, target)
    review = {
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
        "decisions": [
            {
                "target_id": target,
                "decision_id": f"synthetic:{target}",
                "supersedes": entry.request.decision_id,
                "owner_evidence_sha256": entry.request.evidence_hash,
                "operation": entry.request.operation,
                "approved_label": entry.approved_label,
                "verdict": "APPROVED" if target in selected.values() else "HOLD",
                "independent_evidence_sha256": _sha(f"synthetic:{target}".encode())
                if target in selected.values()
                else None,
            }
            for target, entry in frozen.items()
        ],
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
    return review, gate, selected, frozen


def _verify(policy, review, gate):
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
    )


def test_independent_review_and_separate_write_gate_bind_all_frozen_rows(policy):
    receipt, gate, selected, frozen = _receipt_fixture(policy)
    approved = _verify(policy, receipt, gate).authorizations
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
    receipt, gate, _, _ = _receipt_fixture(policy)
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
        _verify(policy, receipt, gate)


@pytest.mark.parametrize(
    "case", ["identity_hold", "no_op", "missing_owner_gate", "same_writer", "pin"]
)
def test_refuse_invalid_separate_write_gate(policy, case):
    receipt, gate, _, frozen = _receipt_fixture(policy)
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
        forbidden = next(
            record for record in receipt["decisions"] if record["target_id"] == target
        )
        forbidden.update(
            verdict="APPROVED", independent_evidence_sha256=_sha(b"synthetic-evidence")
        )
        gate["approved_decision_ids"].append(forbidden["decision_id"])
        gate["review_release_sha256"] = _sha(_bytes(receipt))
    elif case == "missing_owner_gate":
        gate.pop("owner_approval_reference")
    elif case == "same_writer":
        gate["write_admission_actor"] = receipt["independent_reviewer"]
    elif case == "pin":
        receipt["review_reference"] = "changed after gate"
    with pytest.raises(ValueError):
        _verify(policy, receipt, gate)


def _operation_fixture(review, operation):
    req, row = review
    row = dict(row)
    label = req.approved_label
    activity = None
    changes = {
        "review_status": "HOLD",
        "approvals": frozenset({"owner"}),
        "independent_conclusion": None,
    }
    if operation != "SYNC_WORKING_SUBCLASS":
        req = CandidateCorrection(
            **{f.name: getattr(req, f.name) for f in fields(CandidateCorrection)}
        )
    if operation == "CORRECT_SUBCLASS":
        changes.update(
            operation=operation,
            previous_subclasses=frozenset({"Annexins"}),
            previous_working_subclass="Annexins",
            previous_status="local",
        )
        row.update(
            effective_subclasses='["Annexins"]',
            target_working_subclass="Annexins",
            target_subclass_status="local",
        )
    elif operation == "REFINE_FAMILY":
        changes.update(
            operation=operation,
            previous_working_subclass="Other protein targets",
            previous_status="official",
        )
        row.update(
            target_working_subclass="Other protein targets",
            target_subclass_status="official",
        )
    elif operation == "ANNOTATE_ACTIVITY":
        label = activity = "Transferase"
        changes.update(
            operation=operation,
            previous_class="Enzyme",
            proposed_class="Enzyme",
            previous_subclasses=frozenset({"Hydrolase"}),
            proposed_subclasses=frozenset({"Hydrolase"}),
            previous_working_subclass="Multifunctional",
            previous_status="local",
        )
        row.update(
            effective_class="Enzyme",
            effective_subclasses='["Hydrolase"]',
            target_working_subclass="Multifunctional",
            target_subclass_status="local",
            pref_name="Synthetic enzyme",
        )
        component = json.loads(row["target_components"])
        component.update(
            component_type="PROTEIN",
            relationship="SINGLE PROTEIN",
            target_component_synonyms=[
                {"syn_type": "EC_NUMBER", "component_synonym": code}
                for code in ("2.4.2.10", "4.1.1.23")
            ],
        )
        row["target_components"] = json.dumps(component)
        row["target_ec_numbers"] = "2.4.2.10|4.1.1.23"
        row = prepare_ec_input(row, joined=False)
        row.update(ec_projection(row))
        assert row["ec_assignment_status"] == "multiple_groups"
    req = replace(req, **changes)
    prior = OwnerReview(req, label, "MATCHED_RF112", "fixture", "fixture", activity)
    auth = OwnerAuthorization(
        "synthetic-new-decision", "APPLY", "1" * 64, "2" * 64, "3" * 64, _ROLES
    )
    return prior, auth, row


@pytest.mark.parametrize(
    "operation",
    ["SYNC_WORKING_SUBCLASS", "CORRECT_SUBCLASS", "REFINE_FAMILY", "ANNOTATE_ACTIVITY"],
)
def test_owner_operations_are_sealed_for_each_physical_path_and_fresh_readback(
    policy, review, operation
):
    prior, auth, original = _operation_fixture(review, operation)
    target = prior.request.target_id
    assert project_owner(prior, original, policy, composite=False) is None
    physical = {}
    with _owner_qualification_rows({target: auth}) as scope:
        for composite in (False, True):
            delta = project_owner(prior, original, policy, composite=composite)
            assert delta
            result = {**original, **delta}
            layers = tuple(
                layer
                for layer in BASELINES
                if layer.startswith("composite") == composite
            )
            for layer in layers:
                physical[layer] = result
                assert scope.dispositions[layer][target] == "APPLY"
                assert valid_effective_subclasses(
                    result,
                    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                    owner_layer=layer,
                )
                assert not valid_effective_subclasses(
                    {**result, "decision_status": "unresolved"},
                    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                    owner_layer=layer,
                )
            assert all(
                result[key] == original[key]
                for key in original
                if key.startswith("iuphar_")
                or key.startswith("ec_")
                or key in {"decision_status", "effective_class"}
            )
            if operation == "ANNOTATE_ACTIVITY":
                assert set(delta) == {"target_subclass_evidence"}
                assert (
                    json.loads(delta["target_subclass_evidence"])["owner_admission"][
                        "activity"
                    ]
                    == "Transferase"
                )
            elif operation == "CORRECT_SUBCLASS":
                assert json.loads(result["effective_subclasses"]) == [
                    prior.approved_label
                ]
            else:
                assert (
                    result["effective_subclasses"] == original["effective_subclasses"]
                )
        assert valid_projected_effective_subclasses(
            physical["composite_gold_classification_projection"],
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="composite_gold_classification_projection",
        )
        assert not valid_effective_subclasses(
            physical["target_gold"],
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="composite_gold_classification_projection",
        )
    for layer, stored in physical.items():
        assert not valid_effective_subclasses(
            stored, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION, owner_layer=layer
        )
    # Physical readback gets a fresh independently reconstructed source projection.
    with _owner_qualification_rows({target: auth}):
        for composite in (False, True):
            project_owner(prior, original, policy, composite=composite)
        for layer, stored in physical.items():
            assert valid_effective_subclasses(
                stored,
                projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                owner_layer=layer,
            )


@pytest.mark.parametrize(
    "case",
    [
        "missing_role",
        "identity",
        "stale",
        "parent",
        "multi_ec",
        "wrong_source",
        "hold",
        "reject",
    ],
)
def test_refused_owner_correction_does_not_change_projection(policy, review, case):
    prior, auth, row = _operation_fixture(review, "CORRECT_SUBCLASS")
    if case == "missing_role":
        auth = replace(auth, roles=frozenset({"scientific_reviewer"}))
    elif case == "identity":
        row["taxonomy_id"] = 10090
    elif case == "stale":
        row["target_working_subclass"] = "changed"
    elif case == "parent":
        prior = replace(
            prior, request=replace(prior.request, proposed_class="Receptor")
        )
    elif case == "multi_ec":
        row["ec_assignment_status"] = "multiple_groups"
    elif case == "wrong_source":
        row["target_class_profile_sha256"] = "0" * 64
    else:
        auth = replace(auth, verdict=case.upper())
    before = dict(row)
    with _owner_qualification_rows({prior.request.target_id: auth}) as scope:
        assert not project_owner(prior, row, policy, composite=False)
        assert not scope.sealed
    assert row == before


@pytest.mark.parametrize("joined", [False, True])
def test_actual_adapter_owner_activity_replays_and_validates_before_write(
    policy, review, joined
):
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationInput,
        TargetClassificationResult,
    )
    from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
    from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
        load_candidate_cascade,
    )
    from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile
    from tests.unit.iuphar_target_class.test_enzyme_subclasses import _protein

    profile = load_review_profile()
    cascade = load_candidate_cascade(Path("configs/reference/iuphar"), profile)
    business = _protein(
        "CHEMBL980016", "Q00006", 9016, "Synthetic enzyme", ("1.1.1.34", "7.1.1.1")
    )
    business["target_components"] = json.dumps(business["target_components"][0])
    business["component_accessions"] = json.dumps(business["component_accessions"])
    business["component_descriptions"] = json.dumps(["Synthetic enzyme"])
    if joined:
        business["target_ec_sources_v1"] = {}
    starting = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        joined_ec_sources=joined,
        candidate_cascade=cascade,
    )
    row_id = business["target_id"]
    run_id = "3b7ed7fc-6377-47c3-b266-8e5e13de3f75"
    started = "2026-12-22T00:00:00+00:00"
    base = starting.classify_record(
        business, input_row_id=row_id, run_id=run_id, run_started_at=started
    ).projection
    assert base["ec_assignment_status"] == "multiple_groups"
    assert base["target_working_subclass"] == "Multifunctional"
    initial, _ = review
    req = CandidateCorrection(
        **{f.name: getattr(initial, f.name) for f in fields(CandidateCorrection)}
    )
    labels = frozenset(json.loads(base["effective_subclasses"]))
    req = replace(
        req,
        target_id=row_id,
        entity_id=f"chembl:{row_id}",
        component_id="9016",
        accession="Q00006",
        form_sha256=_sha(business["component_descriptions"].encode()),
        previous_class=base["effective_class"],
        proposed_class=base["effective_class"],
        previous_subclasses=labels,
        proposed_subclasses=labels,
        previous_working_subclass=base["target_working_subclass"],
        previous_status=base["target_subclass_status"],
        previous_decision_status=base["decision_status"],
        iuphar_class=base["iuphar_class"],
        operation="ANNOTATE_ACTIVITY",
        review_status="HOLD",
        independent_conclusion=None,
        approvals=frozenset({"owner"}),
    )
    owner = OwnerReview(
        req,
        "Oxidoreductase",
        "MATCHED_RF112",
        "synthetic",
        "synthetic",
        "Oxidoreductase",
    )
    candidate = replace(
        cascade, reviews={row_id: owner}, composite_reviews={row_id: owner}
    )
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        joined_ec_sources=joined,
        candidate_cascade=candidate,
    )
    auth = OwnerAuthorization(
        "synthetic-activity-review", "APPLY", "1" * 64, "2" * 64, "3" * 64, _ROLES
    )
    item = TargetClassificationInput(row_id, business)
    with _owner_qualification_rows({row_id: auth}):
        result = adapter.classify_record(
            business, input_row_id=row_id, run_id=run_id, run_started_at=started
        )
        assert {key for key in base if base[key] != result.projection[key]} == {
            "target_subclass_evidence"
        }
        adapter.verify_candidate_decision(item, result, run_id, started)
        changed = TargetClassificationResult(
            row_id, {**result.projection, "iuphar_class": "Receptor"}
        )
        with pytest.raises(ValueError, match="invalid candidate target decision"):
            adapter.verify_candidate_decision(item, changed, run_id, started)
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        adapter.verify_candidate_decision(item, result, run_id, started)


def test_unverified_roles_cannot_open_runtime_scope():
    with (
        pytest.raises(ValueError, match="verified independent release"),
        owner_qualification({}),
    ):
        pytest.fail("unchecked authorization opened the writer scope")


def test_no_op_does_not_create_owner_assignment(policy, review):
    prior, auth, row = _operation_fixture(review, "ANNOTATE_ACTIVITY")
    no_op = replace(prior, approved_label="Multifunctional", activity=None)
    auth = replace(auth, verdict="NO_OP_MULTIFUNCTIONAL")
    with _owner_qualification_rows({prior.request.target_id: auth}) as scope:
        assert project_owner(no_op, row, policy, composite=False) is None
        assert not scope.sealed
        assert (
            scope.dispositions["target_silver"][prior.request.target_id]
            == "NO_OP_MULTIFUNCTIONAL"
        )


def test_qualification_cli_keeps_authority_scope_through_execution_and_audit(
    policy, tmp_path, monkeypatch
):
    from datetime import date
    from shutil import copyfile

    from bioetl.domain.normalization.target_owner_projection import _ACTIVE
    from bioetl.interfaces.cli.main import cli
    from scripts.ops import target_classification_migration as runner

    root = tmp_path / "reports/local/synthetic-owner"
    monkeypatch.setattr(runner, "REPO_ROOT", tmp_path)
    (root / "data/output/bronze").mkdir(parents=True)
    configs = root / "configs"
    target = configs / "entities/chembl/target.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        'pipeline:\n  target_classification:\n    mode: enrich\n    table_contract: "4.0.0"\n',
        encoding="utf-8",
    )
    source = configs / "reference/iuphar/candidate-v4"
    source.mkdir(parents=True)
    copyfile(_OWNER, source / _OWNER.name)
    copyfile(_OWNER.parent / "admission-v1.json", source / "admission-v1.json")
    review, gate, selected, _ = _receipt_fixture(policy)
    receipts = root / "owner-review-v2"
    receipts.mkdir()
    (receipts / "independent-review.json").write_bytes(_bytes(review))
    (receipts / "write-admission.json").write_bytes(_bytes(gate))
    pins = (_sha(_bytes(review)), _sha(_bytes(gate)))
    for key in (
        "BIOETL_CONFIGS_ROOT",
        "BIOETL_DATA_DIR",
        "BIOETL_REPORT_ROOT",
        "BIOETL_ARCHIVE_ROOT",
    ):
        monkeypatch.setenv(key, "test-only")

    def execute(*, args, standalone_mode):
        assert not standalone_mode
        assert "--limit" not in args
        scope = _ACTIVE.get()
        assert scope is not None
        assert {
            key
            for key, grant in scope.authorizations.items()
            if grant.verdict == "APPLY"
        } == set(selected.values())
        return 0

    monkeypatch.setattr(cli, "main", execute)
    assert (
        runner._run_subclass_qualification(
            "workflow", root, date(2026, 12, 21), full_cohort=True, owner_pins=pins
        )
        == 0
    )
    assert _ACTIVE.get() is None
    audit = json.loads(
        (root / "owner-admission-audit.json").read_text(encoding="utf-8")
    )
    assert audit["physical_readback"] == "NOT_RUN"
    assert set(audit["dispositions"]) == {"target_silver", "target_gold"}
    assert all(
        len(rows) == 979 and set(rows.values()) == {"NOT_OBSERVED"}
        for rows in audit["dispositions"].values()
    )
    with pytest.raises(ValueError, match="only in isolated Target 4.0.0"):
        runner._owner_qualification_context(root, configs, "3.7.0", pins)
