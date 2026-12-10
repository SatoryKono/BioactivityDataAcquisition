"""Measure duplicate push and pull_request runs of one path-filtered workflow.

Issue #14049 asks for a reproducible registry of dedup candidates before any
trigger condition changes. This module collects GitHub Actions run metadata,
pairs the push and the pull_request lanes that ran for the same head commit
and compares the effective inputs of both lanes: the real checkout commit and
tree, the workflow version that ran, and the executed job set.

The module never changes trigger conditions and never skips a job. Every
comparison fails closed: a failed API call, a truncated file list, a missing
checkout or an unknown path filter never produces a duplicate verdict and
never suppresses a lane. The decision it supports (Go or No-Go) and the
minimal rule itself live in a separate pull request, as the issue requires.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import fnmatch
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

REPOSITORY = "SatoryKono/BioactivityDataAcquisition"
WORKFLOW = ".github/workflows/dashboard-adaptive-profile.yml"
EVENTS = ("push", "pull_request")
DEFAULT_JSON = Path("reports/quality/dashboard-adaptive-profile-duplicate-runs.json")
DEFAULT_MD = Path("reports/quality/dashboard-adaptive-profile-duplicate-runs.md")
CHECKOUT_RE = re.compile(r"HEAD is now at ([0-9a-f]{7,40})")
MERGE_RE = re.compile(r"Merge ([0-9a-f]{40}) into ([0-9a-f]{40})")
FETCH_RE = re.compile(r"origin \+([0-9a-f]{40})")
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
CHECKOUT_COMMAND = "git log -1 --format=%H"
COMPARE_FILE_LIMIT = 300
COMPARISON_SCHEMA_VERSION = 4
PR_NO_RESULT = frozenset(
    {"action_required", "cancelled", "skipped", "stale", "timed_out"}
)
PR_USABLE_RESULT = frozenset({"success", "failure", "neutral"})
# Names the push guard can suppress; both geometry matrix profiles included.
REQUIRED_SKIP_JOB_NAMES = frozenset(
    {
        "Adaptive table source and bundle",
        "Adaptive profile + scenes parity",
        "Dashboard geometry (canonical)",
        "Dashboard geometry (adaptive)",
    }
)
MAX_RETRY_WAIT_SECONDS = 900.0
RATE_LIMIT_STATUS = frozenset({429})
_API_READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    urllib.error.HTTPError,
    http.client.HTTPException,
)


class _SameOriginAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Keep the token on api.github.com and drop it for other hosts."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        if (
            urllib.parse.urlsplit(newurl).netloc
            != urllib.parse.urlsplit(req.full_url).netloc
        ):
            redirected.remove_header("Authorization")
        return redirected


def _is_rate_limited(error: urllib.error.HTTPError) -> bool:
    """Return True when a GitHub error is a rate limit and not a denial.

    A plain 403 is an authorization failure: retrying it only burns the
    request budget and delays the whole collection.
    """
    if error.code in RATE_LIMIT_STATUS:
        return True
    headers: Any = error.headers or {}
    if error.code != 403:
        return False
    remaining = headers.get("X-RateLimit-Remaining")
    if isinstance(remaining, str) and remaining.strip() == "0":
        return True
    return bool(headers.get("Retry-After"))


def _retry_delay(error: urllib.error.HTTPError, attempt: int) -> float:
    """Return the wait before one retry of a rate-limited request."""
    headers = error.headers
    retry_after = headers.get("Retry-After") if headers else None
    if retry_after and retry_after.isdigit():
        return min(float(retry_after), MAX_RETRY_WAIT_SECONDS)
    reset = headers.get("X-RateLimit-Reset") if headers else None
    if reset and reset.isdigit():
        wait = float(int(reset) - time.time()) + 5.0
        return max(1.0, min(wait, MAX_RETRY_WAIT_SECONDS))
    return min(60.0 * (attempt + 1), MAX_RETRY_WAIT_SECONDS)


def _request_retry_delay(
    error: OSError | http.client.HTTPException, path: str, attempt: int, waited: float
) -> float | None:
    """Return a retry delay within the shared request budget."""
    if isinstance(error, urllib.error.HTTPError):
        if not _is_rate_limited(error):
            return None
        delay = _retry_delay(error, attempt)
        label = str(error.code)
    else:
        delay = min(5.0 * (attempt + 1), 60.0)
        label = str(error)
    if waited + delay > MAX_RETRY_WAIT_SECONDS:
        if isinstance(error, urllib.error.HTTPError):
            print(
                f"[retry] {label} on {path}; retry budget exhausted",
                file=sys.stderr,
                flush=True,
            )
        return None
    print(
        f"[retry] {label} on {path}; sleeping {delay:.0f}s", file=sys.stderr, flush=True
    )
    return delay


def _request(
    path: str,
    *,
    raw: bool = False,
    repository: str = REPOSITORY,
    attempts: int = 8,
) -> Any:
    """Read one GitHub API resource; transport failures fail closed."""
    url = f"https://api.github.com/repos/{repository}/{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "BioETL-duplicate-run-coverage",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_SameOriginAuthRedirectHandler())
    waited = 0.0
    for attempt in range(attempts):
        try:
            with opener.open(request, timeout=90) as response:
                payload = response.read()
        except (OSError, http.client.HTTPException) as error:
            if attempt == attempts - 1:
                raise
            delay = _request_retry_delay(error, path, attempt, waited)
            if delay is None:
                raise
            waited += delay
            time.sleep(delay)
            continue
        if raw:
            return payload.decode("utf-8", errors="replace")
        return json.loads(payload)
    raise RuntimeError(f"unreachable retry state for {path}")


def _workflow_slug(workflow: str) -> str:
    """Return the workflow file name accepted by the Actions API."""
    return workflow.rsplit("/", 1)[-1]


def list_runs(
    workflow: str,
    event: str,
    *,
    created_from: str,
    created_to: str,
    repository: str = REPOSITORY,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """List every run of one workflow event inside the requested window."""
    runs: list[dict[str, Any]] = []
    page = 1
    while page <= 20:
        query = urllib.parse.urlencode(
            {
                "event": event,
                "created": f"{created_from}..{created_to}",
                "per_page": 100,
                "page": page,
            }
        )
        payload = _request(
            f"actions/workflows/{_workflow_slug(workflow)}/runs?{query}",
            repository=repository,
        )
        batch = payload.get("workflow_runs", [])
        runs.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    if limit is not None:
        runs = runs[:limit]
    return runs


def run_jobs(run_id: int, *, repository: str = REPOSITORY) -> list[dict[str, Any]]:
    """Read the executed job set of one run."""
    payload = _request(
        f"actions/runs/{run_id}/jobs?per_page=100", repository=repository
    )
    return [
        {
            "id": int(job["id"]),
            "name": job.get("name"),
            "conclusion": job.get("conclusion"),
            "started_at": job.get("started_at"),
            "completed_at": job.get("completed_at"),
            "steps": len(job.get("steps", [])),
        }
        for job in payload.get("jobs", [])
    ]


def _checkout_candidates(lines: list[str]) -> list[str]:
    """Collect SHA tokens printed immediately after a checkout command."""
    candidates: list[str] = []
    for index, line in enumerate(lines):
        if CHECKOUT_COMMAND not in line:
            continue
        for follow in lines[index + 1 : index + 4]:
            token = follow.strip().rsplit(" ", 1)[-1]
            if FULL_SHA_RE.match(token):
                candidates.append(token)
                break
    return candidates


def _checkout_sha_from_log(text: str, expected_sha: str | None) -> str | None:
    """Return the commit a checkout step really produced."""
    candidates = _checkout_candidates(text.splitlines())
    if expected_sha and any(
        candidate.startswith(expected_sha) for candidate in candidates
    ):
        return expected_sha
    if candidates:
        return candidates[0]
    for pattern in (CHECKOUT_RE, FETCH_RE):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def checkout_from_log(
    job_id: int,
    *,
    expected_sha: str | None = None,
    repository: str = REPOSITORY,
    strict: bool = False,
) -> dict[str, Any]:
    """Read the commit a job really checked out from the checkout step log.

    When strict is True, only accept SHAs printed immediately after the
    checkout command. Fetch/reset lines elsewhere in the job log are ignored
    so a decide path cannot treat arbitrary output as proof of checkout.
    """
    text = _request(f"actions/jobs/{job_id}/logs", raw=True, repository=repository)
    merge = MERGE_RE.search(text)
    if strict:
        candidates = _checkout_candidates(text.splitlines())
        checkout_sha: str | None = None
        if expected_sha and any(
            candidate.startswith(expected_sha) or expected_sha.startswith(candidate)
            for candidate in candidates
        ):
            checkout_sha = expected_sha
        elif candidates:
            checkout_sha = candidates[0]
    else:
        checkout_sha = _checkout_sha_from_log(text, expected_sha)
    return {
        "checkout_sha": checkout_sha,
        "merge_head": merge.group(1) if merge else None,
        "merge_base": merge.group(2) if merge else None,
    }


def commit_tree(sha: str, *, repository: str = REPOSITORY) -> str | None:
    """Return the tree of a commit; the checkout identity of one lane."""
    payload = _request(f"commits/{sha}", repository=repository)
    tree = payload.get("commit", {}).get("tree", {}).get("sha")
    return tree if isinstance(tree, str) else None


def workflow_version(
    sha: str, workflow: str, *, repository: str = REPOSITORY
) -> dict[str, Any]:
    """Return the workflow version that ran at one checkout, with its inputs."""
    payload = _request(f"contents/{workflow}?ref={sha}", repository=repository)
    encoded = payload.get("content", "")
    body = base64.b64decode(encoded).decode("utf-8", errors="replace")
    digest = hashlib.sha256(body.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    document = yaml.safe_load(body) or {}
    permissions = document.get("permissions")
    jobs = document.get("jobs") or {}
    needs = {
        name: list((job or {}).get("needs") or [])
        for name, job in jobs.items()
        if isinstance(job, dict)
    }
    return {
        "sha256": digest,
        "paths": _workflow_paths(body),
        "permissions": permissions,
        "needs": needs,
    }


def _workflow_paths(body: str) -> list[str]:
    """Extract the consumed path filters of a workflow definition."""
    document = yaml.safe_load(body) or {}
    triggers = document.get("on", document.get(True, {})) or {}
    paths: list[str] = []
    for event in EVENTS:
        block = triggers.get(event) or {}
        for pattern in block.get("paths", []) or []:
            if isinstance(pattern, str) and pattern not in paths:
                paths.append(pattern)
    return paths


def path_matches(path: str, patterns: list[str]) -> bool:
    """Return True when a changed path is an input of the workflow."""
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern):
            return True
        if pattern.endswith("/**") and path.startswith(pattern[:-2]):
            return True
    return False


def minutes(start: str | None, end: str | None) -> float:
    """Return the wall time between two ISO timestamps in minutes."""
    if not start or not end:
        return 0.0
    first = datetime.fromisoformat(start.replace("Z", "+00:00"))
    second = datetime.fromisoformat(end.replace("Z", "+00:00"))
    return max(0.0, (second - first).total_seconds() / 60.0)


def _run_minutes(run: dict[str, Any]) -> float:
    """Return the summed runner time of one run."""
    return sum(
        minutes(job.get("started_at"), job.get("completed_at"))
        for job in run.get("jobs", [])
    )


def _wall_minutes(run: dict[str, Any]) -> float:
    """Return the wall time of one run."""
    return minutes(
        run.get("run_started_at") or run.get("created_at"), run.get("updated_at")
    )


def _run_completed_at(run: dict[str, Any]) -> str | None:
    """Return the moment the run finished."""
    stamps = [
        str(job["completed_at"])
        for job in run.get("jobs", [])
        if isinstance(job.get("completed_at"), str)
    ]
    if stamps:
        return max(stamps)
    updated = run.get("updated_at")
    return str(updated) if isinstance(updated, str) else None


def changed_files(
    base_sha: str, head_sha: str, *, repository: str = REPOSITORY
) -> list[dict[str, str | None]]:
    """Return the files that differ between two checked-out trees.

    A rename keeps both names: the old path is an input of the workflow too
    when the new path is one.
    """
    payload = _request(f"compare/{base_sha}...{head_sha}", repository=repository)
    files: list[dict[str, str | None]] = []
    for item in payload.get("files", []):
        name = item.get("filename")
        if not isinstance(name, str):
            continue
        previous = item.get("previous_filename")
        files.append(
            {
                "filename": name,
                "previous_filename": previous if isinstance(previous, str) else None,
            }
        )
    return files


def _changed_paths(files: list[dict[str, str | None]]) -> list[str]:
    """Return the changed path names of one comparison."""
    return sorted(
        {str(item["filename"]) for item in files if item.get("filename") is not None}
    )


def _renamed_paths(files: list[dict[str, str | None]]) -> list[str]:
    """Return the renames of one comparison, old path first."""
    renames = [
        f"{item['previous_filename']} -> {item['filename']}"
        for item in files
        if isinstance(item.get("previous_filename"), str)
        and isinstance(item.get("filename"), str)
    ]
    return sorted(renames)


def _relevant_paths(
    files: list[dict[str, str | None]], patterns: list[str]
) -> list[str]:
    """Return the changed paths consumed by the workflow, renames included."""
    relevant: set[str] = set()
    for item in files:
        for name in (item.get("filename"), item.get("previous_filename")):
            if isinstance(name, str) and path_matches(name, patterns):
                relevant.add(name)
    return sorted(relevant)


def _changed_files_or_error(
    base_sha: str, head_sha: str, *, repository: str = REPOSITORY
) -> tuple[list[dict[str, str | None]] | None, str | None]:
    """Return the changed files of one comparison and its failure marker.

    A failed comparison returns no files at all: the caller must keep the
    lane instead of assuming that nothing differs.
    """
    try:
        return changed_files(base_sha, head_sha, repository=repository), None
    except (
        OSError,
        ValueError,
        KeyError,
        urllib.error.HTTPError,
        http.client.HTTPException,
    ) as error:
        return None, f"{type(error).__name__}: {error}"


def _head_repository(run: dict[str, Any]) -> str | None:
    """Return the owning repository of the head commit of one run."""
    head_repo = run.get("head_repository") or run.get("head_repo")
    if isinstance(head_repo, str):
        return head_repo
    if isinstance(head_repo, dict):
        full_name = head_repo.get("full_name")
        return full_name if isinstance(full_name, str) else None
    return None


def _run_record(run: dict[str, Any]) -> dict[str, Any]:
    """Return the run identity fields shared by both lanes."""
    return {
        "id": int(run["id"]),
        "event": run["event"],
        "head_sha": run["head_sha"],
        "head_branch": run.get("head_branch"),
        "head_repository": _head_repository(run),
        "attempt": run.get("run_attempt") or run.get("attempt"),
        "conclusion": run.get("conclusion"),
        "created_at": run.get("created_at"),
        "run_started_at": run.get("run_started_at"),
        "updated_at": run.get("updated_at"),
    }


def collect_run(
    run: dict[str, Any], workflow: str, *, repository: str = REPOSITORY
) -> dict[str, Any]:
    """Collect one run with its jobs, real checkout and workflow version."""
    run_id = int(run["id"])
    jobs = run_jobs(run_id, repository=repository)
    expected_sha = run.get("head_sha")
    checkout: dict[str, Any] = {}
    for job in jobs:
        try:
            checkout = checkout_from_log(
                int(job["id"]), expected_sha=expected_sha, repository=repository
            )
        except (
            OSError,
            ValueError,
            KeyError,
            urllib.error.HTTPError,
            http.client.HTTPException,
        ):
            continue
        if checkout.get("checkout_sha"):
            break
    entry = _run_record(run)
    entry.update(
        {
            "checkout_sha": checkout.get("checkout_sha"),
            "merge_head": checkout.get("merge_head"),
            "merge_base": checkout.get("merge_base"),
            "jobs": jobs,
        }
    )
    checkout_sha = entry["checkout_sha"]
    if checkout_sha:
        entry["tree"] = commit_tree(checkout_sha, repository=repository)
        version = workflow_version(checkout_sha, workflow, repository=repository)
        entry["workflow_sha256"] = version["sha256"]
        entry["workflow_paths"] = version["paths"]
        entry["workflow_permissions"] = version["permissions"]
        entry["workflow_needs"] = version["needs"]
    return entry


def _workflow_versions(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return the distinct workflow versions seen in a snapshot."""
    versions: dict[str, Any] = {}
    for run in snapshot.get("runs", []):
        digest = run.get("workflow_sha256")
        paths = run.get("workflow_paths")
        if isinstance(digest, str) and isinstance(paths, list):
            versions[digest] = {
                "paths": paths,
                "permissions": run.get("workflow_permissions"),
                "needs": run.get("workflow_needs"),
            }
    return versions


