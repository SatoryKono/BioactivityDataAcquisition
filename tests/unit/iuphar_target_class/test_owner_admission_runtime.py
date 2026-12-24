"""Synthetic-only owner operation qualification through runtime and readback guards."""

from __future__ import annotations

import json
from dataclasses import fields, replace
from pathlib import Path

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_policy import BASELINES
from bioetl.domain.normalization.target_classification_correction import (
    CandidateCorrection,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CorrectionRequest,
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
from bioetl.domain.normalization.target_owner_operation import (
    _admitted_correction,
    authorize_layer,
    operation_changes,
)
from bioetl.domain.normalization.target_owner_projection import project_owner
from bioetl.domain.normalization.target_owner_qualification import (
    OwnerAuthorization,
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_review import OwnerReview
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    prepare_ec_input,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
    owner_qualification,
)
from tests.unit.iuphar_target_class._owner_signed_review_fixtures import (
    _OWNER,
    _ROLES,
    _bytes,
    _receipt_fixture,
    _sha,
)
from tests.unit.iuphar_target_class.test_target_candidate_policy import (
    policy as policy,
    review as review,
)

pytestmark = pytest.mark.unit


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
        "synthetic-new-decision",
        "APPLY",
        "1" * 64,
        "2" * 64,
        "3" * 64,
        _ROLES,
        reason="Synthetic signed supporting scope",
        reason_source_field="scope_reason",
    )
    return prior, auth, row


@pytest.mark.parametrize(
    ("operation", "changes", "reason"),
    (
        (
            "CORRECT_SUBCLASS",
            {"proposed_subclasses": frozenset({"Annexins", "other"})},
            "exact singleton",
        ),
        ("REFINE_FAMILY", {"previous_status": "local"}, "prior broad scalar"),
        (
            "ANNOTATE_ACTIVITY",
            {"previous_working_subclass": "Hydrolase"},
            "verified multifunctional form",
        ),
        (
            "SYNC_WORKING_SUBCLASS",
            {"proposed_class": "Transporter"},
            "parent or vocabulary",
        ),
        ("SYNC_WORKING_SUBCLASS", {"operation": "CORRECT_PARENT"}, "Unsupported"),
    ),
)
def test_owner_operation_refuses_incompatible_projection(
    policy, review, operation, changes, reason
):
    prior, _, row = _operation_fixture(review, operation)
    invalid = replace(prior, request=replace(prior.request, **changes))
    with pytest.raises(ValueError, match=reason):
        operation_changes(invalid, row, policy)


def test_owner_operation_preserves_only_compatible_transporter_subgroup(policy, review):
    prior, _, row = _operation_fixture(review, "SYNC_WORKING_SUBCLASS")
    req = replace(
        prior.request,
        previous_class="Transporter",
        proposed_class="Transporter",
        previous_subclasses=frozenset({"SLC"}),
        proposed_subclasses=frozenset({"SLC"}),
        approved_label="SLC",
        proposed_working_subclass="SLC",
    )
    prior = replace(prior, request=req, approved_label="SLC")
    row.update(
        effective_class="Transporter",
        target_subgroup="SLC9",
        iuphar_family_paths='[{"family_id":"181"}]',
    )
    assert operation_changes(prior, row, policy)["target_subgroup"] == "SLC9"
    row["target_subgroup"] = "SLC18"
    assert operation_changes(prior, row, policy)["target_subgroup"] is None


def test_owner_layer_rejects_request_without_candidate_binding(policy, review):
    prior, authority, row = _operation_fixture(review, "SYNC_WORKING_SUBCLASS")
    generic = CorrectionRequest(
        **{
            field.name: getattr(prior.request, field.name)
            for field in fields(CorrectionRequest)
        }
    )
    malformed = replace(prior, request=generic)
    with pytest.raises(ValueError, match="retain the candidate correction type"):
        authorize_layer(malformed, authority, row, policy, "target_gold")


