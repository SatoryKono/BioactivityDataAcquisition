"""The projection move retains its runtime, export and acceptance guards."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


def test_iuphar_batch_pipeline_keeps_bounded_owners(tmp_path: Path) -> None:
    owners = [
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        "tests/unit/iuphar_target_class/test_pipeline.py",
        "tests/unit/iuphar_target_class/test_extended_input_isolation.py",
    ]
    matching_owners = [
        "tests/unit/iuphar_target_class/test_gene_name_casefold.py",
        "tests/unit/iuphar_target_class/test_hgnc_name_casefold.py",
    ]
    review_owners = [
        "tests/unit/iuphar_target_class/test_candidate_class_review.py",
        "tests/unit/iuphar_target_class/test_class_review_cohort.py",
    ]
    l2d_owners = [
        "tests/unit/iuphar_target_class/test_l2d_candidate.py",
    ]
    for name in (*owners, *matching_owners, *review_owners, *l2d_owners):
        owner = tmp_path / name
        owner.parent.mkdir(parents=True, exist_ok=True)
        owner.write_text("def test_owner():\n    assert True\n", encoding="utf-8")
    for path in (
        "src/iuphar_target_class/effective_policy.py",
        "src/iuphar_target_class/pipeline.py",
        "src/iuphar_target_class/pipeline_io.py",
        "src/iuphar_target_class/pipeline_acceptance.py",
    ):
        report = build_shadow_compare([path], repo_root=tmp_path)
        expected = (
            owners
            if path.endswith("effective_policy.py")
            else [*owners, *matching_owners]
        )
        if Path(path).name in {"effective_policy.py", "pipeline.py"}:
            expected = [*expected, *review_owners]
        if path.endswith("effective_policy.py"):
            expected = [*expected, *l2d_owners]
        assert set(report["selected"]) == set(expected)
        assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "changed",
    (
        "tests/fixtures/iuphar/target-classification-rf001/manifest.json",
        "tests/fixtures/iuphar/target-classification-rf001/cases.jsonl",
        "tests/unit/iuphar_target_class/class_review_helpers.py",
    ),
)
def test_review_inputs_select_their_consumers(changed: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([changed], repo_root=root)
    assert set(report["selected"]) - {changed} == {
        "tests/unit/iuphar_target_class/test_candidate_class_review.py",
        "tests/unit/iuphar_target_class/test_class_review_cohort.py",
    }
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "tests/fixtures/iuphar/target-classification-rf002/business.jsonl",
        "tests/contract/target_candidate_mutations.py",
        "src/bioetl/domain/normalization/target_subclass_candidate.py",
    ],
)
def test_candidate_inputs_select_both_writers_and_their_reference(path: str) -> None:
    owners = {
        "tests/contract/test_target_candidate_decision.py",
        "tests/contract/test_target_candidate_reference.py",
        "tests/integration/composite/test_target_candidate_post_join.py",
    }
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert owners.issubset(report["selected"])
    assert report["covers_full_suite"] is False


def test_reference_annotations_selects_its_resolution_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/reference_annotations.py"], repo_root=root
    )
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_extended_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_exact_scope_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_target_classification_v33_contract.py",
        "tests/unit/iuphar_target_class/test_pipeline.py",
        "tests/contract/test_iuphar_extended_contracts.py",
    ]
    assert report["covers_full_suite"] is False


def test_projection_move_selects_real_consumers_without_a_kernel_catch_all() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/bioetl_input.py"],
        repo_root=root,
    )
    assert set(report["selected"]) == {
        "tests/unit/iuphar_target_class/test_stage0_v2.py",
        "tests/unit/iuphar_target_class/test_integration_acceptance.py",
        "tests/unit/iuphar_target_class/test_extended_identity_inputs.py",
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        "tests/unit/infrastructure/adapters/iuphar/test_classification_evidence_boundaries.py",
    }
    assert report["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["src/iuphar_target_class/unreviewed_projection.py"], repo_root=root
        )


def test_identifier_normalizer_selects_its_contract_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/identifier_normalization.py"], repo_root=root
    )
    assert set(report["selected"]) == {
        "tests/unit/iuphar_target_class/test_extended_identifier_normalization.py",
        "tests/unit/iuphar_target_class/test_extended_identity_inputs.py",
        "tests/unit/iuphar_target_class/test_gene_name_casefold.py",
        "tests/unit/iuphar_target_class/test_hgnc_name_casefold.py",
    }
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("path", "owners"),
    [
        (
            "configs/contracts/chembl/target.yaml",
            {
                "tests/integration/config/test_contract_registry_active_surface_coverage.py",
                "tests/contract/test_target_ec_axis.py",
                "tests/unit/composition/test_target_classification_runtime.py",
            },
        ),
        (
            "src/iuphar_target_class/ec_reconciliation.py",
            {
                "tests/integration/composite/test_target_ec_axis_readback.py",
                "tests/integration/composite/test_target_classification_post_join.py",
                "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
            },
        ),
    ],
)
def test_published_ec_axis_has_bounded_test_routes(path: str, owners: set[str]) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert set(report["selected"]) == owners
    assert report["covers_full_suite"] is False


def test_pr13902_measured_coverage_has_bounded_owners() -> None:
    """Route source-bound evidence without falling back to the full suite."""
    bounds = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/coverage/pr13902-merge-missing-modules.xml"], repo_root=bounds
    )
    assert (
        "tests/architecture/test_module_coverage_inventory_freshness.py"
        in report["selected"]
    )
    assert report["covers_full_suite"] is False


def test_gpcr_class_evidence_selects_the_receptor_rule_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    changed = [
        "reports/evidence/13923/family-evidence.tsv",
        "reports/evidence/13923/cohort-result.tsv",
        "reports/evidence/13923/qualification.ndjson",
    ]
    report = build_shadow_compare(changed, repo_root=root)
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_receptor_groups.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize("name", ["identity-check.json", "species-review.json"])
def test_species_review_selects_reproducible_build_and_identity_checks(
    name: str,
) -> None:
    root = Path(__file__).resolve().parents[5]
    path = f"tests/fixtures/iuphar/target-classification-rf003/{name}"
    report = build_shadow_compare([path], repo_root=root)
    assert report["covers_full_suite"] is False
    assert {Path(test).name for test in report["selected"]} == {
        "test_species_candidate_build.py",
        "test_species_identity_evidence.py",
        "test_official_species_projection.py",
        "test_gold_family_snapshot_build.py",
    }


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/proteasome_candidates.py",
        "configs/reference/iuphar/v37-offline/evidence.json",
        "configs/reference/iuphar/v37-offline/gold-family-approvals-v3.1.json",
        "configs/reference/iuphar/v37-offline/profile-offline.template.json",
        "configs/reference/iuphar/v37-offline/reviewed-inputs.json",
        "configs/reference/iuphar/v37-offline-005/evidence-005.json",
        "configs/reference/iuphar/v37-offline-005/profile-offline.template.json",
        "configs/reference/iuphar/v37-offline-005/reviewed-inputs.json",
    ],
)
def test_offline_profile_selects_evidence_and_candidate_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert {
        "tests/unit/infrastructure/adapters/iuphar/test_proteasome_candidates.py",
        "tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py",
    }.issubset(report["selected"])
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/subclass_review.py",
        "src/iuphar_target_class/subclass_replay.py",
        "configs/reference/iuphar/v37-subclasses-offline/enzymes.csv",
        "configs/reference/iuphar/v37-subclasses-offline/other-proteins.csv",
        "configs/reference/iuphar/v37-subclasses-offline/proteins.json",
    ],
)
def test_shadow_compare_routes_offline_subclass_review(path: str) -> None:
    """Exercise both readbacks even when only a frozen evidence file changes."""
    selection = build_shadow_compare(
        [path], repo_root=Path(__file__).resolve().parents[5]
    )
    assert {
        "tests/unit/iuphar_target_class/test_subclass_review.py",
        "tests/integration/composite/test_target_ec_axis_readback.py",
        "tests/integration/composite/test_other_protein_group_readback.py",
    }.issubset(selection["selected"])
    assert selection["covers_full_suite"] is False