def _pair_key(run: dict[str, Any]) -> str:
    """Return the pairing key of one run."""
    return str(run["head_sha"])


def _pair_runs(
    runs: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[int]]:
    """Return the push/pull_request candidate pairs and unpaired push runs."""
    by_sha: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        by_sha.setdefault(_pair_key(run), []).append(run)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    unpaired_push: list[int] = []
    for head_sha in sorted(by_sha):
        entries = by_sha[head_sha]
        pushes = [item for item in entries if item["event"] == "push"]
        prs = [item for item in entries if item["event"] == "pull_request"]
        if not prs:
            unpaired_push.extend(int(item["id"]) for item in pushes)
            continue
        for push in pushes:
            for pr in prs:
                pairs.append((push, pr))
    return pairs, unpaired_push


def _comparison_key(push: dict[str, Any], pr: dict[str, Any]) -> str:
    """Return the comparison key of one candidate pair."""
    return f"{push.get('checkout_sha')}...{pr.get('checkout_sha')}"


def _lane_filters(push: dict[str, Any], pr: dict[str, Any]) -> list[str]:
    """Return the path filters consumed by the pair."""
    for lane in (pr, push):
        paths = lane.get("workflow_paths")
        if isinstance(paths, list) and paths:
            return list(paths)
    return []