@pytest.mark.parametrize(
    "operation",
    ["SYNC_WORKING_SUBCLASS", "CORRECT_SUBCLASS", "REFINE_FAMILY", "ANNOTATE_ACTIVITY"],
)
@pytest.mark.parametrize("layer", tuple(BASELINES))
def test_admitted_correction_retains_prior_type_and_all_bindings(
    review, operation, layer
):
    prior, authority, _ = _operation_fixture(review, operation)
    request = replace(
        prior.request,
        known_decision_ids=frozenset({"synthetic-existing"}),
        supersession_edges={"synthetic-existing": None},
        category="synthetic-category",
    )
    expected = replace(
        request,
        decision_id=authority.decision_id,
        snapshot_version=f"{BASELINES[layer]}:0",
        supersedes=request.decision_id,
        independent_conclusion="APPROVED",
        approvals=authority.roles,
        review_status="APPLY",
        known_decision_ids=request.known_decision_ids | {request.decision_id},
    )
    admitted = _admitted_correction(request, authority, layer)
    assert type(admitted) is type(request)
    assert admitted == expected


@pytest.mark.parametrize(
    "operation",
    ["SYNC_WORKING_SUBCLASS", "CORRECT_SUBCLASS", "REFINE_FAMILY"],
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
                assert scope.dispositions[layer][target]["disposition"] == "APPLY"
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
            if operation == "CORRECT_SUBCLASS":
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
        auth = replace(
            auth,
            verdict=case.upper(),
            formal_verdict=case.upper(),
            reason="Synthetic signed refusal rationale",
            reason_source_field="counterevidence"
            if case == "reject"
            else "abstention_reason",
        )
    before = dict(row)
    with _owner_qualification_rows({prior.request.target_id: auth}) as scope:
        changes = project_owner(prior, row, policy, composite=False)
        assert not changes
        assert not scope.sealed
        if case in {"hold", "reject"}:
            record = scope.dispositions["target_silver"][prior.request.target_id]
            assert record["formal_verdict"] == case.upper()
            assert record["formal_reason"] == auth.reason
            assert record["disposition"] == "CONFLICT_HOLD"
            assert record["blocked_evidence"] == [prior.request.evidence_hash]
    assert row == before


@pytest.mark.parametrize("disposition", ["APPLY", "HOLD", "REJECT"])
@pytest.mark.parametrize("joined", [False, True])
def test_actual_adapter_owner_activity_replays_and_validates_before_write(
    policy, review, joined, disposition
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
        "synthetic-activity-review",
        disposition,
        "1" * 64,
        "2" * 64,
        "3" * 64,
        _ROLES,
        formal_verdict="APPROVED" if disposition == "APPLY" else disposition,
        reason="Synthetic signed activity rationale",
        reason_source_field="scope_reason",
    )
    item = TargetClassificationInput(row_id, business)
    # No formal packet is active. The ordinary Multifunctional assignment stays
    # valid and gets only the historical evidence-only refusal marker.
    unadmitted = adapter.classify_record(
        business, input_row_id=row_id, run_id=run_id, run_started_at=started
    )
    assert {key for key in base if base[key] != unadmitted.projection[key]} == {
        "target_subclass_evidence"
    }
    unadmitted_evidence = json.loads(unadmitted.projection["target_subclass_evidence"])
    assert unadmitted_evidence.pop("owner_review_hold") == owner.existing_hold_audit()
    assert unadmitted_evidence == json.loads(base["target_subclass_evidence"])
    assert valid_effective_subclasses(
        {**business, **unadmitted.projection, "entity_id": f"chembl:{row_id}"},
        projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
    )
    adapter.verify_candidate_decision(item, unadmitted, run_id, started)
    fabricated = {
        **unadmitted_evidence,
        "owner_review_hold": {**owner.existing_hold_audit(), "reason": "fabricated"},
    }
    changed = TargetClassificationResult(
        row_id,
        {
            **unadmitted.projection,
            "target_subclass_evidence": serialize_json_canonical(fabricated),
        },
    )
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        adapter.verify_candidate_decision(item, changed, run_id, started)
    with _owner_qualification_rows({row_id: auth}):
        result = adapter.classify_record(
            business, input_row_id=row_id, run_id=run_id, run_started_at=started
        )
        assert {key for key in base if base[key] != result.projection[key]} == {
            "target_subclass_evidence"
        }
        adapter.verify_candidate_decision(item, result, run_id, started)
        physical = {**business, **result.projection, "entity_id": f"chembl:{row_id}"}
        for layer in BASELINES:
            if layer.startswith("composite") == joined:
                assert valid_effective_subclasses(
                    physical,
                    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                    owner_layer=layer,
                )
        marker = (
            "owner_admission" if disposition == "APPLY" else "owner_review_disposition"
        )
        evidence = json.loads(result.projection["target_subclass_evidence"])[marker]
        assert evidence["prior_subclass_evidence"] == base["target_subclass_evidence"]
        if disposition != "APPLY":
            assert (
                evidence["decision_id"] == auth.decision_id
                and evidence["disposition"] == disposition
            )
            assert evidence["formal_reason"] == auth.reason and evidence[
                "blocked_evidence"
            ] == [req.evidence_hash]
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
        assert project_owner(no_op, row, policy, composite=False) == {}
        assert not scope.sealed
        assert (
            scope.dispositions["target_silver"][prior.request.target_id]["disposition"]
            == "NO_OP_MULTIFUNCTIONAL"
        )


def test_qualification_cli_keeps_authority_scope_through_execution_and_audit(
    policy, tmp_path, monkeypatch
):
    from datetime import date
    from shutil import copyfile

    from bioetl.domain.normalization.target_owner_qualification import _ACTIVE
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
    (receipts / "signed-result.csv").write_bytes(artifacts.signed_result)
    (receipts / "signed-statement.bin").write_bytes(artifacts.signed_statement)
    (receipts / "private-case-map.json").write_bytes(artifacts.case_map)
    (receipts / "access-log.bin").write_bytes(artifacts.access_log)
    (receipts / "authority-evidence.json").write_bytes(artifacts.authority_evidence)
    pins = (_sha(_bytes(review)), _sha(_bytes(gate)))
    with pytest.raises(ValueError, match="review SHA-256"):
        runner._owner_qualification_context(root, configs, "4.0.0", ("0" * 64, pins[1]))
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
        len(rows) == 979
        and {item["disposition"] for item in rows.values()} == {"NOT_OBSERVED"}
        for rows in audit["dispositions"].values()
    )
    with pytest.raises(ValueError, match="only in isolated Target 4.0.0"):
        runner._owner_qualification_context(root, configs, "3.7.0", pins)


