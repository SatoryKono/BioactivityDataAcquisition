"""Contract tests for the Actions health command."""

from __future__ import annotations

import json
import subprocess
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.engineering.ops import check_actions_health

pytestmark = pytest.mark.unit


def test_large_search_splits_and_deduplicates_boundary_runs(monkeypatch):
    monkeypatch.setattr(check_actions_health, "_RUN_SEARCH_LIMIT", 2)
    runs = [
        {"id": 1, "created_at": "2026-10-03T12:00:00Z"},
        {"id": 2, "created_at": "2026-10-04T00:00:00Z"},
        {"id": 3, "created_at": "2026-10-04T12:00:00Z"},
    ]
    job_requests = []

    def pages(endpoint):
        if "/jobs?" in endpoint:
            job_requests.append(int(endpoint.split("/")[-2]))
            return [{"jobs": [{"conclusion": "failure", "steps": []}]}]
        created = parse_qs(urlsplit(endpoint).query)["created"][0]
        lower, upper = map(check_actions_health.parse_time, created.split(".."))
        matches = [
            run
            for run in runs
            if lower <= check_actions_health.parse_time(run["created_at"]) <= upper
        ]
        return [{"total_count": len(matches), "workflow_runs": matches[:2]}]

    start = check_actions_health.parse_time("2026-10-03")
    end = check_actions_health.parse_time("2026-10-05")
    with patch.object(check_actions_health, "api_pages", side_effect=pages):
        assert check_actions_health.failed_runs("o/r", start, end, start) == {1, 2, 3}
    assert sorted(job_requests) == [1, 2, 3]


def test_uses_job_checks_before_fetching_run_jobs(monkeypatch):
    runs = [
        {
            "id": number,
            "created_at": "2026-10-03T12:00:00Z",
            "check_suite_node_id": str(number),
            "conclusion": "success",
        }
        for number in range(1, 4)
    ]
    job_requests = []

    def pages(endpoint):
        if "/jobs?" in endpoint:
            job_requests.append(int(endpoint.split("/")[-2]))
            return [{"jobs": [{"conclusion": "failure", "steps": []}]}]
        return [{"total_count": len(runs), "workflow_runs": runs}]

    def graphql(command, **kwargs):
        assert command == ["gh", "api", "graphql", "--input", "-"]
        payload = json.loads(kwargs["input"])
        assert payload["variables"]["ids"] == ["1", "2", "3"]
        assert "checkType: LATEST, conclusions: [FAILURE]" in payload["query"]
        response = {
            "data": {
                "nodes": [
                    {"id": "1", "checkRuns": {"totalCount": 0}},
                    {"id": "2", "checkRuns": {"totalCount": 1}},
                    None,
                ]
            }
        }
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(response))

    monkeypatch.setattr(check_actions_health, "api_pages", pages)
    monkeypatch.setattr(subprocess, "run", graphql)
    start = check_actions_health.parse_time("2026-10-03")
    end = check_actions_health.parse_time("2026-10-05")
    assert check_actions_health.failed_runs("o/r", start, end, start) == {2, 3}
    assert sorted(job_requests) == [2, 3]


def test_reports_all_failed_zero_step_runs(capsys):
    runs = [
        {"id": number, "created_at": "2026-10-03T12:00:00Z"} for number in range(1, 15)
    ]

    def pages(endpoint):
        if "/jobs?" in endpoint:
            return [{"jobs": [{"conclusion": "failure", "steps": []}]}]
        return [{"total_count": len(runs), "workflow_runs": runs}]

    with (
        patch.object(
            sys,
            "argv",
            [
                "health",
                "--repo",
                "o/r",
                "--since",
                "2026-10-03",
                "--until",
                "2026-10-05",
            ],
        ),
        patch.object(check_actions_health, "api_pages", side_effect=pages),
    ):
        assert check_actions_health.main() == 1
    assert capsys.readouterr().out.strip().endswith(", ".join(map(str, range(1, 15))))


