"""Synthetic-only owner operation qualification, receipt and readback guards."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import fields, replace
from pathlib import Path
from zipfile import ZipFile, ZipInfo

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
from bioetl.domain.normalization.target_owner_review_authority import (
    OwnerReviewArtifacts,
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


def _formal_artifacts(*, role="independent_reviewer", csv_log=False):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            ZipInfo("blank-review-card.csv"), "card_id,review\nsynthetic-card,\n"
        )
    blinded = buffer.getvalue()
    result = b"Test-only formal human adjudication fixture; not scientific evidence."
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
    if csv_log:
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, fieldnames=list(record))
        writer.writeheader()
        writer.writerow(record)
        access_log = text.getvalue().encode()
    else:
        access_log = _bytes({"records": [record]})
    pins = {
        "blinded_archive_sha256": _sha(blinded),
        "signed_result_sha256": _sha(result),
        "access_log_sha256": _sha(access_log),
    }
    authority = {
        "schema": "bioetl_owner_review_authority_v1",
        "status": "VERIFIED",
        "reviewer_kind": "human-formal-independent",
        "independence_verified": True,
        "result_frozen_before_reconciliation": True,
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
        "signed_at": authority["signed_at"],
        "signed_reference": authority["signed_reference"],
    }
    return OwnerReviewArtifacts(blinded, result, access_log, raw), fields


def _receipt_fixture(policy):
    frozen = owner_reviews(_OWNER.read_bytes(), policy, layer="target_gold")
    selected = {}
    for target, entry in frozen.items():
        if entry.identity_status != "MATCHED_RF112" or (
            entry.request.operation == "ANNOTATE_ACTIVITY" and entry.activity is None
        ):
            continue
        selected.setdefault(entry.request.operation, target)
    artifacts, formal_fields = _formal_artifacts()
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
        _verify(policy, receipt, gate, artifacts)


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
    review, gate, selected, _, artifacts = _receipt_fixture(policy)
    receipts = root / "owner-review-v2"
    receipts.mkdir()
    (receipts / "independent-review.json").write_bytes(_bytes(review))
    (receipts / "write-admission.json").write_bytes(_bytes(gate))
    (receipts / "blinded-intake.zip").write_bytes(artifacts.blinded_archive)
    (receipts / "signed-result.bin").write_bytes(artifacts.signed_result)
    (receipts / "access-log.bin").write_bytes(artifacts.access_log)
    (receipts / "authority-evidence.json").write_bytes(artifacts.authority_evidence)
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
    review, gate, _, _, _ = _receipt_fixture(policy)
    # Even matching artifact hashes and a newly labelled formal envelope are insufficient.
    artifacts, fields = _formal_artifacts(role="preliminary_ai")
    review.update(fields)
    _repin_gate(review, gate)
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
    review, gate, selected, _, _ = _receipt_fixture(policy)
    artifacts, fields = _formal_artifacts(csv_log=True)
    review.update(fields)
    _repin_gate(review, gate)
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
