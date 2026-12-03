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