def _comparison_cache_path(cache_dir: Path, key: str) -> Path:
    """Return the cache file of one pair comparison."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return cache_dir / "comparisons" / f"{digest}.json"


def _comparison_cache_key(
    push: dict[str, Any], pr: dict[str, Any], filters: list[str]
) -> str:
    """Return the cache key of one pair comparison, filters included."""
    return f"{_comparison_key(push, pr)}|{'|'.join(sorted(filters))}"


def _lane_verdict(
    *,
    filters: list[str],
    identical: bool,
    files: list[dict[str, str | None]] | None,
) -> tuple[str, str, str]:
    """Return the verdict, the rule decision and the basis of one lane difference.

    The verdict classifies the pair for the registry. The rule decision is
    deliberately stricter: the path filters of the workflow are not the whole
    set of consumed inputs, so a pair whose trees differ is never a proven
    duplicate even when every differing file sits outside the filters. The
    historical registry evaluates the run-specific eligibility separately.
    """
    if not filters:
        return "unknown", "unique", "no_path_filters"
    if identical:
        return "identical_tree", "duplicate", "identical_tree"
    if files is None:
        return "unknown", "unique", "lane_diff_unavailable"
    if len(files) >= COMPARE_FILE_LIMIT:
        return "unknown", "unique", "lane_diff_truncated"
    if _relevant_paths(files, filters):
        return "distinct_inputs", "unique", "lane_diff"
    return "equivalent_inputs", "unique", "lane_diff_outside_filters"


def _diff_fields(
    prefix: str,
    status: str,
    files: list[dict[str, str | None]] | None,
    error: str | None,
    filters: list[str],
) -> dict[str, Any]:
    """Render the file evidence common to lane and pull-request comparisons."""
    if files is not None and len(files) >= COMPARE_FILE_LIMIT:
        status = "truncated"
    changes = files or []
    return {
        f"{prefix}_changed_files": _changed_paths(changes),
        f"{prefix}_renamed_files": _renamed_paths(changes),
        f"{prefix}_relevant_files": _relevant_paths(changes, filters),
        f"{prefix}_diff_status": status,
        f"{prefix}_diff_error": error,
    }


def _lane_difference(
    push_sha: str | None,
    pr_sha: str | None,
    identical: bool,
    filters: list[str],
    repository: str,
) -> tuple[str, list[dict[str, str | None]] | None, str | None]:
    """Read the effective tree difference when both lane identities are known."""
    if not filters:
        return "skipped_no_filters", None, None
    if not push_sha or not pr_sha:
        return "skipped_no_checkout", None, None
    if identical:
        return "identical_tree", None, None
    files, error = _changed_files_or_error(push_sha, pr_sha, repository=repository)
    return ("compared" if files is not None else "unavailable"), files, error


def _compare_pair(
    push: dict[str, Any],
    pr: dict[str, Any],
    *,
    filters: list[str],
    repository: str = REPOSITORY,
) -> dict[str, Any]:
    """Compare the two lanes of one candidate pair."""
    push_tree = push.get("tree")
    identical = bool(push_tree) and push_tree == pr.get("tree")
    status, files, error = _lane_difference(
        push.get("checkout_sha"), pr.get("checkout_sha"), identical, filters, repository
    )
    verdict, decision, basis = _lane_verdict(
        filters=filters, identical=identical, files=files
    )
    rule_base, rule_head = pr.get("merge_base"), pr.get("head_sha")
    if filters and rule_base and rule_head:
        pr_files, pr_error = _changed_files_or_error(
            rule_base, rule_head, repository=repository
        )
        pr_status = "compared" if pr_files is not None else "unavailable"
    else:
        pr_status, pr_files, pr_error = "no_base", None, None
    return {
        "schema_version": COMPARISON_SCHEMA_VERSION,
        **_diff_fields("lane", status, files, error, filters),
        **_diff_fields("pr", pr_status, pr_files, pr_error, filters),
        "rule_decision": decision,
        "rule_basis": basis,
        "path_filters": filters,
        "verdict": verdict,
    }


def _comparison_failed(entry: dict[str, Any]) -> bool:
    """Return True when a comparison carries a temporary API failure.

    A failed comparison is never cached: the next collection has to ask the
    API again, otherwise a pair stays unverified forever after a transient
    outage.
    """
    return (
        entry.get("lane_diff_status") == "unavailable"
        or entry.get("pr_diff_status") == "unavailable"
    )


def collect_comparisons(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    repository: str = REPOSITORY,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare the two lanes of every candidate pair.

    Two independent comparisons are recorded for every pair. The lane
    comparison lists the files that differ between the two checked-out trees;
    that is the difference the deduplication rule has to judge. The pull
    request comparison lists the files the pull request carries against its
    base; it explains why the pull request lane ran at all.
    """
    comparisons: dict[str, Any] = {}
    for push, pr in pairs:
        key = _comparison_key(push, pr)
        filters = _lane_filters(push, pr)
        cache_file = (
            _comparison_cache_path(cache_dir, _comparison_cache_key(push, pr, filters))
            if cache_dir is not None
            else None
        )
        if cache_file is not None and cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("schema_version") == COMPARISON_SCHEMA_VERSION
                and not _comparison_failed(cached)
            ):
                comparisons[key] = cached
                continue
        entry = _compare_pair(push, pr, filters=filters, repository=repository)
        comparisons[key] = entry
        if cache_file is not None and not _comparison_failed(entry):
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(entry, indent=1) + "\n", encoding="utf-8", newline="\n"
            )
    return comparisons


def open_pull_requests(
    head_sha: str, *, repository: str = REPOSITORY
) -> list[dict[str, Any]]:
    """Return the open pull requests whose head commit is the given SHA."""
    matches: list[dict[str, Any]] = []
    page = 1
    while page <= 20:
        query = urllib.parse.urlencode(
            {
                "state": "open",
                "per_page": 100,
                "page": page,
                "sort": "updated",
                "direction": "desc",
            }
        )
        payload = _request(f"pulls?{query}", repository=repository)
        batch = payload if isinstance(payload, list) else payload.get("items", [])
        for pull in batch:
            head = pull.get("head") or {}
            if head.get("sha") == head_sha:
                matches.append(pull)
        if len(batch) < 100:
            break
        page += 1
    return matches