def test_daily_scan_detects_job_finishing_after_previous_scan(capsys):
    from datetime import UTC, datetime

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 5, 3, 5, tzinfo=tz or UTC)

    def pages(endpoint):
        if "/jobs?" in endpoint:
            assert "filter=latest" in endpoint
            return [
                {
                    "jobs": [
                        {
                            "conclusion": "failure",
                            "steps": [],
                            "completed_at": "2026-10-04T03:02:00Z",
                        }
                    ]
                }
            ]
        from urllib.parse import parse_qs, urlsplit

        created = parse_qs(urlsplit(endpoint).query)["created"][0]
        assert created.startswith("2026-10-02T03:05:00+00:00")
        return [
            {
                "total_count": 1,
                "workflow_runs": [{"id": 42, "created_at": "2026-10-03T04:00:00Z"}],
            }
        ]

    with (
        patch.object(sys, "argv", ["health", "--repo", "o/r"]),
        patch.object(check_actions_health, "datetime", FrozenDateTime),
        patch.object(check_actions_health, "api_pages", side_effect=pages),
    ):
        assert check_actions_health.main() == 1
    assert "42" in capsys.readouterr().out


def test_empty_selection_is_healthy(capsys):
    with (
        patch.object(sys, "argv", ["health", "--repo", "o/r"]),
        patch.object(
            check_actions_health,
            "api_pages",
            return_value=[{"total_count": 0, "workflow_runs": []}],
        ),
    ):
        assert check_actions_health.main() == 0
    assert "No failed zero-step jobs" in capsys.readouterr().out


def test_jobs_with_steps_or_success_are_healthy(capsys):
    def pages(endpoint):
        if "/jobs?" in endpoint:
            return [
                {
                    "jobs": [
                        {"conclusion": "success", "steps": []},
                        {"conclusion": "failure", "steps": [{"name": "test"}]},
                    ]
                }
            ]
        return [
            {
                "total_count": 1,
                "workflow_runs": [{"id": 42, "created_at": "2026-10-03T12:00:00Z"}],
            }
        ]

    with (
        patch.object(
            sys,
            "argv",
            [
                "health",
                "--repo",
                "o/r",
                "--since",
                "2026-10-03",
                "--until",
                "2026-10-05",
            ],
        ),
        patch.object(check_actions_health, "api_pages", side_effect=pages),
    ):
        assert check_actions_health.main() == 0
    assert "No failed zero-step jobs" in capsys.readouterr().out


def test_api_error_returns_error_status(capsys):
    error = subprocess.CalledProcessError(1, "gh", stderr="API unavailable")
    with (
        patch.object(sys, "argv", ["health", "--repo", "o/r"]),
        patch.object(check_actions_health, "api_pages", side_effect=error),
    ):
        assert check_actions_health.main() == 2
    assert "API unavailable" in capsys.readouterr().err


_HEALTH_ARGV = [
    "health",
    "--repo",
    "o/r",
    "--since",
    "2026-10-03",
    "--until",
    "2026-10-05",
]
_SAMPLE_RUN = {"id": 7, "created_at": "2026-10-03T12:00:00Z"}
_ENV_DEPLOY = (
    'Branch "feat/example" is not allowed to deploy to copilot '
    "due to environment protection rules."
)
_ENV_REJECTED = "The deployment was rejected or didn't satisfy other protection rules."


def _zero_step_job(**fields):
    job = {"conclusion": "failure", "steps": []}
    job.update(fields)
    return job


def _one_run_pages(run, job):
    def pages(endpoint):
        if "/jobs?" in endpoint:
            return [{"jobs": [job]}]
        return [{"total_count": 1, "workflow_runs": [run]}]

    return pages


def _annotation_patch(annotations):
    if isinstance(annotations, list):
        return {"return_value": annotations}
    return {
        "side_effect": annotations
        if annotations is not None
        else AssertionError("unused")
    }


def _run_health(pages, annotations=None):
    with (
        patch.object(sys, "argv", _HEALTH_ARGV),
        patch.object(check_actions_health, "api_pages", side_effect=pages),
        patch.object(
            check_actions_health,
            "job_annotations",
            **_annotation_patch(annotations),
        ),
    ):
        return check_actions_health.main()


def test_environment_protection_annotations_are_ignored():
    run = {**_SAMPLE_RUN, "path": "dynamic/copilot-swe-agent/copilot"}
    job = _zero_step_job(id=99, name="copilot")
    notes = [{"message": _ENV_DEPLOY}, {"message": _ENV_REJECTED}]
    assert _run_health(_one_run_pages(run, job), notes) == 0


