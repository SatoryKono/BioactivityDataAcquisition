from __future__ import annotations

import base64
from datetime import UTC, datetime
from subprocess import CompletedProcess

import pytest

from scripts.engineering.ci.pr_gate_timing_evidence import observe_exact_evidence
from scripts.engineering.ci.report_pr_gate_timing import (
    _apply_exact_evidence,
    _pr_timelines,
    _summarize_run,
)

REPO = "test/fixture"
BASE = "1" * 40
HEAD = "2" * 40
TESTED = "3" * 40
TREE = "4" * 40
WORKFLOW = ".github/workflows/pr-required.yml"
CREATED = "2026-12-10T16:44:08Z"
GATE_DONE = "2026-12-10T16:55:28Z"


def _parse(value: object) -> datetime | None:
    return (
        datetime.fromisoformat(value).astimezone(UTC)
        if isinstance(value, str)
        else None
    )


def _run() -> dict:
    return {
        "id": 10,
        "head_sha": HEAD,
        "path": WORKFLOW,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "created_at": CREATED,
        "run_started_at": "2026-12-10T16:44:13Z",
    }


def _jobs() -> list[dict]:
    return [
        {"id": 1, "name": "Classify changes (decision matrix)"},
        {"id": 2, "name": "Class lane"},
        {
            "id": 3,
            "name": "pr-gate-complete",
            "conclusion": "success",
            "completed_at": GATE_DONE,
        },
    ]


class FakeClient:
    def __init__(self) -> None:
        self.logs = {
            1: f"2026-12-10T16:44:56.99Z   BASE_SHA: {BASE}\n"
            f"2026-12-10T16:44:56.99Z   HEAD_SHA: {HEAD}\n",
            2: f"2026-12-10T16:45:34Z [command]/usr/bin/git checkout --progress --force {TESTED}\n",
            5: f"2026-12-10T16:45:29Z   BASE_SHA: {BASE}\n"
            f"2026-12-10T16:45:29Z   TIP_SHA: {HEAD}\n",
        }
        self.parents = [BASE, HEAD]
        self.guard_attempt = 1
        self.guard_created = CREATED
        self.state = "success"
        self.guard_run_id = "11"
        self.created_at = "2026-12-10T16:45:31Z"

    def run(self, args: list[str]) -> CompletedProcess[str]:
        return CompletedProcess(
            args, 0, stdout=self.logs.get(int(args[1].split("/")[-2]), ""), stderr=""
        )

    def json(self, args: list[str]) -> dict | list:
        url = args[1]
        if url.endswith(f"/git/commits/{TESTED}"):
            return {
                "sha": TESTED,
                "tree": {"sha": TREE},
                "parents": [{"sha": sha} for sha in self.parents],
            }
        if url.endswith(f"/contents/{WORKFLOW}?ref={TESTED}"):
            return {
                "encoding": "base64",
                "content": base64.b64encode(
                    b"jobs: {classify: {}, pr-gate-complete: {needs: [classify]}}\n"
                ).decode(),
            }
        if f"/commits/{HEAD}/statuses?" in url:
            return [
                {
                    "id": 17,
                    "state": self.state,
                    "context": "bioetl/no-partial-tree",
                    "creator": {"login": "github-actions[bot]"},
                    "created_at": self.created_at,
                    "target_url": f"https://github.com/{REPO}/actions/runs/{self.guard_run_id}",
                }
            ]
        if url.endswith(f"/commits/{HEAD}/pulls?per_page=100"):
            return [{"number": 14139, "head": {"sha": HEAD}, "created_at": CREATED}]
        if url.endswith("/actions/runs/11"):
            return {
                "id": 11,
                "head_sha": BASE,
                "event": "pull_request_target",
                "run_attempt": self.guard_attempt,
                "created_at": self.guard_created,
                "path": ".github/workflows/no-partial-tree-commits.yml",
            }
        if "/runs/11/attempts/1/jobs" in url:
            return {"total_count": 1, "jobs": [{"id": 5}]}
        raise AssertionError(args)


@pytest.mark.unit
def test_exact_evidence_requires_tree_and_two_independent_checks() -> None:
    result = observe_exact_evidence(FakeClient(), REPO, _run(), _jobs(), _parse)
    assert result["base_sha"] == BASE
    assert result["pull_request_number"] == 14139
    assert result["head_sha"] == HEAD
    assert result["tested_commit_sha"] == TESTED
    assert result["tested_tree_sha"] == TREE
    assert result["workflow_graph_ref"] == TESTED
    assert result["workflow_job_needs"]["pr-gate-complete"] == ["classify"]
    assert result["required_checks"]["bioetl/no-partial-tree"]["id"] == 17
    assert result["both_required_checks_at"] == "2026-12-10T16:55:28+00:00"


@pytest.mark.unit
@pytest.mark.parametrize(
    "breakage", ["parent", "status", "retry", "guard_base", "incomplete"]
)
def test_incomplete_or_conflicting_evidence_never_produces_timing(
    breakage: str,
) -> None:
    client, run = FakeClient(), _run()
    if breakage == "parent":
        client.parents.reverse()
    elif breakage == "status":
        client.state = "failure"
    elif breakage == "retry":
        client.guard_attempt = 2
    elif breakage == "guard_base":
        client.logs[5] = client.logs[5].replace(BASE, TREE)
    else:
        run["status"] = "in_progress"
        run["conclusion"] = None
    result = observe_exact_evidence(client, REPO, run, _jobs(), _parse)
    assert result["both_required_checks_at"] is None