@pytest.mark.parametrize("marker", ["owner_review_disposition", "owner_admission"])
def test_forged_unchanged_owner_seal_never_bypasses_invalid_base_assignment(
    policy, review, marker
):
    prior, auth, row = _operation_fixture(review, "ANNOTATE_ACTIVITY")
    if marker == "owner_admission":
        # Signed historical arrays may differ from the V4 rewrite; an unverified
        # EC mixture still cannot be sealed through an activity annotation.
        row["ec_assignment_status"] = "single_group"
    original = row["target_subclass_evidence"]
    evidence = json.loads(original)
    evidence[marker] = {
        "operation": "ANNOTATE_ACTIVITY",
        "prior_subclass_evidence": original,
    }
    forged = {
        **row,
        "target_subclass_evidence": json.dumps(
            evidence, sort_keys=True, separators=(",", ":")
        ),
    }
    with _owner_qualification_rows({prior.request.target_id: auth}) as scope:
        scope.seal(("target_silver", "target_gold"), prior.request.target_id, forged)
        assert not valid_effective_subclasses(
            forged,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="target_silver",
        )


def test_invalid_base_activity_is_held_without_sealing_prior_incompatibility(
    policy, review
):
    prior, auth, row = _operation_fixture(review, "ANNOTATE_ACTIVITY")
    row["ec_assignment_status"] = "single_group"
    with _owner_qualification_rows({prior.request.target_id: auth}) as scope:
        assert project_owner(prior, row, policy, composite=False) == {}
        assert not scope.sealed
        assert (
            scope.dispositions["target_silver"][prior.request.target_id]["disposition"]
            == "CONFLICT_HOLD"
        )


def test_blind_archive_extraction_rejects_duplicate_member_and_extra_attachment(policy):
    import io
    from zipfile import ZipFile

    from scripts.ops.target_classification_migration import _owner_blinded_cards

    _, _, _, _, artifacts = _receipt_fixture(policy)
    assert (
        _owner_blinded_cards(artifacts.blinded_archive) == artifacts.blinded_cards_csv
    )
    for duplicate in (False, True):
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("blind-review-v4.csv", b"synthetic")
            archive.writestr("review-protocol-v4.md", b"synthetic")
            if duplicate:
                with pytest.warns(UserWarning, match="Duplicate name"):
                    archive.writestr("blind-review-v4.csv", b"substituted")
            else:
                archive.writestr("unexpected.txt", b"substituted")
        with pytest.raises(ValueError, match="Unexpected blinded reviewer ZIP members"):
            _owner_blinded_cards(buffer.getvalue())