def test_billing_annotation_fails_with_environment_text(capsys):
    job = _zero_step_job(id=99, name="copilot")
    notes = [
        {"message": "account locked due to a billing issue"},
        {"message": _ENV_DEPLOY},
    ]
    assert _run_health(_one_run_pages(_SAMPLE_RUN, job), notes) == 1
    assert "Failed runs with zero-step jobs: 7" in capsys.readouterr().out


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "publish / docker-push", "runner_name": None},
        {"name": "docker-push", "runner_name": ""},
        {"name": "publish / docker-push"},
    ],
)
def test_runnerless_ghcr_docker_push_without_annotations_is_ignored(fields):
    run = {**_SAMPLE_RUN, "path": ".github/workflows/main-ghcr-publish.yml"}
    job = _zero_step_job(id=99, **fields)
    assert _run_health(_one_run_pages(run, job), []) == 0


def test_ghcr_overflow_with_unexpected_annotation_fails():
    run = {**_SAMPLE_RUN, "path": ".github/workflows/main-ghcr-publish.yml"}
    job = _zero_step_job(id=99, name="publish / docker-push", runner_name=None)
    notes = [{"message": "manifest push failed"}]
    assert _run_health(_one_run_pages(run, job), notes) == 1


def test_other_workflow_docker_push_zero_step_fails():
    run = {**_SAMPLE_RUN, "path": ".github/workflows/docker-publish.yml"}
    job = _zero_step_job(id=99, name="docker-push", runner_name=None)
    assert _run_health(_one_run_pages(run, job), []) == 1


def test_ghcr_docker_push_with_runner_fails():
    run = {**_SAMPLE_RUN, "path": ".github/workflows/main-ghcr-publish.yml"}
    job = _zero_step_job(
        id=99, name="publish / docker-push", runner_name="hosted-runner"
    )
    assert _run_health(_one_run_pages(run, job), []) == 1


def test_extra_annotation_keeps_environment_refusal():
    job = _zero_step_job(id=99, name="copilot")
    notes = [
        {"message": _ENV_DEPLOY},
        {"message": "timeout contacting the runner"},
    ]
    assert _run_health(_one_run_pages(_SAMPLE_RUN, job), notes) == 1


def test_annotation_api_error_fails_closed(capsys):
    job = _zero_step_job(id=99, name="copilot")
    error = subprocess.CalledProcessError(1, "gh", stderr="annotations unavailable")
    assert _run_health(_one_run_pages(_SAMPLE_RUN, job), error) == 2
    assert "annotations unavailable" in capsys.readouterr().err


def test_missing_job_id_is_not_treated_as_noise():
    run = {**_SAMPLE_RUN, "path": ".github/workflows/main-ghcr-publish.yml"}
    job = _zero_step_job(name="publish / docker-push", runner_name=None)

    def forbid(*_args, **_kwargs):
        raise AssertionError("job_annotations must not be called")

    assert _run_health(_one_run_pages(run, job), forbid) == 1


def test_ghcr_non_push_job_still_fails():
    run = {**_SAMPLE_RUN, "path": ".github/workflows/main-ghcr-publish.yml"}
    job = _zero_step_job(id=99, name="docker-publish-gate", runner_name=None)
    assert _run_health(_one_run_pages(run, job), []) == 1


@pytest.mark.parametrize(
    ("detail", "recoverable"),
    [
        ("TLS handshake timeout", True),
        ("read tcp: connection reset by peer", True),
        ("An existing connection was forcibly closed by the remote host.", True),
        ("gh: Server Error (HTTP 502)", True),
        ("HTTP 403", False),
    ],
)
def test_api_read_only_retries_transient_connection_failures(
    monkeypatch, detail, recoverable
):
    monkeypatch.setattr(check_actions_health.time, "sleep", lambda _: None)
    error = subprocess.CalledProcessError(1, "gh", stderr=detail)
    success = subprocess.CompletedProcess("gh", 0, stdout="[]")
    with patch.object(subprocess, "run", side_effect=[error, success]) as run:
        if recoverable:
            assert check_actions_health.api_pages("repos/o/r/actions/runs") == []
            assert run.call_count == 2
        else:
            with pytest.raises(subprocess.CalledProcessError):
                check_actions_health.api_pages("repos/o/r/actions/runs")
            assert run.call_count == 1
