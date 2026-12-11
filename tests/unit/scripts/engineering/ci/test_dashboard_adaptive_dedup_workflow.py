"""Guard the #14049 Go rule wiring in dashboard-adaptive-profile.yml."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[5]
WORKFLOW = ROOT / ".github/workflows/dashboard-adaptive-profile.yml"
HEAVY_JOBS = (
    "adaptive-plugin-build",
    "adaptive-profile-gate",
    "dashboard-geometry",
)
SKIP_IF = "always() && !cancelled() && needs.duplicate-run-guard.outputs.skip != 'true'"


def _load_workflow() -> dict[str, object]:
    payload = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_duplicate_run_guard_runs_only_on_push() -> None:
    workflow = _load_workflow()
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    guard = jobs["duplicate-run-guard"]
    assert isinstance(guard, dict)
    assert guard["if"] == "${{ github.event_name == 'push' }}"
    permissions = guard["permissions"]
    assert isinstance(permissions, dict)
    assert permissions == {
        "actions": "read",
        "contents": "read",
        "pull-requests": "read",
    }
    outputs = guard["outputs"]
    assert isinstance(outputs, dict)
    assert set(outputs) >= {"decision", "skip", "duplicate_pr", "reason"}


def test_heavy_jobs_keep_running_unless_guard_publishes_skip() -> None:
    workflow = _load_workflow()
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    for name in HEAVY_JOBS:
        job = jobs[name]
        assert isinstance(job, dict)
        assert job["needs"] == ["duplicate-run-guard"]
        assert SKIP_IF in str(job["if"])


def test_triggers_and_top_level_permissions_stay_unchanged() -> None:
    workflow = _load_workflow()
    # PyYAML 1.1 turns the key "on" into True.
    on = workflow[True]
    assert isinstance(on, dict)
    assert set(on) == {"push", "pull_request", "workflow_dispatch"}
    for event in ("push", "pull_request"):
        event_block = on[event]
        assert isinstance(event_block, dict)
        paths = event_block["paths"]
        assert isinstance(paths, list)
        assert ".github/workflows/dashboard-adaptive-profile.yml" in paths
    assert workflow["permissions"] == {"contents": "read"}


def test_guard_defaults_to_report_mode_and_uses_the_decide_cli() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "DASHBOARD_ADAPTIVE_DEDUP_MODE" in text
    assert 'mode="${DASHBOARD_ADAPTIVE_DEDUP_MODE:-report}"' in text
    assert "--decide-head-sha" in text
    assert "--decide-mode" in text
    assert "scripts/engineering/ci/duplicate_run_coverage.py" in text
    assert "pr-gate-complete" not in text
    assert "no-partial-tree" not in text