def _path_filters_at(
    sha: str, workflow: str, *, repository: str = REPOSITORY
) -> list[str]:
    """Return the path filters consumed by the workflow at one checkout."""
    version = workflow_version(sha, workflow, repository=repository)
    paths = version.get("paths")
    return list(paths) if isinstance(paths, list) else []


def _pull_head_repository(pull: dict[str, Any]) -> str | None:
    """Return the repository that owns the head commit of one pull request."""
    head = pull.get("head") or {}
    repo = head.get("repo")
    if isinstance(repo, dict):
        full_name = repo.get("full_name")
        return full_name if isinstance(full_name, str) else None
    return None


def _pull_base_sha(pull: dict[str, Any]) -> str | None:
    """Return the base commit of one pull request."""
    base = pull.get("base") or {}
    sha = base.get("sha")
    return sha if isinstance(sha, str) else None


def _pull_merge_ref_sha(number: int, *, repository: str = REPOSITORY) -> str | None:
    """Return the commit of the current test merge of one pull request."""
    try:
        payload = _request(f"git/ref/pull/{number}/merge", repository=repository)
    except (
        OSError,
        ValueError,
        KeyError,
        urllib.error.HTTPError,
        http.client.HTTPException,
    ):
        return None
    obj = payload.get("object") or {}
    sha = obj.get("sha")
    if not isinstance(sha, str):
        return None
    return str(sha)


def _pr_result_unavailable(conclusion: str) -> bool:
    """Return True when a PR lane did not leave a usable terminal result.

    Non-terminal statuses such as in_progress keep the push lane: the PR
    lane has not finished checking anything yet.
    """
    if conclusion.startswith("unknown") or conclusion in PR_NO_RESULT:
        return True
    return conclusion not in PR_USABLE_RESULT


def observed_pull_request_runs(
    head_sha: str, workflow: str, *, repository: str = REPOSITORY
) -> list[dict[str, Any]] | None:
    """Return the pull request runs seen for one head commit.

    None means the Actions API could not be read: the caller keeps the push
    lane. An empty list means no PR lane has started for that head yet.
    """
    query = urllib.parse.urlencode(
        {"event": "pull_request", "head_sha": head_sha, "per_page": 100}
    )
    try:
        payload = _request(
            f"actions/workflows/{_workflow_slug(workflow)}/runs?{query}",
            repository=repository,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        urllib.error.HTTPError,
        http.client.HTTPException,
    ):
        return None
    runs: list[dict[str, Any]] = []
    for run in payload.get("workflow_runs", []):
        run_id = run.get("id")
        if not isinstance(run_id, int):
            continue
        runs.append(
            {
                "id": run_id,
                "conclusion": str(
                    run.get("conclusion") or run.get("status") or "unknown"
                ),
                "head_sha": run.get("head_sha"),
            }
        )
    return runs


def observed_pull_request_conclusions(
    head_sha: str, workflow: str, *, repository: str = REPOSITORY
) -> list[str]:
    """Return the conclusions of the pull request lanes seen for one head commit.

    An unreadable answer is reported as unknown: the caller keeps the push
    lane when the pull request lane did not produce a result.
    """
    runs = observed_pull_request_runs(head_sha, workflow, repository=repository)
    if runs is None:
        return ["unknown: HTTPError"]
    return [str(run["conclusion"]) for run in runs]


def _missing_successful_heavy_jobs(jobs: list[dict[str, Any]]) -> list[str]:
    """Return suppressed heavy job names that did not succeed in this run."""
    succeeded = {
        name
        for job in jobs
        if isinstance((name := job.get("name")), str)
        and job.get("conclusion") == "success"
    }
    return sorted(REQUIRED_SKIP_JOB_NAMES - succeeded)


def observed_run_tree(
    run_id: int,
    *,
    expected_sha: str | None = None,
    repository: str = REPOSITORY,
) -> str | None:
    """Return the tree a workflow run really checked out, or None if unknown."""
    try:
        jobs = run_jobs(run_id, repository=repository)
    except _API_READ_ERRORS:
        return None
    for job in jobs:
        job_id = job.get("id")
        if not isinstance(job_id, int):
            continue
        try:
            checkout = checkout_from_log(
                job_id,
                expected_sha=expected_sha,
                repository=repository,
                strict=True,
            )
        except _API_READ_ERRORS:
            continue
        checkout_sha = checkout.get("checkout_sha")
        if not isinstance(checkout_sha, str) or not checkout_sha:
            continue
        try:
            tree = commit_tree(checkout_sha, repository=repository)
        except _API_READ_ERRORS:
            continue
        if isinstance(tree, str) and tree:
            return tree
    return None


def _observed_runs_cover_tree(
    observed_runs: list[dict[str, Any]],
    head_sha: str,
    head_tree: str,
    *,
    repository: str,
) -> str | None:
    """Explain why the observed PR runs do not cover the push tree.

    Returns None when every listed success run has a readable checkout tree
    and at least one of those runs both matches the push tree and succeeded
    for every suppressed heavy job (including both geometry matrix profiles).
    An unreadable tree among the listed runs keeps the push lane.
    """
    matched = False
    job_gap: list[str] | None = None
    for run in observed_runs:
        run_id = int(run["id"])
        try:
            jobs = run_jobs(run_id, repository=repository)
        except _API_READ_ERRORS:
            return (
                "the checkout tree of the observed pull request lane could not be read"
            )
        missing = _missing_successful_heavy_jobs(jobs)
        tree = observed_run_tree(run_id, expected_sha=head_sha, repository=repository)
        if tree is None:
            return (
                "the checkout tree of the observed pull request lane could not be read"
            )
        if missing:
            job_gap = missing
            continue
        if tree == head_tree:
            matched = True
    if matched:
        return None
    if job_gap is not None:
        return (
            "no observed pull request lane succeeded for every suppressed "
            f"heavy job: {', '.join(job_gap)}"
        )
    return "no observed pull request lane checked out the push tree"


def _decision(
    head_sha: str,
    *,
    decision: str,
    reason: str,
    mode: str,
    path_filters: list[str],
    duplicate_pr: int | None = None,
    duplicate_pr_head_repo: str | None = None,
    merge_sha: str | None = None,
    head_tree: str | None = None,
    merge_tree: str | None = None,
    changed_files: list[str] | None = None,
    relevant_files: list[str] | None = None,
) -> dict[str, Any]:
    """Return one push lane decision."""
    return {
        "head_sha": head_sha,
        "decision": decision,
        "reason": reason,
        "duplicate_pr": duplicate_pr,
        "duplicate_pr_head_repo": duplicate_pr_head_repo,
        "merge_sha": merge_sha,
        "head_tree": head_tree,
        "merge_tree": merge_tree,
        "changed_files": changed_files or [],
        "relevant_files": relevant_files or [],
        "path_filters": path_filters,
        "skip": decision == "duplicate" and mode == "enforce",
        "mode": mode,
    }


def _pull_change_set_blocker(
    number: int,
    pull: dict[str, Any],
    head_sha: str,
    merge_sha: str,
    workflow: str,
    filters: list[str],
    repository: str,
) -> str | None:
    """Explain why the PR change set cannot cover the push lane."""
    pr_filters = _path_filters_at(merge_sha, workflow, repository=repository)
    if not pr_filters:
        return (
            f"pull request {number} consumes no path filter; its lane is not comparable"
        )
    if sorted(pr_filters) != sorted(filters):
        return (
            f"pull request {number} consumes different path filters than the push lane"
        )
    base_sha = _pull_base_sha(pull)
    if not base_sha:
        return f"pull request {number} has no readable base commit"
    pr_files, pr_error = _changed_files_or_error(
        base_sha, head_sha, repository=repository
    )
    if pr_files is None:
        return f"the change set of pull request {number} could not be read: {pr_error}"
    if len(pr_files) >= COMPARE_FILE_LIMIT:
        return f"the change set of pull request {number} is truncated"
    if not _relevant_paths(pr_files, pr_filters):
        return (
            f"pull request {number} would not trigger the workflow for this change set"
        )
    return None


