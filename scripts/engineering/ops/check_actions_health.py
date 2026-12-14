#!/usr/bin/env python3
"""Report failed GitHub Actions jobs that never started a step."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import batched
from threading import Lock
from urllib.parse import urlencode

_RUN_SEARCH_LIMIT = 1000
_API_WORKERS = 8
_API_START = Lock()
_TRANSIENT_READ_ERRORS = (
    "tls handshake timeout",
    "connection reset by peer",
    "connection was forcibly closed",
    "http 502",
    "http 503",
    "http 504",
)
_BILLING_ANNOTATION = "account locked due to a billing issue"
_ENVIRONMENT_PROTECTION_ANNOTATIONS = (
    "is not allowed to deploy",
    "didn't satisfy other protection rules",
)
_FAILED_SUITES_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) {
    id
    ... on CheckSuite {
      checkRuns(first: 1, filterBy: {checkType: LATEST, conclusions: [FAILURE]}) {
        totalCount
      }
    }
  }
}
"""


def github_read(args: list[str], body: str | None = None) -> str:
    for attempt in range(3):
        # Space request starts even when multiple workers are available.
        with _API_START:
            time.sleep(0.12)
        try:
            return subprocess.run(
                ["gh", "api", *args],
                input=body,
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or "").lower()
            if attempt == 2 or not any(
                reason in detail for reason in _TRANSIENT_READ_ERRORS
            ):
                raise
            time.sleep(2**attempt)
    raise AssertionError("GitHub read attempts exhausted")


def api_pages(endpoint: str) -> list[dict]:
    return json.loads(github_read(["--paginate", "--slurp", endpoint]))


def parse_time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (
        result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)
    )


def is_failed_job(
    job: dict, created_at: datetime, start: datetime, end: datetime
) -> bool:
    if job["conclusion"] != "failure" or job["steps"]:
        return False
    completed_at = job.get("completed_at")
    return created_at >= start or bool(
        completed_at and start <= parse_time(completed_at) < end
    )


def runs_in_window(repo: str, lower: datetime, upper: datetime) -> list[dict]:
    created = f"{lower.isoformat()}..{upper.isoformat()}"
    endpoint = f"repos/{repo}/actions/runs?{urlencode({'created': created})}"
    pages = api_pages(f"{endpoint}&per_page=100")
    if not pages:
        return []
    count = pages[0]["total_count"]
    if count > _RUN_SEARCH_LIMIT:
        half_seconds = int((upper - lower).total_seconds()) // 2
        if not half_seconds:
            raise ValueError(
                "GitHub Actions run search exceeds its limit within one second"
            )
        middle = lower + timedelta(seconds=half_seconds)
        return runs_in_window(repo, lower, middle) + runs_in_window(repo, middle, upper)

    runs = {run["id"]: run for page in pages for run in page["workflow_runs"]}
    if len(runs) != count:
        raise ValueError("GitHub Actions run search returned an incomplete page set")
    # GitHub treats both endpoints as inclusive. Use half-open intervals locally.
    return [
        run for run in runs.values() if lower <= parse_time(run["created_at"]) < upper
    ]


def suites_without_failed_checks(suite_ids: tuple[str, ...]) -> set[str]:
    payload = json.dumps(
        {"query": _FAILED_SUITES_QUERY, "variables": {"ids": suite_ids}}
    )
    response = json.loads(github_read(["graphql", "--input", "-"], payload))
    if response.get("errors"):
        raise ValueError("GitHub Actions check-suite query returned errors")
    return {
        node["id"]
        for node in response["data"]["nodes"]
        if node and node.get("checkRuns", {}).get("totalCount") == 0
    }


def job_annotations(repo: str, job_id: int) -> list[dict]:
    # `--paginate` merges annotation pages into one array. `--slurp` nests pages.
    payload = github_read(
        ["--paginate", f"repos/{repo}/check-runs/{job_id}/annotations"]
    )
    annotations = json.loads(payload)
    if not isinstance(annotations, list):
        raise ValueError("check-run annotations response is not a list")
    return annotations


def _annotation_messages(annotations: list[dict]) -> list[str]:
    messages = []
    for item in annotations:
        if not isinstance(item, dict):
            raise ValueError("check-run annotation is not an object")
        messages.append(str(item.get("message") or ""))
    return messages


