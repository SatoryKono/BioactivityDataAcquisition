"""Contracts for the standalone stereochemistry acceptance matrix."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.architecture
_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW = _ROOT / ".github/workflows/stereochemistry-matrix.yml"


def test_matrix_covers_base_and_both_chemistry_runners() -> None:
    workflow = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["stereochemistry"]
    legs = job["strategy"]["matrix"]["include"]
    assert [(leg["name"], leg["os"], leg["expect_rdkit"]) for leg in legs] == [
        ("base-no-rdkit", "ubuntu-latest", "false"),
        ("chemistry-linux", "ubuntu-latest", "true"),
        ("chemistry-windows", "windows-latest", "true"),
    ]
    assert "chemistry" not in legs[0]["extras"].split()
    assert all("chemistry" in leg["extras"].split() for leg in legs[1:])
    assert legs[1]["coverage"] == legs[2]["coverage"]
    for leg in legs:
        assert all((_ROOT / path).is_file() for path in leg["coverage"].split())
    assert (
        "src/bioetl/application/observability/stereochemistry_telemetry.py"
        in legs[0]["coverage"].split()
    )
    assert (
        "src/bioetl/infrastructure/adapters/stereochemistry.py"
        in legs[1]["coverage"].split()
    )


def test_matrix_checks_actual_delta_rollback_and_requires_benchmark_approval() -> None:
    workflow = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    paths = workflow["env"]["STEREO_TESTS"].split()
    assert {
        "tests/integration/infrastructure/storage/test_stereochemistry_delta_migration.py",
        "tests/integration/pipelines/test_compound_stereochemistry_wiring.py",
        "tests/unit/infrastructure/adapters/test_stereochemistry_properties.py",
    }.issubset(paths)
    assert all((_ROOT / path).is_file() for path in paths)
    steps = workflow["jobs"]["stereochemistry"]["steps"]
    assert steps[0]["if"] == "runner.os == 'Windows'"
    assert steps[0]["run"] == "git config --global core.longpaths true"
    assert steps[1]["name"] == "Checkout"
    assert "github.event.pull_request.head.sha" in steps[1]["with"]["ref"]
    commands = "\\n".join(step.get("run", "") for step in steps)
    for required in (
        "ruff check src tests scripts",
        "mypy src/bioetl",
        "lint-imports",
        "--cov=src/bioetl",
        "--cov-branch",
        "--fail-under=85",
        "--import-mode=importlib",
    ):
        assert required in commands
    assert not any(step.get("continue-on-error", False) for step in steps)
    benchmark = next(
        step for step in steps if step["name"] == "Explicit performance gate"
    )
    assert "workflow_dispatch" in benchmark["if"]
    assert "inputs.run_benchmark" in benchmark["if"]
    assert '--approval-reference "$APPROVAL_REFERENCE"' in benchmark["run"]


def test_stereochemistry_inputs_select_their_contracts() -> None:
    paths = [
        ".github/workflows/stereochemistry-matrix.yml",
        "docs/05-operations/runbooks/stereochemistry-release.md",
        "tests/benchmarks/fixtures/README.md",
        "tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json",
    ]
    result = build_shadow_compare(paths, repo_root=_ROOT)
    assert result["covers_full_suite"] is False
    assert {
        "tests/architecture/test_stereochemistry_acceptance_workflow.py",
        "tests/benchmarks/test_stereochemistry_benchmark.py",
    }.issubset(result["selected"])
