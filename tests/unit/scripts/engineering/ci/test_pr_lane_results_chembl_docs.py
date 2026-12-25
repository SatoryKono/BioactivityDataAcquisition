"""Provider reference changes keep their documentation and Molecule contracts."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "docs/04-reference/providers/chembl/molecule.md",
        "docs/05-operations/runbooks/molecule-phase-recovery.md",
    ],
)
def test_chembl_molecule_reference_selects_owned_contracts(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["activation"] == "not_applied"
    assert report["covers_full_suite"] is False
    assert {
        "tests/architecture/test_documentation_sync.py",
        "tests/architecture/test_documentation_cleanup_inventory.py",
        "tests/e2e/test_chembl_molecule_e2e.py",
        "tests/e2e/test_chembl_molecule_cached_e2e.py",
    } <= set(report["selected"])


@pytest.mark.parametrize(
    "path",
    [
        "docs/04-reference/providers/unknown/unknown.md",
        "docs/05-operations/runbooks/unknown-recovery.md",
    ],
)
def test_unknown_provider_reference_still_fails_closed(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([path], repo_root=root)


@pytest.mark.parametrize(
    ("path", "owners"),
    [
        (
            "docs/04-reference/contracts/README.md",
            {"tests/architecture/test_documentation_cleanup_inventory.py"},
        ),
        (
            "docs/04-reference/contracts/gold/errata/chembl_target_v3.1.json",
            {
                "tests/unit/repo_backed/contracts/test_generate_schema_artifacts.py",
                "tests/unit/scripts/test_generate_contracts.py",
            },
        ),
    ],
)
def test_target_contract_docs_keep_explicit_owners(path: str, owners: set[str]) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["covers_full_suite"] is False
    assert {
        "tests/integration/config/test_contract_registry_active_surface_coverage.py",
        *owners,
    } <= set(report["selected"])


def test_target_protein_classification_spec_selects_receipt_binding_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/04-reference/pipelines/chembl/11-target-protein-classification-spec.md"],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert {
        "tests/unit/composition/providers/test_chembl_target_protein_classification_data_source.py",
        "tests/unit/composition/providers/test_registration_data_sources.py",
        "tests/architecture/test_documentation_cleanup_inventory.py",
    } <= set(report["selected"])


def test_target_recovery_coverage_report_selects_owned_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/evidence/14018/coverage.md"], repo_root=root
    )
    assert report["covers_full_suite"] is False
    assert {
        "tests/architecture/test_documentation_cleanup_inventory.py",
        "tests/unit/infrastructure/storage/test_target_migration_journal_io.py",
        "tests/unit/infrastructure/storage/test_composite_target_pair_recovery.py",
    } <= set(report["selected"])