def _pull_duplicate_or_blocker(
    pull: dict[str, Any],
    number: int,
    head_sha: str,
    head_tree: str,
    workflow: str,
    filters: list[str],
    repository: str,
    mode: str,
) -> dict[str, Any] | str:
    """Return a verified duplicate or the reason to consider another PR."""
    head_repo = _pull_head_repository(pull)
    if head_repo and head_repo != repository:
        return f"pull request {number} runs in the fork {head_repo}; its lane is not comparable"
    merge_sha = _pull_merge_ref_sha(number, repository=repository)
    if not merge_sha:
        return f"pull request {number} has no test merge commit"
    merge_tree = commit_tree(merge_sha, repository=repository)
    if not merge_tree:
        return f"pull request {number} has no readable merge tree"
    observed_runs = observed_pull_request_runs(
        head_sha, workflow, repository=repository
    )
    if observed_runs is None:
        return "the pull request lanes for this head commit could not be read"
    if not observed_runs:
        return "no observed pull request lane for this head commit"
    observed = [str(run["conclusion"]) for run in observed_runs]
    if any(_pr_result_unavailable(item) for item in observed):
        return (
            "a pull request lane for this head commit did not produce a result: "
            f"{', '.join(observed)}"
        )
    # A later failure/neutral for the same head keeps the push lane even when
    # an earlier success already covers the tree: incomplete coverage must not
    # be hidden by filtering to success-only candidates.
    if any(item in {"failure", "neutral"} for item in observed):
        return (
            "a pull request lane for this head commit finished without success: "
            f"{', '.join(observed)}"
        )
    successful = [run for run in observed_runs if run["conclusion"] == "success"]
    if not successful:
        return (
            "no successful observed pull request lane for this head commit: "
            f"{', '.join(observed)}"
        )
    blocker = _pull_change_set_blocker(
        number, pull, head_sha, merge_sha, workflow, filters, repository
    )
    if blocker:
        return blocker
    if head_tree != merge_tree:
        return f"pull request {number} checks out a different tree than the push lane"
    coverage_blocker = _observed_runs_cover_tree(
        successful, head_sha, head_tree, repository=repository
    )
    if coverage_blocker:
        return coverage_blocker
    return _decision(
        head_sha,
        decision="duplicate",
        reason="no consumed file differs between the lanes",
        mode=mode,
        path_filters=filters,
        duplicate_pr=number,
        duplicate_pr_head_repo=head_repo,
        merge_sha=merge_sha,
        head_tree=head_tree,
        merge_tree=merge_tree,
    )


def decide_push_run(
    head_sha: str,
    workflow: str,
    *,
    mode: str = "report",
    repository: str = REPOSITORY,
) -> dict[str, Any]:
    """Keep the push lane unless an open PR provides comparable coverage."""
    filters = _path_filters_at(head_sha, workflow, repository=repository)
    if not filters:
        return _decision(
            head_sha,
            decision="unique",
            reason="the workflow declares no path filter; the lanes cannot be compared",
            mode=mode,
            path_filters=filters,
        )
    head_tree = commit_tree(head_sha, repository=repository)
    if not head_tree:
        return _decision(
            head_sha,
            decision="unique",
            reason="the tree of the head commit could not be read",
            mode=mode,
            path_filters=filters,
        )
    pulls = open_pull_requests(head_sha, repository=repository)
    if not pulls:
        return _decision(
            head_sha,
            decision="unique",
            reason="no open pull request carries this head commit",
            mode=mode,
            path_filters=filters,
            head_tree=head_tree,
        )
    blockers: list[str] = []
    for pull in pulls:
        number = pull.get("number")
        if not isinstance(number, int):
            continue
        result = _pull_duplicate_or_blocker(
            pull, number, head_sha, head_tree, workflow, filters, repository, mode
        )
        if isinstance(result, dict):
            return result
        blockers.append(result)
    return _decision(
        head_sha,
        decision="unique",
        reason="; ".join(blockers)
        or "no comparable open pull request carries this head commit",
        mode=mode,
        path_filters=filters,
        head_tree=head_tree,
    )


def _cache_path(cache_dir: Path, run_id: int, attempt: Any) -> Path:
    """Return the cache file of one collected run attempt."""
    return cache_dir / f"{run_id}.attempt-{attempt}.json"


