"""Verify focused CI routing for the RF-115 input manifest builder."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


def test_rf115_builder_selects_only_its_input_checks() -> None:
    report = build_shadow_compare(
        ["src/iuphar_target_class/rf115_inputs.py"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == ["tests/unit/iuphar_target_class/test_rf115_inputs.py"]
    assert report["covers_full_suite"] is False


ROOT = Path(__file__).resolve().parents[5]
TECHNICAL = "tests/unit/iuphar_target_class/test_rf115_technical_14810.py"


@pytest.mark.parametrize("name", ["run.json", "README.md", "eligibility.csv"])
def test_rf115_technical_route(name: str) -> None:
    path = f"reports/evidence/14810/{name}"
    assert (ROOT / path).is_file()
    assert build_shadow_compare([path], repo_root=ROOT)["selected"] == [TECHNICAL]


def test_rf115_reconciliation_keeps_technical_checks_separate() -> None:
    audit = "tests/unit/iuphar_target_class/test_rf115_reconciliation_14811.py"
    for filename in ("passport.json", "README.md"):
        path = f"reports/evidence/14811/{filename}"
        assert (ROOT / path).is_file()
        assert build_shadow_compare([path], repo_root=ROOT)["selected"] == [audit]
        both = build_shadow_compare(
            [path, "reports/evidence/14810/run.json"], repo_root=ROOT
        )
        assert set(both["selected"]) == {TECHNICAL, audit}


def test_heuristic_cascade_routes_to_ledger_tests() -> None:
    paths = [
        "tests/unit/iuphar_target_class/_subclass_cascade_15051.py",
        "reports/evidence/15051/assignments.csv",
        "reports/evidence/15051/regression.csv",
        "reports/evidence/15051/passport.json",
        "reports/evidence/15051/rules.json",
        "reports/evidence/15051/README.md",
    ]
    for path in paths:
        report = build_shadow_compare([path], repo_root=ROOT)
        expected = {"tests/unit/iuphar_target_class/test_subclass_cascade_15051.py"}
        if path.startswith("tests/"):
            expected.add(path)
        assert set(report["selected"]) == expected
        assert not report["covers_full_suite"]


def test_subclass_class_assignment_routes_to_ledger_tests() -> None:
    test_path = "tests/unit/iuphar_target_class/test_subclass_class_15061.py"
    for name in ("assignments.csv", "passport.json", "README.md"):
        path = f"reports/evidence/15061/{name}"
        assert (ROOT / path).is_file()
        report = build_shadow_compare([path], repo_root=ROOT)
        assert set(report["selected"]) == {test_path}
        assert not report["covers_full_suite"]


def test_candidate_15158_route() -> None:
    test_path = "tests/unit/iuphar_target_class/test_owner_rf003_qualification.py"
    for name in (
        "README.md",
        "SHA256SUMS",
        "identity-forms.jsonl",
        "qualification-ledger.jsonl",
    ):
        path = f"reports/evidence/15158/{name}"
        assert (ROOT / path).is_file()
        report = build_shadow_compare([path], repo_root=ROOT)
        assert test_path in report["selected"]
        assert not report["covers_full_suite"]


def test_candidate_15157_route() -> None:
    for path in (
        "reports/evidence/15157/nuclear-review.csv",
        "tests/unit/iuphar_target_class/_nuclear_replay_15157.py",
    ):
        assert (ROOT / path).is_file()
        report = build_shadow_compare([path], repo_root=ROOT)
        assert (
            "tests/unit/iuphar_target_class/test_nuclear_candidate.py"
            in report["selected"]
        )
        assert not report["covers_full_suite"]


def test_candidate_15154_routes() -> None:
    evidence = "reports/evidence/15154/cohort-140.csv"
    requalification = "configs/quality/external-resource-requalification-15154.json"
    physical = "reports/evidence/15154/physical-workflow-1-rf002.json"
    assert (ROOT / physical).is_file()
    report = build_shadow_compare([evidence, requalification, physical], repo_root=ROOT)
    assert (
        "tests/unit/iuphar_target_class/test_curated_candidate.py" in report["selected"]
    )
    assert (
        "tests/architecture/test_external_resource_inventory_catalog.py"
        in report["selected"]
    )
    assert not report["covers_full_suite"]


def test_candidate_15153_routes() -> None:
    paths = [
        "reports/evidence/15153/README.md",
        "reports/evidence/15153/rf004-baseline-audit.csv",
        "reports/evidence/15153/step7-standalone-guarded.csv",
        "src/iuphar_target_class/cascade_catalog.py",
        "src/iuphar_target_class/cascade_fallback.py",
    ]
    for path in paths:
        assert (ROOT / path).is_file()
        report = build_shadow_compare([path], repo_root=ROOT)
        assert (
            "tests/unit/iuphar_target_class/test_cascade_candidate.py"
            in report["selected"]
        )
        assert not report["covers_full_suite"]


@pytest.mark.parametrize(
    "path",
    (
        "configs/quality/external-resource-requalification-15158.json",
        "configs/quality/external-resource-requalification-15158-owner-admission.json",
        "configs/quality/external-resource-requalification-15158-populated-hold-audit.json",
        "configs/quality/external-resource-requalification-15158-rf003-owner-qualification.json",
    ),
)
def test_candidate_15158_requalification_route(path: str) -> None:
    assert (ROOT / path).is_file()
    report = build_shadow_compare([path], repo_root=ROOT)
    assert (
        "tests/architecture/test_external_resource_inventory_catalog.py"
        in report["selected"]
    )
    assert not report["covers_full_suite"]


@pytest.mark.parametrize(
    "path",
    (
        "configs/quality/external-resource-requalification-15159-v40-operational.json",
        "configs/quality/external-resource-requalification-15159-v37-joined-identity.json",
    ),
)
def test_operational_v40_and_joined_identity_requalification_routes(path: str) -> None:
    assert (ROOT / path).is_file()
    report = build_shadow_compare([path], repo_root=ROOT)
    assert {
        "tests/architecture/test_external_resource_inventory_catalog.py",
        "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
    } <= set(report["selected"])
    assert not report["covers_full_suite"]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            [path.replace(".json", "-unreviewed.json")], repo_root=ROOT
        )


@pytest.mark.parametrize(
    "path",
    (
        "src/bioetl/application/composite/helpers/candidate_cascade_features.py",
        "src/bioetl/domain/contracts/gold/composite_target_v120.py",
        "src/bioetl/domain/contracts/gold/composite_target_v200.py",
        "src/bioetl/domain/normalization/target_channel_priority.py",
        "src/bioetl/domain/normalization/target_reviewed_accession_alias.py",
        "src/bioetl/infrastructure/adapters/iuphar/adapter_subclass_fields.py",
        "src/bioetl/infrastructure/adapters/iuphar/channel_priority_projection.py",
        "tests/fixtures/iuphar/target-classification-rf117/channel-priority-four.json",
    ),
)
def test_rf117_channel_priority_route(path: str) -> None:
    assert (ROOT / path).is_file()
    report = build_shadow_compare([path], repo_root=ROOT)
    assert (
        "tests/unit/iuphar_target_class/test_rf117_composite_channel_priority.py"
        in report["selected"]
    )
    assert not report["covers_full_suite"]


def test_rf117_reviewed_alias_routes_relocated_application_proof() -> None:
    path = "src/bioetl/domain/normalization/target_reviewed_accession_alias.py"
    report = build_shadow_compare([path], repo_root=ROOT)
    assert (
        "tests/unit/application/composite/test_target_classification_bundle_13524.py"
        in report["selected"]
    )
    assert not report["covers_full_suite"]


def test_rf117_qualified_cascade_routes() -> None:
    source = "src/bioetl/domain/normalization/target_cascade_validation.py"
    fixture = (
        "tests/fixtures/iuphar/target-classification-rf117/cascade-qualified-two.json"
    )
    assert (ROOT / source).is_file() and (ROOT / fixture).is_file()
    report = build_shadow_compare([source], repo_root=ROOT)
    assert {
        "tests/unit/domain",
        "tests/unit/iuphar_target_class/test_candidate_cascade_runtime.py",
    } <= set(report["selected"])
    assert not report["covers_full_suite"]
    fixture_report = build_shadow_compare([fixture], repo_root=ROOT)
    assert (
        "tests/unit/domain/normalization/test_target_cascade_qualified_scope.py"
        in fixture_report["selected"]
    )
    assert not fixture_report["covers_full_suite"]


def test_rf117_near_name_fixture_refuses_unreviewed_evidence() -> None:
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            [
                "tests/fixtures/iuphar/target-classification-rf117/channel-priority-unreviewed.json"
            ],
            repo_root=ROOT,
        )


def test_candidate_cascade_15153_15156_routes() -> None:
    for path, test in (
        ("reports/evidence/15153/README.md", "test_cascade_candidate.py"),
        ("reports/evidence/15154/cohort-140.csv", "test_curated_candidate.py"),
        ("reports/evidence/15155/step7-1694.csv", "test_candidate_cascade_runtime.py"),
        (
            "reports/evidence/15155/step7-1694.csv",
            "test_chembl_protein_class_15155.py",
        ),
        (
            "reports/evidence/15156/gold-remaining-21.csv",
            "test_candidate_cascade_runtime.py",
        ),
        (
            "src/iuphar_target_class/candidate_protein_class.py",
            "test_candidate_cascade_runtime.py",
        ),
        (
            "src/iuphar_target_class/cascade_fallback.py",
            "test_chembl_protein_class_15155.py",
        ),
        (
            "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade.py",
            "test_chembl_protein_class_15155.py",
        ),
        (
            "src/iuphar_target_class/rf005_admitted_rules.py",
            "test_rf005_terminal_15156.py",
        ),
        (
            "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade_step8.py",
            "test_rf005_terminal_15156.py",
        ),
        (
            "reports/evidence/15230/qualification-receipt.json",
            "test_physical_qualification_15230.py",
        ),
        (
            "tests/unit/iuphar_target_class/_physical_qualification_15230.py",
            "test_physical_qualification_15230.py",
        ),
    ):
        assert (ROOT / path).is_file()
        report = build_shadow_compare([path], repo_root=ROOT)
        assert "tests/unit/iuphar_target_class/" + test in report["selected"]
        assert not report["covers_full_suite"]
    review = "configs/quality/external-resource-requalification-15156.json"
    assert (ROOT / review).is_file()
    review_report = build_shadow_compare([review], repo_root=ROOT)
    assert (
        "tests/architecture/test_external_resource_inventory_catalog.py"
        in review_report["selected"]
    )
    assert not review_report["covers_full_suite"]
