"""Taxonomy audit paths keep the #14686 contract as their owner."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

TAXONOMY_AUDIT_OWNER = "tests/contract/test_taxonomy_family_audit.py"


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/taxonomy_audit.py",
        "scripts/iuphar/generate_taxonomy_audit.py",
        "reports/quality/taxonomy_family_audit.csv",
        "reports/quality/taxonomy_family_audit_summary.json",
        "reports/quality/taxonomy_family_exposure.csv",
    ],
)
def test_taxonomy_audit_paths_select_contract_owner(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["selected"] == [TAXONOMY_AUDIT_OWNER]
    assert report["covers_full_suite"] is False


def test_taxonomy_identity_evidence_selects_both_contracts() -> None:
    root = Path(__file__).resolve().parents[5]
    paths = sorted(
        p.relative_to(root).as_posix()
        for p in (root / "reports/evidence/14849").glob("*")
        if p.is_file()
    )
    assert paths
    for path in paths:
        report = build_shadow_compare([path], repo_root=root)
        assert set(report["selected"]) == {
            TAXONOMY_AUDIT_OWNER,
            "tests/contract/test_taxonomy_node_identity_schema.py",
        }
        assert report["covers_full_suite"] is False


@pytest.mark.parametrize("number", [14850, 14851])
def test_node_registry_and_history_route_to_stability_contract(number: int) -> None:
    root = Path(__file__).resolve().parents[5]
    paths = sorted(
        file.relative_to(root).as_posix()
        for file in (root / "reports/evidence" / str(number)).iterdir()
        if file.is_file()
    )
    assert paths
    for path in paths:
        report = build_shadow_compare([path], repo_root=root)
        assert set(report["selected"]) == {
            TAXONOMY_AUDIT_OWNER,
            "tests/contract/test_taxonomy_node_identity_schema.py",
            "tests/contract/test_taxonomy_node_stability.py",
        }
        assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/protein_family_axis.py",
        "reports/evidence/14852/family-memberships.json",
        "reports/evidence/14852/README.md",
    ],
)
def test_protein_family_reader_and_evidence_select_the_same_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["selected"] == ["tests/contract/test_protein_family_axis.py"]
    assert report["covers_full_suite"] is False


def test_component_role_evidence_requires_review_and_graph_checks() -> None:
    root = Path(__file__).resolve().parents[5]
    for file in ("batch-01.csv", "batch-12.csv", "manifest.json", "README.md"):
        path = f"reports/evidence/14830/{file}"
        assert (root / path).is_file()
        report = build_shadow_compare([path], repo_root=root)
        assert set(report["selected"]) == {
            TAXONOMY_AUDIT_OWNER,
            "tests/contract/test_taxonomy_node_identity_schema.py",
            "tests/contract/test_taxonomy_node_stability.py",
            "tests/contract/test_taxonomy_component_role_review.py",
        }
        assert report["covers_full_suite"] is False


def test_activity_cohort_evidence_runs_its_contract() -> None:
    root = Path(__file__).resolve().parents[5]
    for name in ("batch-07.csv", "history.csv", "observations.csv", "manifest.json"):
        path = f"reports/evidence/14827/{name}"
        assert (root / path).is_file()
        report = build_shadow_compare([path], repo_root=root)
        assert sorted(report["selected"]) == [
            "tests/contract/test_enzyme_activity_cohort.py",
            "tests/integration/composite/test_enzyme_activity_readback.py",
        ]
        assert report["covers_full_suite"] is False


def test_molecular_function_route() -> None:
    root = Path(__file__).resolve().parents[5]
    files = [
        root / "src/iuphar_target_class/molecular_function.py",
        *(root / "reports/evidence/14853").iterdir(),
    ]
    assert len(files) >= 3
    for path in files:
        report = build_shadow_compare(
            [path.relative_to(root).as_posix()], repo_root=root
        )
        assert report["selected"] == ["tests/contract/test_molecular_function_axis.py"]
        assert report["covers_full_suite"] is False


def test_protein_activity_route() -> None:
    root = Path(__file__).resolve().parents[5]
    files = [
        root / "src/iuphar_target_class/protein_activity.py",
        *(root / "reports/evidence/14854").iterdir(),
    ]
    assert len(files) >= 3
    for path in files:
        report = build_shadow_compare(
            [path.relative_to(root).as_posix()], repo_root=root
        )
        expected = {"tests/contract/test_protein_activity_axis.py"}
        if path.parent.name == "14854":
            expected.add("tests/integration/composite/test_enzyme_activity_readback.py")
        assert set(report["selected"]) == expected
        assert report["covers_full_suite"] is False
