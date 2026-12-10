"""Offline regression tests for the duplicate workflow run registry (#14049)."""

from __future__ import annotations

import json
import os
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from scripts.engineering.ci.duplicate_run_coverage import (
    REQUIRED_SKIP_JOB_NAMES,
    _comparison_key,
    _github_output_lines,
    _is_rate_limited,
    _observed_runs_cover_tree,
    _retry_delay,
    _validated_path,
    _workflow_paths,
    analyze,
    collect_comparisons,
    decide_push_run,
    main,
    minutes,
    observed_run_tree,
    path_matches,
    refresh_snapshot_comparisons,
    render_markdown,
)

pytestmark = pytest.mark.unit

WORKFLOW = ".github/workflows/dashboard-adaptive-profile.yml"
REPOSITORY = "owner/repo"

WORKFLOW_YAML = """
name: Dashboard adaptive profile
on:
  push:
    paths:
      - "grafana/dashboards/**"
      - ".github/workflows/dashboard-adaptive-profile.yml"
  pull_request:
    paths:
      - "grafana/dashboards/**"
      - ".github/workflows/dashboard-adaptive-profile.yml"
  workflow_dispatch:
jobs:
  adaptive-profile-gate:
    name: Adaptive profile + scenes parity
"""


@pytest.fixture(autouse=True)
def _stub_path_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the decision tests offline; consumed path filters are stubbed."""
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage._path_filters_at",
        lambda sha, workflow, **kwargs: ["grafana/dashboards/**"],
    )


def _job(
    name: str, start: str, end: str, conclusion: str = "success"
) -> dict[str, Any]:
    return {
        "id": 1,
        "name": name,
        "conclusion": conclusion,
        "started_at": start,
        "completed_at": end,
        "steps": 7,
    }


def _run(
    run_id: int,
    event: str,
    *,
    head_sha: str = "a" * 40,
    tree: str | None = "t" * 40,
    conclusion: str = "success",
    checkout_sha: str | None = None,
    merge_base: str | None = None,
    jobs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "event": event,
        "head_sha": head_sha,
        "head_branch": "fix/14049-example",
        "head_repository": "SatoryKono/BioactivityDataAcquisition",
        "attempt": 1,
        "conclusion": conclusion,
        "created_at": "2026-12-01T10:00:00Z",
        "run_started_at": "2026-12-01T10:00:00Z",
        "updated_at": "2026-12-01T10:02:00Z",
        "checkout_sha": checkout_sha or head_sha,
        "merge_head": None,
        "merge_base": merge_base,
        "tree": tree,
        "workflow_sha256": "w" * 64,
        "workflow_paths": ["grafana/dashboards/**"],
        "jobs": jobs
        if jobs is not None
        else [
            _job(
                "Adaptive profile + scenes parity",
                "2026-12-01T10:00:10Z",
                "2026-12-01T10:01:00Z",
            )
        ],
    }


def _snapshot(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "repository": "SatoryKono/BioactivityDataAcquisition",
        "workflow": WORKFLOW,
        "window": {
            "created_from": "2026-11-09T00:00:00Z",
            "created_to": "2026-12-10T00:00:00Z",
        },
        "collected_at": "2026-12-09T20:00:00+00:00",
        "runs": runs,
        "comparisons": {},
    }


def _pull(
    number: int,
    head_sha: str,
    base_sha: str,
    *,
    repo: str = REPOSITORY,
) -> dict[str, Any]:
    return {
        "number": number,
        "head": {
            "sha": head_sha,
            "repo": {"full_name": repo},
        },
        "base": {"sha": base_sha},
    }


def _file(name: str, previous: str | None = None) -> dict[str, str | None]:
    return {"filename": name, "previous_filename": previous}


def test_analyze_pairs_push_and_pull_request_runs() -> None:
    snapshot = _snapshot(
        [_run(1, "push"), _run(2, "pull_request", checkout_sha="m" * 40)]
    )

    registry = analyze(snapshot)

    assert registry["summary"]["candidate_pairs"] == 1
    pair = registry["pairs"][0]
    assert pair["push_run_id"] == 1
    assert pair["pull_request_run_id"] == 2
    assert pair["verdict"] == "identical_tree"
    assert pair["workflow_version_equal"] is True
    assert pair["push_checkout_sha"] == "a" * 40
    assert pair["pull_request_checkout_sha"] == "m" * 40


def test_analyze_keeps_a_pair_without_comparison_evidence_unverified() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push", tree="t" * 40),
            _run(2, "pull_request", tree="u" * 40, checkout_sha="m" * 40),
        ]
    )

    registry = analyze(snapshot)

    assert registry["summary"]["identical_tree_pairs"] == 0
    assert registry["summary"]["distinct_input_pairs"] == 0
    assert registry["summary"]["unverified_pairs"] == 1
    assert registry["pairs"][0]["verdict"] == "unknown"


def test_analyze_marks_distinct_inputs_when_a_consumed_file_differs() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push", tree="t" * 40),
            _run(2, "pull_request", tree="u" * 40, checkout_sha="m" * 40),
        ]
    )
    snapshot["comparisons"] = {
        _comparison_key(snapshot["runs"][0], snapshot["runs"][1]): {
            "lane_changed_files": ["grafana/dashboards/adaptive/overview.json"],
            "lane_relevant_files": ["grafana/dashboards/adaptive/overview.json"],
            "rule_decision": "unique",
            "rule_basis": "lane_diff",
            "path_filters": ["grafana/dashboards/**"],
        }
    }

    registry = analyze(snapshot)

    assert registry["summary"]["distinct_input_pairs"] == 1
    assert registry["pairs"][0]["verdict"] == "distinct_inputs"


def test_analyze_marks_equivalent_inputs_when_only_irrelevant_files_changed() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push", tree="t" * 40),
            _run(2, "pull_request", tree="u" * 40, checkout_sha="m" * 40),
        ]
    )
    snapshot["comparisons"] = {
        _comparison_key(snapshot["runs"][0], snapshot["runs"][1]): {
            "lane_changed_files": ["docs/05-operations/readme.md"],
            "lane_relevant_files": [],
            "pr_changed_files": ["docs/05-operations/readme.md"],
            "pr_relevant_files": [],
            "verdict": "equivalent_inputs",
            "rule_decision": "unique",
            "rule_basis": "lane_diff_outside_filters",
            "path_filters": ["grafana/dashboards/**"],
        }
    }

    registry = analyze(snapshot)

    assert registry["pairs"][0]["verdict"] == "equivalent_inputs"
    assert registry["pairs"][0]["lane_relevant_files"] == []
    assert registry["summary"]["equivalent_input_pairs"] == 1
    assert registry["summary"]["distinct_input_pairs"] == 0
    assert registry["summary"]["equivalent_pairs"] == 1


def test_analyze_keeps_an_unverifiable_pair_unverified() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push", tree="t" * 40),
            _run(2, "pull_request", tree="u" * 40, checkout_sha="m" * 40),
        ]
    )
    snapshot["comparisons"] = {
        _comparison_key(snapshot["runs"][0], snapshot["runs"][1]): {
            "lane_changed_files": [],
            "lane_relevant_files": [],
            "rule_decision": "unique",
            "rule_basis": "lane_diff_truncated",
            "path_filters": ["grafana/dashboards/**"],
        }
    }

    summary = analyze(snapshot)["summary"]

    assert summary["equivalent_input_pairs"] == 0
    assert summary["unverified_pairs"] == 1
    assert summary["equivalent_pairs"] == 0


def test_analyze_reports_cancelled_pull_request_divergence() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push"),
            _run(2, "pull_request", conclusion="cancelled", checkout_sha="m" * 40),
        ]
    )

    summary = analyze(snapshot)["summary"]

    assert summary["conclusion_divergent_pairs"] == 1
    assert summary["divergence_cancelled_pull_request_runs"] == 1


def test_analyze_lists_unpaired_push_runs() -> None:
    snapshot = _snapshot([_run(7, "push", head_sha="b" * 40)])

    registry = analyze(snapshot)

    assert registry["summary"]["candidate_pairs"] == 0
    assert registry["unpaired_push_run_ids"] == [7]


def _identical_tree_comparison() -> dict[str, Any]:
    """Return the comparison of a pair whose lanes checked out one tree."""
    return {
        "lane_changed_files": [],
        "lane_relevant_files": [],
        "pr_changed_files": ["grafana/dashboards/main.json"],
        "pr_relevant_files": ["grafana/dashboards/main.json"],
        "pr_diff_status": "compared",
        "verdict": "identical_tree",
        "rule_decision": "duplicate",
        "rule_basis": "identical_tree",
        "path_filters": ["grafana/dashboards/**"],
    }


@pytest.mark.parametrize(
    ("conclusions", "diff_status", "relevant", "basis"),
    [
        (["success"], "compared", True, "identical_tree"),
        (["failure"], "compared", True, "identical_tree"),
        (["success", "cancelled"], "compared", True, "pr_lane_no_result"),
        (["timed_out"], "compared", True, "pr_lane_no_result"),
        (["skipped"], "compared", True, "pr_lane_no_result"),
        (["success"], "truncated", True, "pr_change_set_unavailable"),
        (["success"], "compared", False, "pr_lane_not_triggered"),
    ],
)
def test_historical_suppression_needs_pr_coverage(
    conclusions: list[str], diff_status: str, relevant: bool, basis: str
) -> None:
    push = _run(1, "push")
    prs = [
        _run(
            run_id,
            "pull_request",
            conclusion=conclusion,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )
        for run_id, conclusion in enumerate(conclusions, 2)
    ]
    snapshot = _snapshot([push, *prs])
    comparison = _identical_tree_comparison()
    comparison["pr_diff_status"] = diff_status
    if not relevant:
        comparison["pr_relevant_files"] = []
    snapshot["comparisons"] = {_comparison_key(push, prs[0]): comparison}

    registry = analyze(snapshot)

    assert {pair["verdict"] for pair in registry["pairs"]} == {"identical_tree"}
    assert {pair["rule_basis"] for pair in registry["pairs"]} == {basis}
    expected_pairs = len(prs) if basis == "identical_tree" else 0
    assert registry["summary"]["rule_duplicate_pairs"] == expected_pairs
    assert registry["summary"]["rule_suppressible_runner_minutes"] == (
        0.8 if expected_pairs else 0
    )


def test_analyze_counts_duplicate_jobs_and_runner_minutes() -> None:
    jobs = [
        _job(
            "Adaptive profile + scenes parity",
            "2026-12-01T10:00:10Z",
            "2026-12-01T10:01:10Z",
        ),
        _job(
            "Dashboard geometry (canonical)",
            "2026-12-01T10:00:10Z",
            "2026-12-01T10:02:10Z",
        ),
    ]
    snapshot = _snapshot(
        [
            _run(1, "push", jobs=jobs),
            _run(2, "pull_request", jobs=jobs, checkout_sha="m" * 40),
        ]
    )

    summary = analyze(snapshot)["summary"]

    assert summary["candidate_jobs"] == 2
    assert summary["candidate_runner_minutes"] == 3.0
    assert summary["push_runner_minutes_total"] == 3.0


def test_analyze_counts_one_push_lane_once_for_several_pull_requests() -> None:
    jobs = [
        _job(
            "Adaptive profile + scenes parity",
            "2026-12-01T10:00:10Z",
            "2026-12-01T10:01:10Z",
        )
    ]
    snapshot = _snapshot(
        [
            _run(1, "push", jobs=jobs),
            _run(2, "pull_request", jobs=jobs, checkout_sha="m" * 40),
            _run(3, "pull_request", jobs=jobs, checkout_sha="m" * 40),
        ]
    )

    summary = analyze(snapshot)["summary"]

    assert summary["candidate_pairs"] == 2
    assert summary["candidate_push_runs"] == 1
    assert summary["candidate_runner_minutes"] == 1.0
    assert summary["candidate_jobs"] == 1


def test_analyze_measures_the_critical_path_by_completion_moments() -> None:
    push_jobs = [_job("gate", "2026-12-01T10:00:10Z", "2026-12-01T10:02:00Z")]
    pr_jobs = [_job("gate", "2026-12-01T10:00:20Z", "2026-12-01T10:03:00Z")]
    snapshot = _snapshot(
        [
            _run(1, "push", jobs=push_jobs),
            _run(
                2,
                "pull_request",
                jobs=pr_jobs,
                checkout_sha="m" * 40,
                merge_base="b" * 40,
            ),
        ]
    )
    snapshot["comparisons"] = {
        _comparison_key(snapshot["runs"][0], snapshot["runs"][1]): (
            _identical_tree_comparison()
        )
    }

    summary = analyze(snapshot)["summary"]

    assert summary["critical_path_extra_minutes"] == 0.0


def test_analyze_reports_a_positive_critical_path_delay() -> None:
    push_jobs = [_job("gate", "2026-12-01T10:00:10Z", "2026-12-01T10:05:00Z")]
    pr_jobs = [_job("gate", "2026-12-01T10:00:20Z", "2026-12-01T10:03:00Z")]
    snapshot = _snapshot(
        [
            _run(1, "push", jobs=push_jobs),
            _run(
                2,
                "pull_request",
                jobs=pr_jobs,
                checkout_sha="m" * 40,
                merge_base="b" * 40,
            ),
        ]
    )
    snapshot["comparisons"] = {
        _comparison_key(snapshot["runs"][0], snapshot["runs"][1]): (
            _identical_tree_comparison()
        )
    }

    summary = analyze(snapshot)["summary"]

    assert summary["critical_path_extra_minutes"] == 2.0


def test_analyze_reports_push_only_runs_off_main() -> None:
    snapshot = _snapshot([_run(7, "push", head_sha="b" * 40)])

    summary = analyze(snapshot)["summary"]

    assert summary["push_only_runs"] == 1
    assert summary["push_only_runs_off_main"] == 1
    assert summary["push_only_runner_minutes"] == 0.8


def test_collect_comparisons_records_the_lane_difference() -> None:
    calls: list[tuple[str, str]] = []

    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        calls.append((base, head))
        return [_file("docs/05-operations/readme.md")]

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    assert calls == [("a" * 40, "m" * 40), ("b" * 40, "a" * 40)]
    entry = comparisons[_comparison_key(push, pr)]
    assert entry["lane_changed_files"] == ["docs/05-operations/readme.md"]
    assert entry["lane_relevant_files"] == []
    assert entry["verdict"] == "equivalent_inputs"
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "lane_diff_outside_filters"


def test_collect_comparisons_keeps_the_rule_unique_for_a_consumed_file() -> None:
    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        return [_file("grafana/dashboards/adaptive/bioetl-overview-v2.json")]

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    entry = comparisons[_comparison_key(push, pr)]
    assert entry["lane_relevant_files"] == [
        "grafana/dashboards/adaptive/bioetl-overview-v2.json"
    ]
    assert entry["verdict"] == "distinct_inputs"
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "lane_diff"


def test_collect_comparisons_keeps_the_rule_unique_for_a_renamed_file() -> None:
    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        return [
            _file(
                "grafana/dashboards/adaptive/new.json",
                "grafana/dashboards/adaptive/old.json",
            )
        ]

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    entry = comparisons[_comparison_key(push, pr)]
    assert entry["lane_renamed_files"] == [
        "grafana/dashboards/adaptive/old.json -> grafana/dashboards/adaptive/new.json"
    ]
    assert "grafana/dashboards/adaptive/old.json" in entry["lane_relevant_files"]
    assert entry["verdict"] == "distinct_inputs"
    assert entry["rule_decision"] == "unique"


def test_collect_comparisons_keeps_the_rule_unique_for_a_truncated_list() -> None:
    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        return [_file(f"file-{index}.md") for index in range(300)]

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    entry = comparisons[_comparison_key(push, pr)]
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "lane_diff_truncated"
    assert entry["verdict"] == "unknown"
    assert entry["lane_diff_status"] == "truncated"


def test_collect_comparisons_keeps_the_rule_unique_when_the_comparison_fails() -> None:
    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        raise OSError("compare failed")

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    entry = comparisons[_comparison_key(push, pr)]
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "lane_diff_unavailable"
    assert entry["verdict"] == "unknown"
    assert entry["lane_diff_status"] == "unavailable"


def test_collect_comparisons_retries_a_failed_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def _failing(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        raise OSError("compare failed")

    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _failing,
    )
    push = _run(1, "push", tree="t" * 40)
    pr = _run(
        2,
        "pull_request",
        tree="u" * 40,
        checkout_sha="m" * 40,
        merge_base="b" * 40,
    )

    first = collect_comparisons([(push, pr)], cache_dir=tmp_path)

    assert first[_comparison_key(push, pr)]["lane_diff_status"] == "unavailable"
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        lambda base, head, **kwargs: [_file("docs/05-operations/readme.md")],
    )

    second = collect_comparisons([(push, pr)], cache_dir=tmp_path)

    assert second[_comparison_key(push, pr)]["lane_diff_status"] == "compared"


def test_collect_comparisons_keeps_the_rule_unique_without_path_filters() -> None:
    def _fake_changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        return []

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _fake_changed_files,
    )
    try:
        push = _run(1, "push", tree="t" * 40)
        push["workflow_paths"] = []
        pr = _run(
            2,
            "pull_request",
            tree="u" * 40,
            checkout_sha="m" * 40,
            merge_base="b" * 40,
        )
        pr["workflow_paths"] = []

        comparisons = collect_comparisons([(push, pr)])
    finally:
        monkey.undo()

    entry = comparisons[_comparison_key(push, pr)]
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "no_path_filters"


def test_refresh_snapshot_comparisons_restores_the_path_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot(
        [
            _run(1, "push"),
            _run(
                2,
                "pull_request",
                checkout_sha="m" * 40,
                merge_base="b" * 40,
            ),
        ]
    )
    snapshot["workflow_versions"] = {
        "w" * 64: {
            "paths": ["grafana/dashboards/**"],
            "permissions": "read",
            "needs": {},
        }
    }
    for run in snapshot["runs"]:
        run.pop("workflow_paths", None)
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        lambda base, head, **kwargs: [_consumed_file()],
    )

    refreshed = refresh_snapshot_comparisons(snapshot)

    key = _comparison_key(snapshot["runs"][0], snapshot["runs"][1])
    entry = refreshed["comparisons"][key]
    assert entry["path_filters"] == ["grafana/dashboards/**"]
    assert entry["rule_decision"] == "duplicate"
    assert "comparisons_refreshed_at" in refreshed


def _identical_tree_pair(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pr_files: list[dict[str, str | None]] | None = None,
    pr_conclusion: str = "success",
    merge_base: str | None = "b" * 40,
) -> dict[str, Any]:
    """Return the comparison of a pair whose lanes checked out one tree."""
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        lambda base, head, **kwargs: list(pr_files or []),
    )
    push = _run(1, "push", tree="t" * 40)
    pr = _run(
        2,
        "pull_request",
        tree="t" * 40,
        checkout_sha="m" * 40,
        merge_base=merge_base,
        conclusion=pr_conclusion,
    )
    snapshot = _snapshot([push, pr])
    snapshot["comparisons"] = collect_comparisons([(push, pr)])
    return analyze(snapshot)["pairs"][0]


def test_a_collected_triggered_lane_can_cover_an_identical_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _identical_tree_pair(monkeypatch, pr_files=[_consumed_file()])

    assert entry["verdict"] == "identical_tree"
    assert entry["rule_decision"] == "duplicate"
    assert entry["rule_basis"] == "identical_tree"


def test_a_collected_cancelled_lane_cannot_cover_an_identical_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _identical_tree_pair(
        monkeypatch, pr_files=[_consumed_file()], pr_conclusion="cancelled"
    )

    assert entry["verdict"] == "identical_tree"
    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "pr_lane_no_result"


def test_a_collected_lane_with_no_relevant_change_cannot_cover_an_identical_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _identical_tree_pair(
        monkeypatch, pr_files=[_file("docs/05-operations/readme.md")]
    )

    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "pr_lane_not_triggered"


def test_a_collected_lane_with_no_base_cannot_cover_an_identical_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _identical_tree_pair(
        monkeypatch, pr_files=[_consumed_file()], merge_base=None
    )

    assert entry["rule_decision"] == "unique"
    assert entry["rule_basis"] == "pr_change_set_unavailable"


def test_path_matches_honours_glob_and_prefix_filters() -> None:
    patterns = ["grafana/dashboards/**", "scripts/ops/grafana/render.py"]

    assert path_matches("grafana/dashboards/adaptive/bioetl-overview-v2.json", patterns)
    assert path_matches("scripts/ops/grafana/render.py", patterns)
    assert not path_matches("grafana/plugins/panel/module.js", patterns)
    assert not path_matches("docs/05-operations/ci-workflow-map.md", patterns)


def test_workflow_paths_extracts_push_and_pull_request_filters() -> None:
    paths = _workflow_paths(WORKFLOW_YAML)

    assert paths == [
        "grafana/dashboards/**",
        ".github/workflows/dashboard-adaptive-profile.yml",
    ]


def test_render_markdown_lists_candidate_pairs() -> None:
    registry = analyze(
        _snapshot([_run(1, "push"), _run(2, "pull_request", checkout_sha="m" * 40)])
    )

    markdown = render_markdown(registry)

    assert "# Dashboard adaptive profile - duplicate run registry" in markdown
    assert "| 1 | 2 |" in markdown


def test_check_mode_detects_registry_drift(tmp_path: Path) -> None:
    snapshot = _snapshot(
        [_run(1, "push"), _run(2, "pull_request", checkout_sha="m" * 40)]
    )
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    json_out = tmp_path / "registry.json"
    md_out = tmp_path / "registry.md"

    assert (
        main(
            [
                "--snapshot",
                str(snapshot_path),
                "--json-out",
                str(json_out),
                "--md-out",
                str(md_out),
            ]
        )
        == 0
    )
    assert json_out.is_file()

    stale = tmp_path / "stale.json"
    stale.write_text("{}\n", encoding="utf-8")
    assert (
        main(
            [
                "--snapshot",
                str(snapshot_path),
                "--json-out",
                str(stale),
                "--md-out",
                str(md_out),
                "--check",
            ]
        )
        == 1
    )


def test_check_mode_detects_a_drifted_markdown_mirror(tmp_path: Path) -> None:
    snapshot = _snapshot(
        [_run(1, "push"), _run(2, "pull_request", checkout_sha="m" * 40)]
    )
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    json_out = tmp_path / "registry.json"
    md_out = tmp_path / "registry.md"

    assert (
        main(
            [
                "--snapshot",
                str(snapshot_path),
                "--json-out",
                str(json_out),
                "--md-out",
                str(md_out),
            ]
        )
        == 0
    )
    md_out.write_text("stale\n", encoding="utf-8")

    assert (
        main(
            [
                "--snapshot",
                str(snapshot_path),
                "--json-out",
                str(json_out),
                "--md-out",
                str(md_out),
                "--check",
            ]
        )
        == 1
    )


def test_main_rejects_an_output_path_outside_the_repository(tmp_path: Path) -> None:
    snapshot = _snapshot([_run(1, "push")])
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    outside = Path(os.sep) / "bioetl-outside-registry" / "registry.json"

    assert (
        main(
            [
                "--snapshot",
                str(snapshot_path),
                "--json-out",
                str(outside),
                "--md-out",
                str(tmp_path / "registry.md"),
            ]
        )
        == 2
    )
    assert not outside.exists()


def test_validated_path_accepts_the_repository_and_rejects_a_foreign_path() -> None:
    root = Path(__file__).resolve().parents[5]

    assert _validated_path(
        root / "reports/quality/registry.json", root=root, purpose="--json-out"
    )
    with pytest.raises(ValueError):
        _validated_path(
            Path(os.sep) / "bioetl-outside-registry" / "registry.json",
            root=root,
            purpose="--json-out",
        )


def test_registry_output_cannot_write_repository_config() -> None:
    root = Path(__file__).resolve().parents[5]
    with pytest.raises(ValueError, match="reports directories"):
        _validated_path(
            root / "configs" / "registry.json",
            root=root,
            purpose="--json-out",
            output=True,
        )


def test_decision_writes_only_to_the_runner_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner_file = tmp_path / "runner-output"
    runner_file.write_text("existing=1\n", encoding="utf-8")
    unrelated_file = tmp_path / "unrelated"
    unrelated_file.write_text("preserve", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(runner_file))
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.decide_push_run",
        lambda *args, **kwargs: {"decision": "unique", "skip": False},
    )

    args = ["--decide-head-sha", "a" * 40, "--github-output"]
    assert main([*args, str(unrelated_file)]) == 2
    assert unrelated_file.read_text(encoding="utf-8") == "preserve"
    assert main([*args, str(runner_file)]) == 0
    assert runner_file.read_text(encoding="utf-8").startswith(
        "existing=1\ndecision=unique\n"
    )


def test_minutes_handles_missing_timestamps() -> None:
    assert minutes(None, None) == 0.0
    assert minutes("2026-12-01T10:00:00Z", None) == 0.0
    assert minutes("2026-12-01T10:00:00Z", "2026-12-01T10:01:30Z") == 1.5


def test_retry_delay_honours_the_rate_limit_reset_header() -> None:
    error = urllib.error.HTTPError(
        "https://api.github.com/repos",
        403,
        "rate limit exceeded",
        {"X-RateLimit-Reset": "1000"},
        None,
    )

    assert _retry_delay(error, 0) == 1.0


def test_retry_delay_honours_retry_after_header() -> None:
    error = urllib.error.HTTPError(
        "https://api.github.com/repos",
        429,
        "secondary rate limit",
        {"Retry-After": "30"},
        None,
    )

    assert _retry_delay(error, 0) == 30.0


def test_is_rate_limited_treats_a_plain_forbidden_as_a_denial() -> None:
    denied = urllib.error.HTTPError(
        "https://api.github.com/repos", 403, "Forbidden", {}, None
    )
    limited = urllib.error.HTTPError(
        "https://api.github.com/repos",
        403,
        "rate limit exceeded",
        {"X-RateLimit-Remaining": "0"},
        None,
    )

    assert _is_rate_limited(denied) is False
    assert _is_rate_limited(limited) is True


def _successful_heavy_jobs() -> list[dict[str, Any]]:
    return [
        {
            "id": index + 1,
            "name": name,
            "conclusion": "success",
            "started_at": "2026-12-01T10:00:00Z",
            "completed_at": "2026-12-01T10:01:00Z",
            "steps": 3,
        }
        for index, name in enumerate(sorted(REQUIRED_SKIP_JOB_NAMES))
    ]


def _stub_heavy_jobs(
    monkeypatch: pytest.MonkeyPatch,
    jobs: list[dict[str, Any]] | None = None,
) -> None:
    payload = list(jobs) if jobs is not None else _successful_heavy_jobs()
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.run_jobs",
        lambda run_id, **kwargs: payload,
    )


def _stub_decide(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pulls: list[dict[str, Any]],
    pr_files: list[dict[str, str | None]] | None = None,
    lane_files: list[dict[str, str | None]] | None = None,
    merge_sha: str | None = "m" * 40,
    head_sha: str = "a" * 40,
    observed: list[str] | None = None,
    observed_runs: list[dict[str, Any]] | None = None,
    observed_tree: str | None = "tree-shared",
    same_tree: bool = True,
    jobs: list[dict[str, Any]] | None = None,
) -> None:
    """Stub the API surface of one push lane decision."""
    conclusions = list(observed) if observed is not None else ["success"]
    if observed_runs is None and observed is not None and not observed:
        runs: list[dict[str, Any]] | None = []
    elif observed_runs is None and observed == ["unknown: HTTPError"]:
        runs = None
    elif observed_runs is None:
        runs = [
            {
                "id": index + 1,
                "conclusion": conclusion,
                "head_sha": head_sha,
            }
            for index, conclusion in enumerate(conclusions)
        ]
    else:
        runs = observed_runs

    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.observed_pull_request_runs",
        lambda sha, workflow, **kwargs: runs,
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.observed_run_tree",
        lambda run_id, **kwargs: observed_tree,
    )
    _stub_heavy_jobs(monkeypatch, jobs)
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.open_pull_requests",
        lambda head_sha, **kwargs: pulls,
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage._pull_merge_ref_sha",
        lambda number, **kwargs: merge_sha,
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.commit_tree",
        lambda sha, **kwargs: "tree-shared" if same_tree else f"tree-{str(sha)[:4]}",
    )

    def _changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        if base == head_sha:
            return list(lane_files or [])
        return list(pr_files or [])

    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _changed_files,
    )


def _consumed_file() -> dict[str, str | None]:
    return _file("grafana/dashboards/adaptive/bioetl-overview-v2.json")


def test_decide_push_run_keeps_lane_without_open_pull_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(monkeypatch, pulls=[])

    decision = decide_push_run("a" * 40, WORKFLOW, repository=REPOSITORY)

    assert decision["decision"] == "unique"
    assert decision["skip"] is False
    assert decision["duplicate_pr"] is None


def test_decide_push_run_marks_duplicate_when_both_lanes_share_one_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run("a" * 40, WORKFLOW, repository=REPOSITORY)

    assert decision["decision"] == "duplicate"
    assert decision["duplicate_pr"] == 14049
    assert decision["relevant_files"] == []
    assert decision["skip"] is False


def test_decide_push_run_enforce_mode_skips_a_proven_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "duplicate"
    assert decision["skip"] is True


def test_decide_push_run_keeps_lane_when_the_trees_differ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_consumed_file()],
        same_tree=False,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "different tree" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_change_set_is_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_file(f"file-{index}.md") for index in range(300)],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "truncated" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_merge_ref_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        merge_sha=None,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_without_path_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage._path_filters_at",
        lambda sha, workflow, **kwargs: [],
    )
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_pull_request_would_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_file("docs/05-operations/readme.md")],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "would not trigger" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_for_a_fork_pull_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40, repo="someone/fork")],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "fork" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_after_a_cancelled_pull_request_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=["cancelled"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "did not produce a result" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_observed_lanes_are_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=["unknown: HTTPError"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_pull_request_change_set_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _changed_files(
        base: str, head: str, *, repository: str = ""
    ) -> list[dict[str, str | None]]:
        raise OSError("compare failed")

    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        _changed_files,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_without_an_observed_pull_request_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=[],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "no observed pull request lane" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_while_the_pull_request_lane_is_in_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=["in_progress"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "did not produce a result" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_observed_run_checked_a_different_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed_tree="tree-stale-merge",
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "checked out the push tree" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_observed_checkout_tree_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed_tree=None,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "could not be read" in decision["reason"]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_pull_request_run_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=["failure"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "finished without success" in decision["reason"]
    assert decision["skip"] is False


@pytest.mark.parametrize("mixed", [["success", "failure"], ["success", "neutral"]])
def test_decide_push_run_keeps_lane_when_observed_runs_mix_success_and_non_success(
    monkeypatch: pytest.MonkeyPatch,
    mixed: list[str],
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        observed=mixed,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "finished without success" in decision["reason"]
    assert decision["skip"] is False


def test_observed_run_tree_reads_strict_checkout_and_commit_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.run_jobs",
        lambda run_id, **kwargs: [{"id": 11}, {"id": 12}],
    )

    def _checkout(
        job_id: int, *, expected_sha: str | None = None, strict: bool = False, **kwargs
    ) -> dict[str, str | None]:
        assert strict is True
        assert expected_sha == "a" * 40
        if job_id == 11:
            return {"checkout_sha": None, "merge_head": None, "merge_base": None}
        return {"checkout_sha": "c" * 40, "merge_head": None, "merge_base": None}

    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.checkout_from_log",
        _checkout,
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.commit_tree",
        lambda sha, **kwargs: "tree-shared" if sha == "c" * 40 else None,
    )

    assert observed_run_tree(7, expected_sha="a" * 40) == "tree-shared"


def test_observed_run_tree_returns_none_when_commit_tree_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.run_jobs",
        lambda run_id, **kwargs: [{"id": 11}],
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.checkout_from_log",
        lambda job_id, **kwargs: {
            "checkout_sha": "c" * 40,
            "merge_head": None,
            "merge_base": None,
        },
    )

    def _commit_tree(sha: str, **kwargs: object) -> str:
        raise urllib.error.HTTPError(
            "https://api.github.com/repos", 500, "boom", {}, None
        )

    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.commit_tree",
        _commit_tree,
    )

    assert observed_run_tree(7, expected_sha="a" * 40) is None


def test_observed_runs_cover_tree_keeps_lane_when_any_tree_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_heavy_jobs(monkeypatch)
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.observed_run_tree",
        lambda run_id, **kwargs: None if run_id == 1 else "tree-shared",
    )

    blocker = _observed_runs_cover_tree(
        [
            {"id": 1, "conclusion": "success"},
            {"id": 2, "conclusion": "success"},
        ],
        "a" * 40,
        "tree-shared",
        repository=REPOSITORY,
    )

    assert blocker is not None
    assert "could not be read" in blocker


def test_observed_runs_cover_tree_requires_a_matching_readable_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_heavy_jobs(monkeypatch)
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.observed_run_tree",
        lambda run_id, **kwargs: "tree-other",
    )

    blocker = _observed_runs_cover_tree(
        [{"id": 1, "conclusion": "success"}],
        "a" * 40,
        "tree-shared",
        repository=REPOSITORY,
    )

    assert blocker is not None
    assert "checked out the push tree" in blocker
    assert (
        _observed_runs_cover_tree(
            [{"id": 1, "conclusion": "success"}],
            "a" * 40,
            "tree-other",
            repository=REPOSITORY,
        )
        is None
    )


def test_decide_push_run_keeps_lane_when_a_heavy_job_did_not_succeed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = _successful_heavy_jobs()
    jobs[-1]["conclusion"] = "failure"
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        pr_files=[_consumed_file()],
        lane_files=[_file("docs/05-operations/readme.md")],
        jobs=jobs,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository=REPOSITORY
    )

    assert decision["decision"] == "unique"
    assert "every suppressed heavy job" in decision["reason"]
    assert decision["skip"] is False


def test_observed_runs_cover_tree_requires_every_heavy_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = _successful_heavy_jobs()
    jobs[0]["conclusion"] = "failure"
    _stub_heavy_jobs(monkeypatch, jobs)
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.observed_run_tree",
        lambda run_id, **kwargs: "tree-shared",
    )

    blocker = _observed_runs_cover_tree(
        [{"id": 1, "conclusion": "success"}],
        "a" * 40,
        "tree-shared",
        repository=REPOSITORY,
    )

    assert blocker is not None
    assert "every suppressed heavy job" in blocker


def test_github_output_lines_render_decision_outputs() -> None:
    lines = _github_output_lines(
        {
            "decision": "duplicate",
            "skip": True,
            "duplicate_pr": 14049,
            "reason": "no consumed file differs",
        }
    )

    assert "decision=duplicate" in lines
    assert "skip=true" in lines
    assert "duplicate_pr=14049" in lines


@pytest.mark.generated_artifact
def test_committed_registry_matches_the_committed_snapshot() -> None:
    """The committed registry must be reproducible from the committed snapshot."""
    root = Path(__file__).resolve().parents[5]
    snapshot = json.loads(
        (
            root / "reports/quality/dashboard-adaptive-profile-run-snapshot.json"
        ).read_text(encoding="utf-8")
    )
    committed = json.loads(
        (
            root / "reports/quality/dashboard-adaptive-profile-duplicate-runs.json"
        ).read_text(encoding="utf-8")
    )
    markdown = (
        root / "reports/quality/dashboard-adaptive-profile-duplicate-runs.md"
    ).read_text(encoding="utf-8")

    assert analyze(snapshot) == committed
    assert render_markdown(committed) == markdown
