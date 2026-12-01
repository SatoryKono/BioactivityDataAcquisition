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