def _environment_protection_only(messages: list[str]) -> bool:
    nonempty = [message for message in messages if message.strip()]
    return bool(nonempty) and all(
        any(marker in message for marker in _ENVIRONMENT_PROTECTION_ANNOTATIONS)
        for message in nonempty
    )


def _ghcr_queue_overflow(run: dict, job: dict, messages: list[str]) -> bool:
    name = str(job.get("name") or "")
    docker_push = name == "docker-push" or name.endswith("/ docker-push")
    return (
        str(run.get("path") or "").endswith("main-ghcr-publish.yml")
        and docker_push
        and job.get("runner_name") in (None, "")
        and not job.get("steps")
        and not any(message.strip() for message in messages)
    )


def _expected_zero_step_noise(run: dict, job: dict, messages: list[str] | None) -> bool:
    # A billing annotation remains a failure. Unread annotations are not noise.
    if messages is None or any(_BILLING_ANNOTATION in message for message in messages):
        return False
    return _environment_protection_only(messages) or _ghcr_queue_overflow(
        run, job, messages
    )


def run_has_failed_job(repo: str, start: datetime, end: datetime, run: dict) -> bool:
    created_at = parse_time(run["created_at"])
    jobs_pages = api_pages(
        f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100&filter=latest"
    )
    for jobs_page in jobs_pages:
        for job in jobs_page["jobs"]:
            if not is_failed_job(job, created_at, start, end):
                continue
            job_id = job.get("id")
            messages = (
                _annotation_messages(job_annotations(repo, job_id))
                if job_id is not None
                else None
            )
            if not _expected_zero_step_noise(run, job, messages):
                return True
    return False


def failed_runs(
    repo: str, start: datetime, end: datetime, scan_start: datetime
) -> set[int]:
    runs = runs_in_window(repo, scan_start, end)
    # Use job check conclusions, including failures tolerated by the workflow.
    suite_ids = sorted(
        {suite for run in runs if (suite := run.get("check_suite_node_id"))}
    )
    with ThreadPoolExecutor(max_workers=_API_WORKERS) as pool:
        healthy = set().union(
            *pool.map(suites_without_failed_checks, batched(suite_ids, 100))
        )
        candidates = [
            run for run in runs if run.get("check_suite_node_id") not in healthy
        ]
        print(
            f"Found {len(runs)} workflow runs; checking job steps for {len(candidates)}.",
            flush=True,
        )
        check_run = partial(run_has_failed_job, repo, start, end)
        failures = set()
        for batch in batched(candidates, _API_WORKERS):
            failures.update(
                run["id"]
                for run, failed in zip(batch, pool.map(check_run, batch), strict=True)
                if failed
            )
        return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", help="UTC start date or timestamp (inclusive)")
    parser.add_argument("--until", help="UTC end date or timestamp (exclusive)")
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/repository; defaults to gh repository",
    )
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    since = args.since or (now - timedelta(hours=24)).isoformat(timespec="seconds")
    until = args.until or now.isoformat(timespec="seconds")
    try:
        start = parse_time(since)
        end = parse_time(until)
        if start >= end:
            parser.error("--since must be earlier than --until")
        repo = (
            args.repo
            or subprocess.run(
                [
                    "gh",
                    "repo",
                    "view",
                    "--json",
                    "nameWithOwner",
                    "--jq",
                    ".nameWithOwner",
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        )
        # Default scans overlap completion windows by a day, and look back
        # another day for runs queued before that window. Explicit ranges stay exact.
        if args.since is None:
            start -= timedelta(hours=24)
            scan_start = start - timedelta(hours=24)
        else:
            scan_start = start
        failed = failed_runs(repo, start, end, scan_start)
        if failed:
            print(
                "Failed runs with zero-step jobs: "
                + ", ".join(map(str, sorted(failed)))
            )
            return 1
        print(
            f"No failed zero-step jobs found between {start.isoformat()} and {end.isoformat()}."
        )
        return 0
    except (
        subprocess.CalledProcessError,
        ValueError,
        KeyError,
        json.JSONDecodeError,
    ) as exc:
        detail = (
            exc.stderr.strip()
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr
            else str(exc)
        )
        print(f"Actions health check failed: {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
