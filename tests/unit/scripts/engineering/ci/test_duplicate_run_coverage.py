"""Offline regression tests for the duplicate workflow run registry (#14049)."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from scripts.engineering.ci.duplicate_run_coverage import (
    _comparison_key,
    _retry_delay,
    _github_output_lines,
    _workflow_paths,
    analyze,
    collect_comparisons,
    decide_push_run,
    main,
    minutes,
    path_matches,
    render_markdown,
)

pytestmark = pytest.mark.unit

WORKFLOW = ".github/workflows/dashboard-adaptive-profile.yml"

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


def _pull(number: int, head_sha: str, base_sha: str) -> dict[str, Any]:
    return {
        "number": number,
        "head": {
            "sha": head_sha,
            "repo": {"full_name": "SatoryKono/BioactivityDataAcquisition"},
        },
        "base": {"sha": base_sha},
    }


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


def test_analyze_marks_distinct_inputs_when_trees_differ() -> None:
    snapshot = _snapshot(
        [
            _run(1, "push", tree="t" * 40),
            _run(2, "pull_request", tree="u" * 40, checkout_sha="m" * 40),
        ]
    )

    registry = analyze(snapshot)

    assert registry["summary"]["identical_tree_pairs"] == 0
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
            "rule_decision": "duplicate",
            "rule_basis": "lane_diff",
            "path_filters": ["grafana/dashboards/**"],
        }
    }

    registry = analyze(snapshot)

    assert registry["pairs"][0]["verdict"] == "equivalent_inputs"
    assert registry["pairs"][0]["lane_relevant_files"] == []
    assert registry["summary"]["equivalent_input_pairs"] == 1
    assert registry["summary"]["distinct_input_pairs"] == 0
    assert registry["summary"]["equivalent_pairs"] == 1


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

    assert summary["duplicate_jobs"] == 2
    assert summary["duplicate_runner_minutes"] == 3.0
    assert summary["push_runner_minutes_total"] == 3.0


def test_analyze_reports_push_only_runs_off_main() -> None:
    snapshot = _snapshot([_run(7, "push", head_sha="b" * 40)])

    summary = analyze(snapshot)["summary"]

    assert summary["push_only_runs"] == 1
    assert summary["push_only_runs_off_main"] == 1
    assert summary["push_only_runner_minutes"] == 0.8


def test_collect_comparisons_records_the_lane_difference() -> None:
    calls: list[tuple[str, str]] = []

    def _fake_changed_files(base: str, head: str, *, repository: str = "") -> list[str]:
        calls.append((base, head))
        return ["docs/05-operations/readme.md"]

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
    assert entry["rule_decision"] == "duplicate"


def test_collect_comparisons_keeps_the_rule_unique_for_a_consumed_file() -> None:
    def _fake_changed_files(base: str, head: str, *, repository: str = "") -> list[str]:
        return ["grafana/dashboards/adaptive/bioetl-overview-v2.json"]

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
    assert entry["rule_decision"] == "unique"


def test_collect_comparisons_keeps_the_rule_unique_for_a_truncated_list() -> None:
    def _fake_changed_files(base: str, head: str, *, repository: str = "") -> list[str]:
        return [f"file-{index}.md" for index in range(300)]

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

    assert comparisons[_comparison_key(push, pr)]["rule_decision"] == "unique"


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


def _stub_decide(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pulls: list[dict[str, Any]],
    files: list[str],
    merge_sha: str | None = "m" * 40,
) -> None:
    """Stub the API surface of one push lane decision."""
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
        lambda sha, **kwargs: f"tree-{sha[:4]}",
    )
    monkeypatch.setattr(
        "scripts.engineering.ci.duplicate_run_coverage.changed_files",
        lambda base, head, **kwargs: files,
    )


def test_decide_push_run_keeps_lane_without_open_pull_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(monkeypatch, pulls=[], files=[])

    decision = decide_push_run("a" * 40, WORKFLOW, repository="owner/repo")

    assert decision["decision"] == "unique"
    assert decision["skip"] is False
    assert decision["duplicate_pr"] is None


def test_decide_push_run_marks_duplicate_when_no_consumed_file_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        files=["docs/05-operations/readme.md"],
    )

    decision = decide_push_run("a" * 40, WORKFLOW, repository="owner/repo")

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
        files=["docs/05-operations/readme.md"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository="owner/repo"
    )

    assert decision["decision"] == "duplicate"
    assert decision["skip"] is True


def test_decide_push_run_keeps_lane_when_a_consumed_file_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        files=["grafana/dashboards/adaptive/bioetl-overview-v2.json"],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository="owner/repo"
    )

    assert decision["decision"] == "unique"
    assert decision["relevant_files"] == [
        "grafana/dashboards/adaptive/bioetl-overview-v2.json"
    ]
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_file_list_is_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        files=[f"file-{index}.md" for index in range(300)],
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository="owner/repo"
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


def test_decide_push_run_keeps_lane_when_the_merge_ref_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_decide(
        monkeypatch,
        pulls=[_pull(14049, "a" * 40, "b" * 40)],
        files=[],
        merge_sha=None,
    )

    decision = decide_push_run(
        "a" * 40, WORKFLOW, mode="enforce", repository="owner/repo"
    )

    assert decision["decision"] == "unique"
    assert decision["skip"] is False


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
