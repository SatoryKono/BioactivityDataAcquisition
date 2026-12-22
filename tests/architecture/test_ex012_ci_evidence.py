"""EX-012 evidence is required only for relevant changed inputs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
import shutil

import pytest
import yaml

pytestmark = pytest.mark.architecture
ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/pr-required.yml"
SCOPE = "needs.classify-changes.outputs['ex012-impact'] == 'required'"


def _bash() -> str:
    """Execute the Actions shell on the same host as the temporary Git repo."""
    if os.name == "nt":
        git = shutil.which("git")
        git_bash = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
        assert git_bash is not None and git_bash.is_file(), "Git Bash is required"
        return str(git_bash)
    return "bash"


def _jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def test_ex012_job_executes_actual_pytest_on_exact_head() -> None:
    jobs = _jobs()
    job = jobs["ex012-evidence"]
    assert job["if"] == SCOPE
    assert job["needs"] == "classify-changes"
    checkout = job["steps"][0]
    assert (
        checkout["with"]["ref"]
        == "${{ github.event.pull_request.head.sha || github.sha }}"
    )
    assert checkout["with"]["persist-credentials"] is False
    steps = {step.get("id"): step for step in job["steps"] if step.get("id")}
    assert (
        steps["bind-head"]["env"]["CLASSIFIED_HEAD"]
        == "${{ needs.classify-changes.outputs.head_sha }}"
    )
    assert "pytest " in steps["ex012-pytest"]["run"]
    assert "--junitxml=reports/quality/ex012-junit.xml" in steps["ex012-pytest"]["run"]
    assert "-p scripts.engineering.ci.ex012_evidence" in steps["ex012-pytest"]["run"]
    assert "always()" in steps["ex012-matrix"]["if"]
    assert "ex012_evidence verify" in steps["ex012-matrix"]["run"]
    assert "generate-contracts --check" in steps["ex012-generation"]["run"]
    assert steps["ex012-matrix"]["env"]["GENERATION_OUTCOME"] == (
        "${{ steps.ex012-generation.outcome }}"
    )
    assert steps["ex012-matrix"]["env"]["CHECKOUT_OUTCOME"] == (
        "${{ steps.ex012-checkout.outcome }}"
    )
    assert job["steps"].index(steps["ex012-generation"]) < job["steps"].index(
        steps["ex012-matrix"]
    )
    assert job["steps"].index(steps["ex012-checkout"]) < job["steps"].index(
        steps["ex012-matrix"]
    )
    upload = next(
        step
        for step in job["steps"]
        if step.get("name") == "Upload EX-012 execution evidence"
    )
    assert "always()" in upload["if"]
    assert "github.event.pull_request.head.sha" in upload["with"]["name"]
    assert "github.run_attempt" in upload["with"]["name"]
    assert "ex012-junit.xml" in upload["with"]["path"]
    assert "ex012-execution-matrix.json" in upload["with"]["path"]
    assert "ex012-evidence" in jobs["pr-gate-complete"]["needs"]


@pytest.mark.parametrize(
    ("decision", "result", "accepted"),
    [
        ("required", "success", True),
        ("required", "failure", False),
        ("required", "skipped", False),
        ("required", "cancelled", False),
        ("not_applicable", "skipped", True),
        ("not_applicable", "success", False),
        ("", "skipped", False),
    ],
)
def test_aggregate_gate_fails_closed_only_for_scoped_job(
    decision: str, result: str, accepted: bool
) -> None:
    steps = _jobs()["pr-gate-complete"]["steps"]
    guard = next(step for step in steps if step.get("id") == "require-ex012")
    assert guard["env"]["EX012_DECISION"] == (
        "${{ needs.classify-changes.outputs['ex012-impact'] }}"
    )
    assert guard["env"]["EX012_RESULT"] == "${{ needs.ex012-evidence.result }}"
    assert "if" not in guard and "continue-on-error" not in guard
    run = subprocess.run(
        [sys.executable, "-c", guard["run"]],
        env={"EX012_DECISION": decision, "EX012_RESULT": result},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (run.returncode == 0) is accepted


@pytest.mark.parametrize(
    ("changed_path", "decision"),
    [
        ("configs/reference/iuphar/extended-v1/fixture.tsv", "required"),
        ("tests/contract/test_iuphar_extended_contracts.py", "required"),
        ("tests/conftest.py", "required"),
        ("tests/helpers/iuphar_snapshot.py", "required"),
        ("tests/helpers/clock.py", "required"),
        ("tests/integration/conftest.py", "required"),
        (
            "tests/integration/composite/test_target_classification_post_join.py",
            "required",
        ),
        ("tests/integration/composite/test_assay_snapshot_merge_replay.py", "required"),
        ("tests/unit/conftest.py", "required"),
        ("tests/unit/iuphar_target_class/test_extended_text_matching.py", "required"),
        (
            "tests/unit/infrastructure/adapters/iuphar/test_snapshot_final_boundary.py",
            "required",
        ),
        (
            "docs/01-requirements/traceability/bioetl_iuphar_test_traceability_v3_1.csv",
            "required",
        ),
        (".github/workflows/pr-required.yml", "required"),
        ("README.md", "not_applicable"),
    ],
)
def test_impact_decision_uses_actual_git_diff(
    tmp_path: Path, changed_path: str, decision: str
) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "user.name=EX-012 Test",
                "-c",
                "user.email=test@example.invalid",
                *args,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    base = git("rev-parse", "HEAD")
    changed = tmp_path / changed_path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("changed\n", encoding="utf-8")
    git("add", changed_path)
    git("commit", "-q", "-m", "change")
    head = git("rev-parse", "HEAD")
    step = next(
        step
        for step in _jobs()["classify-changes"]["steps"]
        if step.get("id") == "ex012-impact"
    )
    output = tmp_path / "output"
    run = subprocess.run(
        [_bash(), "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "BASE_SHA": base,
            "HEAD_SHA": head,
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert output.read_text(encoding="utf-8") == f"decision={decision}\n"

    invalid = subprocess.run(
        [_bash(), "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "BASE_SHA": "missing",
            "HEAD_SHA": head,
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode != 0


@pytest.mark.parametrize(
    ("pr_head", "classified", "dirty", "accepted"),
    [
        ("a", "a", "0", True),
        ("b", "a", "0", False),
        ("a", "b", "0", False),
        ("a", "a", "1", False),
    ],
)
def test_checkout_binding_rejects_wrong_head_or_dirty_sources(
    tmp_path: Path, pr_head: str, classified: str, dirty: str, accepted: bool
) -> None:
    step = next(
        step
        for step in _jobs()["ex012-evidence"]["steps"]
        if step.get("id") == "bind-head"
    )
    fake_git = tmp_path / "git"
    fake_git.write_text(
        "#!/bin/sh\nprintf 'called\\n' >> git-invoked\ncase \"$1 $2\" in\n'rev-parse HEAD') echo a;;\n'diff --quiet') exit \"$FAKE_DIRTY\";;\n'diff --cached') exit 0;;\n*) exit 2;;\nesac\n",
        encoding="utf-8",
    )
    fake_git.chmod(0o755)
    output = tmp_path / "output"
    run = subprocess.run(
        [_bash(), "-c", 'export PATH="$(pwd):$PATH"\n' + step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "PR_HEAD": pr_head,
            "CLASSIFIED_HEAD": classified,
            "FAKE_DIRTY": dirty,
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert (tmp_path / "git-invoked").is_file(), run.stderr
    assert (run.returncode == 0) is accepted, run.stdout + run.stderr
    if accepted:
        assert output.read_text(encoding="utf-8") == "tested_sha=a\n"