def collect_snapshot(
    workflow: str,
    *,
    created_from: str,
    created_to: str,
    repository: str = REPOSITORY,
    limit: int | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Collect every run of the workflow in the window with its evidence."""
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
    pending: list[dict[str, Any]] = []
    for event in EVENTS:
        for run in list_runs(
            workflow,
            event,
            created_from=created_from,
            created_to=created_to,
            repository=repository,
            limit=limit,
        ):
            pending.append(_run_record(run))
    runs: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(
                _collect_one,
                run,
                workflow,
                repository=repository,
                cache_dir=cache_dir,
            ): run
            for run in pending
        }
        for future in concurrent.futures.as_completed(futures):
            runs.append(future.result())
    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "repository": repository,
        "workflow": workflow,
        "window": {"created_from": created_from, "created_to": created_to},
        "collected_at": datetime.now(UTC).isoformat(),
        "runs": sorted(runs, key=lambda item: int(item["id"])),
    }
    snapshot["workflow_versions"] = _workflow_versions(snapshot)
    comparisons = collect_comparisons(
        _pair_runs(snapshot["runs"])[0], repository=repository, cache_dir=cache_dir
    )
    snapshot["comparisons"] = comparisons
    for run in snapshot["runs"]:
        run.pop("workflow_paths", None)
        run.pop("workflow_permissions", None)
        run.pop("workflow_needs", None)
    return snapshot


def _merge_workflow_versions(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return the workflow versions of a snapshot without losing metadata.

    The collected run records drop the permissions and the needs of the
    workflow version. The version index keeps them, so an extension merges
    the new versions into the existing index instead of rebuilding it.
    """
    versions = dict(snapshot.get("workflow_versions", {}))
    for run in snapshot.get("runs", []):
        digest = run.get("workflow_sha256")
        paths = run.get("workflow_paths")
        if not isinstance(digest, str) or not isinstance(paths, list):
            continue
        entry = versions.get(digest)
        if not isinstance(entry, dict):
            versions[digest] = {
                "paths": list(paths),
                "permissions": run.get("workflow_permissions"),
                "needs": run.get("workflow_needs"),
            }
    return versions


def extend_snapshot_runs(
    snapshot: dict[str, Any],
    workflow: str,
    *,
    created_from: str,
    created_to: str,
    repository: str = REPOSITORY,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Add the runs of the window that the snapshot does not hold yet.

    The evidence of the known runs stays as collected. Only the runs that
    appeared after the previous collection moment are read, so the slice
    covers the whole window instead of stopping at the collection moment.
    """
    known = {int(run["id"]) for run in snapshot.get("runs", [])}
    versions = snapshot.get("workflow_versions", {})
    for run in snapshot.get("runs", []):
        version = versions.get(run.get("workflow_sha256")) or {}
        paths = version.get("paths")
        if isinstance(paths, list):
            run["workflow_paths"] = list(paths)
    added: list[dict[str, Any]] = []
    for event in EVENTS:
        for run in list_runs(
            workflow,
            event,
            created_from=created_from,
            created_to=created_to,
            repository=repository,
        ):
            if int(run["id"]) in known:
                continue
            print(
                f"[extend] collecting run {int(run['id'])}",
                file=sys.stderr,
                flush=True,
            )
            added.append(
                _collect_one(
                    _run_record(run),
                    workflow,
                    repository=repository,
                    cache_dir=cache_dir,
                )
            )
    snapshot["runs"] = sorted(
        list(snapshot.get("runs", [])) + added, key=lambda item: int(item["id"])
    )
    snapshot["window"] = {"created_from": created_from, "created_to": created_to}
    snapshot["workflow_versions"] = _merge_workflow_versions(snapshot)
    snapshot = refresh_snapshot_comparisons(
        snapshot, repository=repository, cache_dir=cache_dir
    )
    snapshot["extended_at"] = datetime.now(UTC).isoformat()
    return snapshot


def refresh_snapshot_comparisons(
    snapshot: dict[str, Any],
    *,
    repository: str = REPOSITORY,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Rebuild the comparison section of a collected snapshot.

    The run evidence stays as collected; only the lane and pull request
    comparisons are rebuilt against the current fail-closed rules.
    """
    runs = list(snapshot.get("runs", []))
    versions = snapshot.get("workflow_versions", {})
    for run in runs:
        version = versions.get(run.get("workflow_sha256")) or {}
        paths = version.get("paths")
        if isinstance(paths, list):
            run["workflow_paths"] = list(paths)
    pairs, _ = _pair_runs(runs)
    snapshot["comparisons"] = collect_comparisons(
        pairs, repository=repository, cache_dir=cache_dir
    )
    snapshot["comparisons_refreshed_at"] = datetime.now(UTC).isoformat()
    for run in runs:
        run.pop("workflow_paths", None)
        run.pop("workflow_permissions", None)
        run.pop("workflow_needs", None)
    return snapshot


def _collect_one(
    run: dict[str, Any],
    workflow: str,
    *,
    repository: str = REPOSITORY,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Collect one run, reusing a cached entry when it is available."""
    run_id = int(run["id"])
    attempt = run.get("attempt") or 1
    cache_file = _cache_path(cache_dir, run_id, attempt) if cache_dir else None
    if cache_file is not None and cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if (
            isinstance(cached, dict)
            and cached.get("id") == run_id
            and not cached.get("collection_error")
        ):
            return cached
    try:
        entry = collect_run(run, workflow, repository=repository)
    except (
        OSError,
        ValueError,
        KeyError,
        urllib.error.HTTPError,
        http.client.HTTPException,
    ) as error:
        print(
            f"[warn] run {run_id} could not be collected: {error}",
            file=sys.stderr,
            flush=True,
        )
        entry = _run_record(run)
        entry["collection_error"] = str(error)
    if cache_file is not None and not entry.get("collection_error"):
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps(entry, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
    return entry


def _verdict(
    push: dict[str, Any],
    pr: dict[str, Any],
    comparison: dict[str, Any] | None,
) -> str:
    """Classify one candidate pair by the effective inputs of both lanes."""
    push_tree = push.get("tree")
    pr_tree = pr.get("tree")
    if push_tree and push_tree == pr_tree:
        return "identical_tree"
    if comparison is None:
        return "unknown"
    recorded = comparison.get("verdict")
    if isinstance(recorded, str) and recorded:
        return recorded
    basis = comparison.get("rule_basis")
    if basis == "lane_diff":
        return "distinct_inputs"
    if basis == "lane_diff_outside_filters":
        return "equivalent_inputs"
    return "unknown"


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    """Return the comparable evidence of one executed job."""
    return {
        "name": job.get("name"),
        "conclusion": job.get("conclusion"),
        "started_at": job.get("started_at"),
        "completed_at": job.get("completed_at"),
        "steps": job.get("steps"),
    }


def _recorded_filters(run: dict[str, Any], versions: dict[str, Any]) -> list[str]:
    digest = run.get("workflow_sha256")
    version = versions.get(digest, {}) if isinstance(digest, str) else {}
    paths = version.get("paths", run.get("workflow_paths"))
    return sorted(paths) if isinstance(paths, list) else []


def _historical_rule_basis(
    push: dict[str, Any],
    pr: dict[str, Any],
    comparison: dict[str, Any],
    *,
    verdict: str,
    versions: dict[str, Any],
    repository: str,
    pr_result_unavailable: bool,
) -> str:
    """Use run-specific evidence when deciding which push lanes to keep."""
    if verdict != "identical_tree":
        return str(comparison.get("rule_basis") or "lane_diff")
    if not push.get("tree") or push.get("tree") != pr.get("tree"):
        return "checkout_tree_unavailable"
    if not push.get("checkout_sha") or not pr.get("checkout_sha"):
        return "checkout_unavailable"
    if pr.get("head_repository") != repository:
        return "pr_repository_unverified"
    if pr_result_unavailable:
        return "pr_lane_no_result"
    pr_filters = _recorded_filters(pr, versions)
    if (
        not pr_filters
        or pr_filters != _recorded_filters(push, versions)
        or pr_filters != sorted(comparison.get("path_filters") or [])
    ):
        return "pr_path_filters_unverified"
    if not pr.get("merge_base") or comparison.get("pr_diff_status") != "compared":
        return "pr_change_set_unavailable"
    if not comparison.get("pr_relevant_files"):
        return "pr_lane_not_triggered"
    return "identical_tree"


def _pair_entry(
    push: dict[str, Any],
    pr: dict[str, Any],
    comparison: dict[str, Any] | None,
    *,
    versions: dict[str, Any],
    repository: str,
    pr_result_unavailable: bool,
) -> dict[str, Any]:
    """Describe one push/pull_request candidate pair."""
    push_jobs = [_job_view(job) for job in push.get("jobs", [])]
    pr_jobs = [_job_view(job) for job in pr.get("jobs", [])]
    verdict = _verdict(push, pr, comparison)
    comparison = comparison or {}
    basis = _historical_rule_basis(
        push,
        pr,
        comparison,
        verdict=verdict,
        versions=versions,
        repository=repository,
        pr_result_unavailable=pr_result_unavailable,
    )
    pr_diff_status = comparison.get("pr_diff_status", "no_base")
    push_completed = _run_completed_at(push)
    pr_completed = _run_completed_at(pr)
    return {
        "head_sha": push.get("head_sha"),
        "head_branch": push.get("head_branch"),
        "head_repository": push.get("head_repository"),
        "push_run_id": int(push["id"]),
        "pull_request_run_id": int(pr["id"]),
        "push_attempt": push.get("attempt"),
        "pull_request_attempt": pr.get("attempt"),
        "push_checkout_sha": push.get("checkout_sha"),
        "pull_request_checkout_sha": pr.get("checkout_sha"),
        "push_merge_base": push.get("merge_base"),
        "pull_request_merge_base": pr.get("merge_base"),
        "push_tree": push.get("tree"),
        "pull_request_tree": pr.get("tree"),
        "push_workflow_sha256": push.get("workflow_sha256"),
        "pull_request_workflow_sha256": pr.get("workflow_sha256"),
        "workflow_version_equal": push.get("workflow_sha256")
        == pr.get("workflow_sha256"),
        "push_jobs": push_jobs,
        "pull_request_jobs": pr_jobs,
        "job_set_equal": sorted(job["name"] or "" for job in push_jobs)
        == sorted(job["name"] or "" for job in pr_jobs),
        "push_conclusion": push.get("conclusion"),
        "pull_request_conclusion": pr.get("conclusion"),
        "push_runner_minutes": round(_run_minutes(push), 2),
        "pull_request_runner_minutes": round(_run_minutes(pr), 2),
        "push_wall_minutes": round(_wall_minutes(push), 2),
        "pull_request_wall_minutes": round(_wall_minutes(pr), 2),
        "push_completed_at": push_completed,
        "pull_request_completed_at": pr_completed,
        "completion_delay_minutes": round(
            max(0.0, minutes(pr_completed, push_completed)), 2
        ),
        "lane_changed_file_count": len(comparison.get("lane_changed_files", [])),
        "lane_changed_files": comparison.get("lane_changed_files", []),
        "lane_renamed_files": comparison.get("lane_renamed_files", []),
        "lane_relevant_files": comparison.get("lane_relevant_files", []),
        "lane_diff_status": comparison.get("lane_diff_status", "compared"),
        "lane_diff_error": comparison.get("lane_diff_error"),
        "pr_diff_status": pr_diff_status,
        "pr_diff_error": comparison.get("pr_diff_error"),
        "pr_changed_file_count": (
            len(comparison.get("pr_changed_files", []))
            if pr_diff_status == "compared"
            else None
        ),
        "pr_changed_files": comparison.get("pr_changed_files", []),
        "pr_renamed_files": comparison.get("pr_renamed_files", []),
        "pr_relevant_files": comparison.get("pr_relevant_files", []),
        "rule_decision": (
            "duplicate" if verdict == basis == "identical_tree" else "unique"
        ),
        "rule_basis": basis,
        "verdict": verdict,
    }


def analyze(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Build the dedup registry from a collected snapshot."""
    runs = snapshot.get("runs", [])
    comparisons = snapshot.get("comparisons", {})
    versions = snapshot.get("workflow_versions", {})
    repository = snapshot.get("repository") or REPOSITORY
    unavailable_pr_heads = {
        run.get("head_sha")
        for run in runs
        if run.get("event") == "pull_request"
        and (
            run.get("collection_error")
            or _pr_result_unavailable(str(run.get("conclusion") or "unknown"))
        )
    }
    paired, unpaired_push = _pair_runs(runs)
    pairs = [
        _pair_entry(
            push,
            pr,
            comparisons.get(_comparison_key(push, pr)),
            versions=versions,
            repository=repository,
            pr_result_unavailable=pr.get("head_sha") in unavailable_pr_heads,
        )
        for push, pr in paired
    ]
    summary = _summarize(runs, pairs, unpaired_push)
    return {
        "schema_version": 1,
        "repository": snapshot.get("repository"),
        "workflow": snapshot.get("workflow"),
        "window": snapshot.get("window"),
        "collected_at": snapshot.get("collected_at"),
        "comparisons_refreshed_at": snapshot.get("comparisons_refreshed_at"),
        "workflow_versions": snapshot.get("workflow_versions", {}),
        "summary": summary,
        "pairs": pairs,
        "unpaired_push_run_ids": sorted(unpaired_push),
    }


def _pairs_by_push(
    pairs: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    """Return the candidate pairs grouped by their push lane."""
    grouped: dict[int, list[dict[str, Any]]] = {}
    for pair in pairs:
        grouped.setdefault(int(pair["push_run_id"]), []).append(pair)
    return grouped


def _critical_path_minutes(grouped: dict[int, list[dict[str, Any]]]) -> float:
    """Return the wall-clock delay the redundant push lanes add.

    The delay is the moment the push lane finishes after the pull request
    lane it duplicates. A push lane that finishes earlier than the pull
    request lane adds nothing to the completion of the pair.
    """
    total = 0.0
    for pairs_of_run in grouped.values():
        push_ends = [
            str(pair["push_completed_at"])
            for pair in pairs_of_run
            if pair.get("push_completed_at")
        ]
        pr_ends = [
            str(pair["pull_request_completed_at"])
            for pair in pairs_of_run
            if pair.get("pull_request_completed_at")
        ]
        if not push_ends or not pr_ends:
            continue
        total += max(0.0, minutes(max(pr_ends), max(push_ends)))
    return total


def _summarize(
    runs: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    unpaired_push: list[int],
) -> dict[str, Any]:
    """Aggregate the registry numbers used by the Go/No-Go decision.

    The numbers are kept apart on purpose. The candidate metrics cover every
    push lane that shares a head commit with a pull request lane. The
    equivalent metrics cover the pairs whose lanes consumed the same
    content. The rule metrics cover the pairs a conservative rule would
    suppress. Every push lane is counted once, no matter how many pull
    request lanes it is paired with.
    """
    identical = [pair for pair in pairs if pair["verdict"] == "identical_tree"]
    equivalent = [pair for pair in pairs if pair["verdict"] == "equivalent_inputs"]
    distinct = [pair for pair in pairs if pair["verdict"] == "distinct_inputs"]
    unknown = [pair for pair in pairs if pair["verdict"] == "unknown"]
    divergent = [
        pair
        for pair in pairs
        if pair["push_conclusion"] != pair["pull_request_conclusion"]
    ]
    cancelled = [
        pair for pair in divergent if pair["pull_request_conclusion"] == "cancelled"
    ]
    candidate_push = {int(pair["push_run_id"]): pair for pair in pairs}
    proven_pairs = [
        pair
        for pair in pairs
        if pair["verdict"] in {"identical_tree", "equivalent_inputs"}
    ]
    proven_push = {int(pair["push_run_id"]): pair for pair in proven_pairs}
    rule_pairs = [pair for pair in pairs if pair["rule_decision"] == "duplicate"]
    rule_push = {int(pair["push_run_id"]): pair for pair in rule_pairs}
    confirmed_pairs = [
        pair
        for pair in rule_pairs
        if pair["push_conclusion"] == "success"
        and pair["pull_request_conclusion"] == "success"
    ]
    confirmed_push = {int(pair["push_run_id"]): pair for pair in confirmed_pairs}
    matching_push = {
        int(pair["push_run_id"]): pair
        for pair in pairs
        if pair["push_conclusion"] == pair["pull_request_conclusion"]
    }
    push_runs = [run for run in runs if run["event"] == "push"]
    unpaired_entries = [run for run in runs if int(run["id"]) in set(unpaired_push)]
    return {
        "runs_observed": len(runs),
        "push_runs": len(push_runs),
        "pull_request_runs": len(runs) - len(push_runs),
        "candidate_pairs": len(pairs),
        "candidate_push_runs": len(candidate_push),
        "candidate_runner_minutes": round(
            sum(float(pair["push_runner_minutes"]) for pair in candidate_push.values()),
            1,
        ),
        "candidate_jobs": sum(
            len(pair["push_jobs"]) for pair in candidate_push.values()
        ),
        "candidate_wall_minutes": round(
            sum(float(pair["push_wall_minutes"]) for pair in candidate_push.values()),
            1,
        ),
        "identical_tree_pairs": len(identical),
        "equivalent_input_pairs": len(equivalent),
        "equivalent_pairs": len(identical) + len(equivalent),
        "equivalent_push_runs": len(proven_push),
        "equivalent_runner_minutes": round(
            sum(float(pair["push_runner_minutes"]) for pair in proven_push.values()),
            1,
        ),
        "equivalent_jobs": sum(len(pair["push_jobs"]) for pair in proven_push.values()),
        "distinct_input_pairs": len(distinct),
        "unverified_pairs": len(unknown),
        "matching_conclusion_pairs": len(matching_push),
        "matching_conclusion_runner_minutes": round(
            sum(float(pair["push_runner_minutes"]) for pair in matching_push.values()),
            1,
        ),
        "matching_conclusion_wall_minutes": round(
            sum(float(pair["push_wall_minutes"]) for pair in matching_push.values()),
            1,
        ),
        "conclusion_divergent_pairs": len(divergent),
        "divergence_cancelled_pull_request_runs": len(cancelled),
        "job_set_equal_pairs": len([pair for pair in pairs if pair["job_set_equal"]]),
        "workflow_version_equal_pairs": len(
            [pair for pair in pairs if pair["workflow_version_equal"]]
        ),
        "rule_duplicate_pairs": len(rule_pairs),
        "rule_suppressible_runner_minutes": round(
            sum(float(pair["push_runner_minutes"]) for pair in rule_push.values()),
            1,
        ),
        "confirmed_duplicate_pairs": len(confirmed_pairs),
        "confirmed_push_runs": len(confirmed_push),
        "confirmed_runner_minutes": round(
            sum(float(pair["push_runner_minutes"]) for pair in confirmed_push.values()),
            1,
        ),
        "critical_path_extra_minutes": round(
            _critical_path_minutes(_pairs_by_push(rule_pairs)), 1
        ),
        "pr_diff_unavailable_pairs": len(
            [pair for pair in pairs if pair["pr_diff_status"] != "compared"]
        ),
        "push_only_runs": len(unpaired_push),
        "push_only_runs_off_main": len(
            [run for run in unpaired_entries if run.get("head_branch") != "main"]
        ),
        "push_only_runner_minutes": round(
            sum(_run_minutes(run) for run in unpaired_entries), 1
        ),
        "push_runner_minutes_total": round(
            sum(_run_minutes(run) for run in push_runs), 1
        ),
    }


def render_markdown(registry: dict[str, Any]) -> str:
    """Render the human-readable registry mirror."""
    summary = registry["summary"]
    window = registry.get("window", {})
    lines = [
        "# Dashboard adaptive profile - duplicate run registry",
        "",
        f"- Workflow: {registry.get('workflow')}",
        f"- Window: {window.get('created_from')} .. {window.get('created_to')}",
        f"- Collected at: {registry.get('collected_at')}",
    ]
    refreshed = registry.get("comparisons_refreshed_at")
    if refreshed:
        lines.append(f"- Comparisons refreshed at: {refreshed}")
    lines.extend(
        [
            "",
            "The registry separates candidates from confirmed savings. A candidate",
            "pair is a push lane and a pull request lane that ran for the same",
            "head commit. A confirmed saving needs equal effective inputs, a",
            "duplicate rule decision and two successful lanes. Runner minutes and",
            "the critical path are counted once per push lane.",
            "",
            "| Metric | Value |",
            "| --- | --- |",
        ]
    )
    for key, value in summary.items():
        lines.append(f"| {key} | {value} |")
    lines.extend(
        [
            "",
            "## Candidate pairs",
            "",
            "| push run | PR run | head SHA | verdict | rule | push | PR | lane diff |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for pair in registry["pairs"]:
        lines.append(
            f"| {pair['push_run_id']} | {pair['pull_request_run_id']} | "
            f"{str(pair['head_sha'])[:10]} | {pair['verdict']} | "
            f"{pair['rule_decision']} | "
            f"{pair['push_conclusion']} | {pair['pull_request_conclusion']} | "
            f"{pair['lane_changed_file_count']} |"
        )
    return "\n".join(lines) + "\n"


def _github_output_lines(decision: dict[str, Any]) -> str:
    """Render one decision as GitHub Actions step outputs."""
    lines = [
        f"decision={decision.get('decision')}",
        f"skip={'true' if decision.get('skip') else 'false'}",
        f"duplicate_pr={decision.get('duplicate_pr') or ''}",
        f"reason={decision.get('reason') or ''}",
    ]
    return "\n".join(lines) + "\n"


def _write(path: Path, payload: str) -> None:
    """Write a registry artifact only within the approved output roots."""
    target = _validated_path(
        path, root=_repository_root(), purpose="artifact", output=True
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(payload, encoding="utf-8", newline="\n")


def _repository_root() -> Path:
    """Return the root of the repository that owns the registry."""
    return Path(__file__).resolve().parents[3]


def _validated_path(
    path: Path, *, root: Path, purpose: str, output: bool = False
) -> Path:
    """Confine an input or output path to the roots that serve that role."""
    resolved = path.expanduser().resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    allowed = (
        (root / "reports" / "quality", root / "reports" / "local", temp_root)
        if output
        else (root.resolve(), temp_root)
    )
    if output and (
        any(
            part.casefold() == ".env" or part.casefold().startswith(".env.")
            for part in resolved.parts
        )
        or resolved.suffix not in {".json", ".md"}
    ):
        raise ValueError(f"{purpose} must be a JSON or Markdown report path")
    if any(resolved.is_relative_to(base) for base in allowed):
        return resolved
    allowed_area = "the reports directories" if output else "the repository"
    raise ValueError(
        f"{purpose} must stay inside {allowed_area} or the system temporary directory"
    )


def _github_output_file(requested: Path) -> Path:
    """Use only the existing output file assigned by the GitHub runner."""
    destination = os.environ.get("GITHUB_OUTPUT")
    if not destination:
        raise ValueError("--github-output requires the runner's GITHUB_OUTPUT file")
    runner_file = Path(destination)
    if (
        requested != runner_file
        or runner_file.is_symlink()
        or not runner_file.is_file()
    ):
        raise ValueError("--github-output must match the runner's GITHUB_OUTPUT file")
    return runner_file


def _committed_artifact(path: Path, *, root: Path) -> tuple[str | None, str]:
    """Return the committed content of one artifact and the source that was used."""
    try:
        relative = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None, "working tree"
    completed = subprocess.run(
        ["git", "show", f"HEAD:{relative}"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 0:
        return completed.stdout, "HEAD"
    return None, "working tree"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--workflow", default=WORKFLOW)
    parser.add_argument("--created-from", default="2026-11-09T00:00:00Z")
    parser.add_argument("--created-to", default="2026-12-10T00:00:00Z")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--snapshot-out", type=Path)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--md-out", type=Path, default=DEFAULT_MD)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--refresh-comparisons", action="store_true")
    parser.add_argument("--extend-snapshot", action="store_true")
    parser.add_argument("--decide-head-sha")
    parser.add_argument(
        "--decide-mode", choices=("report", "enforce"), default="report"
    )
    parser.add_argument("--github-output", type=Path)
    return parser.parse_args(argv)


def _run_decision(args: argparse.Namespace) -> int:
    try:
        github_output = (
            _github_output_file(args.github_output) if args.github_output else None
        )
    except ValueError as error:
        print(f"[FAIL] {error}", file=sys.stderr, flush=True)
        return 2
    decision = decide_push_run(
        args.decide_head_sha,
        args.workflow,
        mode=args.decide_mode,
        repository=args.repository,
    )
    print(json.dumps(decision, indent=2))
    if github_output is not None:
        with github_output.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(_github_output_lines(decision))
    return 0


def _read_or_collect_snapshot(
    args: argparse.Namespace, snapshot_in: Path | None, cache_dir: Path | None
) -> dict[str, Any]:
    if snapshot_in is None:
        return collect_snapshot(
            args.workflow,
            created_from=args.created_from,
            created_to=args.created_to,
            repository=args.repository,
            limit=args.limit,
            cache_dir=cache_dir,
        )
    snapshot: dict[str, Any] = json.loads(snapshot_in.read_text(encoding="utf-8"))
    if args.extend_snapshot:
        return extend_snapshot_runs(
            snapshot,
            args.workflow,
            created_from=args.created_from,
            created_to=args.created_to,
            repository=args.repository,
            cache_dir=cache_dir,
        )
    if args.refresh_comparisons:
        return refresh_snapshot_comparisons(
            snapshot, repository=args.repository, cache_dir=cache_dir
        )
    return snapshot


def _check_registry(root: Path, artifacts: tuple[tuple[Path, str], ...]) -> int:
    ok = True
    for target, expected in artifacts:
        committed, source = _committed_artifact(target, root=root)
        if committed is None:
            try:
                committed = target.read_text(encoding="utf-8")
            except OSError:
                committed = None
        if committed != expected:
            print(f"[FAIL] {target} ({source}) is not synchronized")
            ok = False
        else:
            print(f"[OK] {target} ({source}) is synchronized")
    return 0 if ok else 1


def _run_registry(args: argparse.Namespace) -> int:
    root = _repository_root()
    try:
        json_out = _validated_path(
            args.json_out, root=root, purpose="--json-out", output=True
        )
        md_out = _validated_path(
            args.md_out, root=root, purpose="--md-out", output=True
        )
        snapshot_in = (
            _validated_path(args.snapshot, root=root, purpose="--snapshot")
            if args.snapshot
            else None
        )
        snapshot_out = (
            _validated_path(
                args.snapshot_out, root=root, purpose="--snapshot-out", output=True
            )
            if args.snapshot_out
            else None
        )
        cache_dir = (
            _validated_path(args.cache_dir, root=root, purpose="--cache-dir")
            if args.cache_dir
            else None
        )
    except ValueError as error:
        print(f"[FAIL] {error}", file=sys.stderr, flush=True)
        return 2

    snapshot = _read_or_collect_snapshot(args, snapshot_in, cache_dir)
    if snapshot_out is not None:
        _write(snapshot_out, json.dumps(snapshot, indent=2) + "\n")
    registry = analyze(snapshot)
    payload = json.dumps(registry, indent=2) + "\n"
    markdown = render_markdown(registry)
    if args.check:
        return _check_registry(root, ((json_out, payload), (md_out, markdown)))
    _write(json_out, payload)
    _write(md_out, markdown)
    print(f"[OK] wrote {json_out} and {md_out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Collect, analyze and publish the dedup registry."""
    args = _parse_args(argv)
    return _run_decision(args) if args.decide_head_sha else _run_registry(args)


if __name__ == "__main__":
    raise SystemExit(main())
