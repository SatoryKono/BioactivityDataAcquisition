"""RF-008 qualification keeps an exact impact-selection route."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

_OWNER = "tests/unit/iuphar_target_class/test_rf008_qualification.py"


def test_rf008_qualification_selects_its_owner() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "src/iuphar_target_class/rf008_qualification.py",
            "data/iuphar_target_class/acceptance/rf008/profile.json",
        ],
        repo_root=root,
    )
    assert _OWNER in report["selected"]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "src/iuphar_target_class/extended_qualification.py",
            "tests/unit/iuphar_target_class/test_extended_qualification.py",
        ),
        (
            "src/iuphar_target_class/extended_qualification.py",
            "tests/unit/scripts/qa/test_iuphar_target_acceptance_cli.py",
        ),
        (
            "src/iuphar_target_class/models.py",
            "tests/unit/iuphar_target_class/test_extended_model_contract.py",
        ),
        (
            "src/iuphar_target_class/identifier_roles.py",
            "tests/unit/iuphar_target_class/test_identifier_roles_extended.py",
        ),
        (
            "src/iuphar_target_class/matching.py",
            "tests/unit/iuphar_target_class/test_matching.py",
        ),
        (
            "configs/contracts/composite/target.yaml",
            "tests/integration/composite/test_target_classification_post_join.py",
        ),
        (
            "configs/reference/iuphar/extended-v1/profile.json",
            "tests/unit/iuphar_target_class/test_pipeline.py",
        ),
        (
            "configs/reference/iuphar/extended-v1/profile.json",
            "tests/unit/iuphar_target_class/test_pipeline_v33.py",
        ),
        (
            "src/iuphar_target_class/pipeline.py",
            "tests/unit/iuphar_target_class/test_pipeline_v33.py",
        ),
        (
            "configs/reference/iuphar/extended-v1/ex011-eight-seeds-reviewed.json",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_eight_seeds_reviewed.py",
        ),
        (
            "tests/fixtures/iuphar/ex011/source-metadata.json",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_eight_seeds_reviewed.py",
        ),
        (
            "tests/fixtures/iuphar/ex011/chembl-targets.json.gz",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_eight_seeds_reviewed.py",
        ),
        (
            "tests/fixtures/iuphar/ex011/uniprot-reviewed.json.gz",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_eight_seeds_reviewed.py",
        ),
        (
            "tests/fixtures/iuphar/ex011/source-metadata.json",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_source_pool.py",
        ),
        (
            "tests/fixtures/iuphar/ex011/uniprot-human-reviewed.tsv.gz",
            "tests/unit/infrastructure/adapters/iuphar/test_ex011_source_pool.py",
        ),
        (
            "tests/unit/iuphar_target_class/test_extended_model_contract.py",
            "tests/unit/iuphar_target_class/test_extended_model_contract.py",
        ),
    ],
)
def test_extended_paths_select_executable_owners(path: str, expected: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert expected in report["selected"]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/reference_annotations.py",
        "src/iuphar_target_class/reference_catalog.py",
    ],
)
def test_reference_changes_select_extended_contract_checks(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/contract/test_iuphar_extended_contracts.py" in report["selected"]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "tests/fixtures/golden/gold/iuphar_self_reviewed_membership_v1.json",
        "tests/fixtures/golden/gold/iuphar_self_reviewed_lanosterol_v1.json",
        "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv",
        "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv",
        "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv",
        "configs/reference/iuphar/extended-v1/reviewed-inputs.json",
        "configs/reference/iuphar/extended-v1/ex012-uniprot-2026-04.tsv",
        "src/bioetl/infrastructure/adapters/iuphar/supplemental_csv.py",
    ],
)
def test_self_reviewed_fixture_inputs_select_contract_checks(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/contract/test_iuphar_extended_contracts.py" in report["selected"]


@pytest.mark.parametrize(
    "path",
    [
        "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv",
        "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv",
        "configs/reference/iuphar/extended-v1/reviewed-inputs.json",
        "src/bioetl/infrastructure/adapters/iuphar/supplemental_csv.py",
    ],
)
def test_calm_reference_inputs_select_catalog_checks(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/unit/iuphar_target_class/test_reference_catalog_contract.py"
        in report["selected"]
    )
    assert report["covers_full_suite"] is False


def test_execution_evidence_selects_contract_checks() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/01-requirements/traceability/iuphar-ex012-execution-evidence.md"],
        repo_root=root,
    )
    assert {
        "tests/contract/test_iuphar_extended_contracts.py",
        "tests/contract/test_gold_schema_snapshot_registry.py",
        "tests/integration/config/test_contract_registry_active_surface_coverage.py",
        "tests/integration/composite/test_target_versioned_gold_bootstrap.py",
        "tests/architecture/test_gold_strict_validation_policy.py",
        "tests/unit/iuphar_target_class/test_extended_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_reference_catalog_contract.py",
    } <= set(report["selected"])


@pytest.mark.parametrize(
    "path",
    [
        "docs/04-reference/contracts/gold/chembl_target_v3.3.json",
        "docs/04-reference/contracts/gold/composite_target_v1.2.json",
        "tests/fixtures/golden/gold/iuphar_extended_contracts_v1.json",
        "tests/contract/_gold_schema_snapshot_registry.py",
        "src/bioetl/domain/contracts/gold/composite_bioassay.py",
        "src/bioetl/domain/contracts/gold/composite_target_v120.py",
        "src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "src/bioetl/domain/contracts/gold/chembl_target_classification.py",
        "src/bioetl/domain/config/target_classification.py",
    ],
)
def test_extended_gold_paths_select_contract_checks(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert {
        "tests/contract/test_gold_schema_snapshot_registry.py",
        "tests/contract/test_iuphar_extended_contracts.py",
        "tests/integration/config/test_contract_registry_active_surface_coverage.py",
        "tests/integration/composite/test_target_versioned_gold_bootstrap.py",
    } <= set(report["selected"])


def test_registry_changes_select_versioned_contract_tuple_checks() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["configs/base/contract_registry.yaml"], repo_root=root
    )
    assert (
        "tests/integration/config/test_contract_registry_active_surface_coverage.py"
        in report["selected"]
    )
    assert (
        "tests/integration/composite/test_target_versioned_gold_bootstrap.py"
        in report["selected"]
    )


def test_composite_target_config_selects_versioned_gold_bootstrap() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(["configs/composites/target.yaml"], repo_root=root)
    assert {
        "tests/unit/infrastructure/schemas/test_composite_config_schema.py",
        "tests/integration/composite/test_target_versioned_gold_bootstrap.py",
    } <= set(report["selected"])