@pytest.mark.unit
def test_full_tree_guard_run_id_must_be_ascii() -> None:
    client = FakeClient()
    client.guard_run_id = "1\u0661"
    evidence = observe_exact_evidence(client, REPO, _run(), _jobs(), _parse)
    assert evidence["both_required_checks_at"] is None


@pytest.mark.unit
def test_pull_request_target_guard_head_sha_may_be_base() -> None:
    # Fixture already publishes the guard run with head_sha=BASE.
    result = observe_exact_evidence(FakeClient(), REPO, _run(), _jobs(), _parse)
    assert result["required_checks"]["bioetl/no-partial-tree"]["id"] == 17
    assert result["both_required_checks_at"] == "2026-12-10T16:55:28+00:00"


@pytest.mark.unit
def test_guard_status_before_pr_workflow_created_at_still_counts() -> None:
    client = FakeClient()
    client.guard_created = "2026-12-10T16:44:05Z"
    client.created_at = "2026-12-10T16:44:07Z"
    result = observe_exact_evidence(client, REPO, _run(), _jobs(), _parse)
    assert result["required_checks"]["bioetl/no-partial-tree"]["id"] == 17
    assert result["both_required_checks_at"] == "2026-12-10T16:55:28+00:00"


@pytest.mark.unit
def test_advisory_workflow_failure_keeps_both_required_checks_at() -> None:
    run = _run()
    run["conclusion"] = "failure"
    result = observe_exact_evidence(FakeClient(), REPO, run, _jobs(), _parse)
    assert result["both_required_checks_at"] == "2026-12-10T16:55:28+00:00"


@pytest.mark.unit
def test_docs_lane_pull_request_ref_checkout_yields_tested_tree() -> None:
    # When Class/Architecture lanes are skipped, docs checkout uses the PR
    # merge ref; the SHA arrives from git log -1 --format=%H, not --force.
    client = FakeClient()
    client.logs.pop(2, None)
    client.logs[4] = (
        "2026-12-10T16:45:34Z [command]/usr/bin/git checkout --progress "
        "--force refs/remotes/pull/14139/merge\n"
        "2026-12-10T16:45:35Z [command]/usr/bin/git log -1 --format=%H\n"
        f"2026-12-10T16:45:35Z {TESTED}\n"
    )
    jobs = [
        {"id": 1, "name": "Classify changes (decision matrix)"},
        {"id": 4, "name": "Docs lane / detect-diagram-changes"},
        {
            "id": 3,
            "name": "pr-gate-complete",
            "conclusion": "success",
            "completed_at": GATE_DONE,
        },
    ]
    result = observe_exact_evidence(client, REPO, _run(), jobs, _parse)
    assert result["tested_commit_sha"] == TESTED
    assert result["tested_tree_sha"] == TREE
    assert result["tree_job_ids"] == [4]
    assert result["both_required_checks_at"] == "2026-12-10T16:55:28+00:00"


@pytest.mark.unit
def test_late_status_requires_guard_started_before_gate() -> None:
    client = FakeClient()
    client.created_at = "2026-12-10T16:56:28Z"
    evidence = observe_exact_evidence(client, REPO, _run(), _jobs(), _parse)
    assert evidence["both_required_checks_at"] == "2026-12-10T16:56:28+00:00"
    client.guard_created = "2026-12-10T16:56:00Z"
    evidence = observe_exact_evidence(client, REPO, _run(), _jobs(), _parse)
    assert evidence["both_required_checks_at"] is None


@pytest.mark.unit
def test_retry_timing_keeps_run_attempt_and_cancelled_steps_separate() -> None:
    original = {**_run(), "run_attempt": 1, "conclusion": "cancelled"}
    retry = {**_run(), "run_attempt": 2, "run_started_at": "2026-12-10T16:50:00Z"}
    jobs = _jobs()
    jobs[1]["steps"] = [
        {
            "name": "Interrupted",
            "number": 2,
            "conclusion": "cancelled",
            "started_at": "2026-12-10T16:44:14Z",
            "completed_at": "2026-12-10T16:44:23Z",
        },
        {"name": "Not run", "number": 3, "conclusion": "skipped"},
        {"name": "Time missing", "number": 4, "conclusion": "cancelled"},
    ]
    cancelled = _summarize_run(original, jobs)
    final = _summarize_run(retry, jobs)
    assert cancelled["cancellation_cause"] == "unknown"
    assert cancelled["jobs"][1]["cancelled_steps"] == [
        {"name": "Interrupted", "number": 2, "elapsed_seconds": 9},
        {"name": "Time missing", "number": 4, "elapsed_seconds": None},
    ]
    rows = _apply_exact_evidence(
        FakeClient(), REPO, [original, retry], [cancelled, final]
    )
    assert cancelled["exact_evidence"]["both_required_checks_at"] is not None
    assert cancelled["exact_evidence"]["attempt_to_both_required_seconds"] is None
    assert rows[0]["first_observed_eligible_attempt"] == 2
    assert rows[0]["first_attempt_to_both_required_seconds"] == 675
    assert final["exact_evidence"]["attempt_to_both_required_seconds"] == 328
    assert (
        _pr_timelines([cancelled, final])[0][
            "first_observed_attempt_to_both_required_seconds"
        ]
        == 675
    )
