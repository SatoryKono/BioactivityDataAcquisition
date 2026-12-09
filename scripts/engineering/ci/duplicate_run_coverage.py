"""Measure duplicate `push`/`pull_request` runs of one path-filtered workflow.

Issue #14049 asks for a reproducible registry of dedup candidates before any
trigger condition changes. This module collects GitHub Actions run metadata,
pairs the `push` and `pull_request` lanes that ran for the same head SHA and
compares the *effective inputs* of both lanes: the real checkout commit and
tree, the workflow version that ran, and the executed job set.

The module never changes trigger conditions and never skips a job. The
decision it supports (Go/No-Go) and the minimal rule itself live in a separate
pull request, as the issue requires.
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
import sys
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
RETRYABLE_STATUS = frozenset({403, 429})
MAX_RETRY_WAIT_SECONDS = 900.0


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
    for attempt in range(attempts):
        try:
            with opener.open(request, timeout=90) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            if error.code not in RETRYABLE_STATUS or attempt == attempts - 1:
                raise
            delay = _retry_delay(error, attempt)
            print(
                f"[retry] {error.code} on {path}; sleeping {delay:.0f}s",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(delay)
            continue
        except (http.client.HTTPException, TimeoutError, OSError) as error:
            if attempt == attempts - 1:
                raise
            delay = min(5.0 * (attempt + 1), 60.0)
            print(
                f"[retry] {error} on {path}; sleeping {delay:.0f}s",
                file=sys.stderr,
                flush=True,
            )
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


def _checkout_sha_from_log(text: str, expected_sha: str | None) -> str | None:
    """Return the commit a checkout step really produced."""
    lines = text.splitlines()
    candidates: list[str] = []
    for index, line in enumerate(lines):
        if CHECKOUT_COMMAND not in line:
            continue
        for follow in lines[index + 1 : index + 4]:
            token = follow.strip().rsplit(" ", 1)[-1]
            if FULL_SHA_RE.match(token):
                candidates.append(token)
                break
    if expected_sha:
        for candidate in candidates:
            if candidate.startswith(expected_sha):
                return expected_sha
    if candidates:
        return candidates[0]
    head = CHECKOUT_RE.search(text)
    if head:
        return head.group(1)
    fetched = FETCH_RE.search(text)
    if fetched:
        return fetched.group(1)
    return None


def checkout_from_log(
    job_id: int, *, expected_sha: str | None = None, repository: str = REPOSITORY
) -> dict[str, Any]:
    """Read the commit a job really checked out from the checkout step log."""
    text = _request(f"actions/jobs/{job_id}/logs", raw=True, repository=repository)
    merge = MERGE_RE.search(text)
    return {
        "checkout_sha": _checkout_sha_from_log(text, expected_sha),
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


def changed_files(
    base_sha: str, head_sha: str, *, repository: str = REPOSITORY
) -> list[str]:
    """Return the files that differ between two checked-out trees."""
    payload = _request(f"compare/{base_sha}...{head_sha}", repository=repository)
    files: list[str] = []
    for item in payload.get("files", []):
        name = item.get("filename")
        if isinstance(name, str):
            files.append(name)
    return files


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
        cache_file = (
            _comparison_cache_path(cache_dir, key) if cache_dir is not None else None
        )
        if cache_file is not None and cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                comparisons[key] = cached
                continue
        filters = _lane_filters(push, pr)
        entry: dict[str, Any] = {
            "lane_changed_files": [],
            "lane_relevant_files": [],
            "pr_changed_files": [],
            "pr_relevant_files": [],
            "rule_decision": "unique",
            "rule_basis": "lane_diff",
            "path_filters": filters,
        }
        push_sha = push.get("checkout_sha")
        pr_sha = pr.get("checkout_sha")
        push_tree = push.get("tree")
        pr_tree = pr.get("tree")
        identical = bool(push_tree) and push_tree == pr_tree
        if filters and push_sha and pr_sha and not identical:
            files = _safe_changed_files(push_sha, pr_sha, repository=repository)
            entry["lane_changed_files"] = sorted(files)
            entry["lane_relevant_files"] = sorted(
                name for name in files if path_matches(name, filters)
            )
            truncated = len(files) >= COMPARE_FILE_LIMIT
            entry["rule_decision"] = (
                "unique" if entry["lane_relevant_files"] or truncated else "duplicate"
            )
        elif filters and push_sha and pr_sha:
            entry["rule_decision"] = "duplicate"
        rule_base = pr.get("merge_base")
        rule_head = pr.get("head_sha")
        if filters and rule_base and rule_head:
            rule_files = _safe_changed_files(
                rule_base, rule_head, repository=repository
            )
            entry["pr_changed_files"] = sorted(rule_files)
            entry["pr_relevant_files"] = sorted(
                name for name in rule_files if path_matches(name, filters)
            )
        comparisons[key] = entry
        if cache_dir is not None:
            cache_file = _comparison_cache_path(cache_dir, key)
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(entry, indent=1) + "\n", encoding="utf-8", newline="\n"
            )
    return comparisons


def _safe_changed_files(
    base_sha: str, head_sha: str, *, repository: str = REPOSITORY
) -> list[str]:
    """Return the changed files of one comparison, or an empty list."""
    try:
        return changed_files(base_sha, head_sha, repository=repository)
    except (
        OSError,
        ValueError,
        KeyError,
        urllib.error.HTTPError,
        http.client.HTTPException,
    ):
        return []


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
    return sha if isinstance(sha, str) else None


def decide_push_run(
    head_sha: str,
    workflow: str,
    *,
    mode: str = "report",
    repository: str = REPOSITORY,
) -> dict[str, Any]:
    """Decide whether one push lane duplicates an open pull request lane.

    The decision is only ``duplicate`` when an open pull request carries the
    same head commit and no file consumed by the workflow differs between the
    two lanes. Any doubt keeps the push lane.
    """
    filters = _path_filters_at(head_sha, workflow, repository=repository)
    head_tree = commit_tree(head_sha, repository=repository)
    for pull in open_pull_requests(head_sha, repository=repository):
        number = pull.get("number")
        if not isinstance(number, int):
            continue
        merge_sha = _pull_merge_ref_sha(number, repository=repository)
        if not merge_sha:
            continue
        merge_tree = commit_tree(merge_sha, repository=repository)
        if not head_tree or not merge_tree:
            continue
        files = (
            []
            if head_tree == merge_tree
            else _safe_changed_files(head_sha, merge_sha, repository=repository)
        )
        relevant = sorted(name for name in files if path_matches(name, filters))
        truncated = len(files) >= COMPARE_FILE_LIMIT
        decision = "unique" if relevant or truncated else "duplicate"
        return {
            "head_sha": head_sha,
            "decision": decision,
            "reason": (
                "no consumed file differs between the lanes"
                if not relevant
                else "a consumed file differs between the lanes"
            ),
            "duplicate_pr": number,
            "duplicate_pr_head_repo": _pull_head_repository(pull),
            "merge_sha": merge_sha,
            "head_tree": head_tree,
            "merge_tree": merge_tree,
            "changed_files": sorted(files),
            "relevant_files": relevant,
            "path_filters": filters,
            "skip": decision == "duplicate" and mode == "enforce",
            "mode": mode,
        }
    return {
        "head_sha": head_sha,
        "decision": "unique",
        "reason": "no open pull request carries this head commit",
        "duplicate_pr": None,
        "duplicate_pr_head_repo": None,
        "merge_sha": None,
        "head_tree": head_tree,
        "merge_tree": None,
        "changed_files": [],
        "relevant_files": [],
        "path_filters": filters,
        "skip": False,
        "mode": mode,
    }


def _cache_path(cache_dir: Path, run_id: int) -> Path:
    """Return the cache file of one collected run."""
    return cache_dir / f"{run_id}.json"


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


def _collect_one(
    run: dict[str, Any],
    workflow: str,
    *,
    repository: str = REPOSITORY,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Collect one run, reusing a cached entry when it is available."""
    run_id = int(run["id"])
    cache_file = _cache_path(cache_dir, run_id) if cache_dir else None
    if cache_file is not None and cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(cached, dict) and cached.get("id") == run_id:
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
    if cache_file is not None:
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
        return "distinct_inputs"
    if comparison.get("lane_relevant_files"):
        return "distinct_inputs"
    return "equivalent_inputs"


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    """Return the comparable evidence of one executed job."""
    return {
        "name": job.get("name"),
        "conclusion": job.get("conclusion"),
        "started_at": job.get("started_at"),
        "completed_at": job.get("completed_at"),
        "steps": job.get("steps"),
    }


def _pair_entry(
    push: dict[str, Any],
    pr: dict[str, Any],
    comparison: dict[str, Any] | None,
) -> dict[str, Any]:
    """Describe one push/pull_request candidate pair."""
    push_jobs = [_job_view(job) for job in push.get("jobs", [])]
    pr_jobs = [_job_view(job) for job in pr.get("jobs", [])]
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
        "lane_changed_file_count": len(
            (comparison or {}).get("lane_changed_files", [])
        ),
        "lane_relevant_files": (comparison or {}).get("lane_relevant_files", []),
        "pr_changed_file_count": len((comparison or {}).get("pr_changed_files", [])),
        "pr_relevant_files": (comparison or {}).get("pr_relevant_files", []),
        "rule_decision": (comparison or {}).get("rule_decision", "unique"),
        "rule_basis": (comparison or {}).get("rule_basis", "lane_diff"),
        "verdict": _verdict(push, pr, comparison),
    }


def analyze(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Build the dedup registry from a collected snapshot."""
    runs = snapshot.get("runs", [])
    comparisons = snapshot.get("comparisons", {})
    paired, unpaired_push = _pair_runs(runs)
    pairs = [
        _pair_entry(push, pr, comparisons.get(_comparison_key(push, pr)))
        for push, pr in paired
    ]
    summary = _summarize(runs, pairs, unpaired_push)
    return {
        "schema_version": 1,
        "repository": snapshot.get("repository"),
        "workflow": snapshot.get("workflow"),
        "window": snapshot.get("window"),
        "collected_at": snapshot.get("collected_at"),
        "workflow_versions": snapshot.get("workflow_versions", {}),
        "summary": summary,
        "pairs": pairs,
        "unpaired_push_run_ids": sorted(unpaired_push),
    }


def _summarize(
    runs: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    unpaired_push: list[int],
) -> dict[str, Any]:
    """Aggregate the registry numbers used by the Go/No-Go decision."""
    identical = [pair for pair in pairs if pair["verdict"] == "identical_tree"]
    equivalent = [pair for pair in pairs if pair["verdict"] == "equivalent_inputs"]
    divergent = [
        pair
        for pair in pairs
        if pair["push_conclusion"] != pair["pull_request_conclusion"]
    ]
    cancelled = [
        pair for pair in divergent if pair["pull_request_conclusion"] == "cancelled"
    ]
    duplicate_jobs = sum(len(pair["push_jobs"]) for pair in pairs)
    duplicate_runner = sum(pair["push_runner_minutes"] for pair in pairs)
    duplicate_wall = sum(pair["push_wall_minutes"] for pair in pairs)
    critical_path = sum(
        max(
            0.0,
            pair["push_wall_minutes"] - pair["pull_request_wall_minutes"],
        )
        for pair in pairs
    )
    push_runs = [run for run in runs if run["event"] == "push"]
    unpaired_entries = [run for run in runs if int(run["id"]) in set(unpaired_push)]
    return {
        "runs_observed": len(runs),
        "push_runs": len(push_runs),
        "pull_request_runs": len(runs) - len(push_runs),
        "candidate_pairs": len(pairs),
        "identical_tree_pairs": len(identical),
        "equivalent_input_pairs": len(equivalent),
        "equivalent_pairs": len(identical) + len(equivalent),
        "distinct_input_pairs": len(pairs) - len(identical) - len(equivalent),
        "matching_conclusion_pairs": len(pairs) - len(divergent),
        "matching_conclusion_runner_minutes": round(
            sum(
                pair["push_runner_minutes"]
                for pair in pairs
                if pair["push_conclusion"] == pair["pull_request_conclusion"]
            ),
            1,
        ),
        "matching_conclusion_wall_minutes": round(
            sum(
                pair["push_wall_minutes"]
                for pair in pairs
                if pair["push_conclusion"] == pair["pull_request_conclusion"]
            ),
            1,
        ),
        "conclusion_divergent_pairs": len(divergent),
        "divergence_cancelled_pull_request_runs": len(cancelled),
        "job_set_equal_pairs": len([pair for pair in pairs if pair["job_set_equal"]]),
        "workflow_version_equal_pairs": len(
            [pair for pair in pairs if pair["workflow_version_equal"]]
        ),
        "rule_duplicate_pairs": len(
            [pair for pair in pairs if pair["rule_decision"] == "duplicate"]
        ),
        "rule_unique_pairs": len(
            [pair for pair in pairs if pair["rule_decision"] != "duplicate"]
        ),
        "rule_suppressible_runner_minutes": round(
            sum(
                pair["push_runner_minutes"]
                for pair in pairs
                if pair["rule_decision"] == "duplicate"
            ),
            1,
        ),
        "duplicate_jobs": duplicate_jobs,
        "duplicate_runner_minutes": round(duplicate_runner, 1),
        "duplicate_wall_minutes": round(duplicate_wall, 1),
        "critical_path_extra_minutes": round(critical_path, 1),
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
        f"- Workflow: `{registry.get('workflow')}`",
        f"- Window: {window.get('created_from')} .. {window.get('created_to')}",
        f"- Collected at: {registry.get('collected_at')}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
    ]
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
    """Write one artifact deterministically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    """Collect, analyze and publish the dedup registry."""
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
    parser.add_argument("--decide-head-sha")
    parser.add_argument(
        "--decide-mode", choices=("report", "enforce"), default="report"
    )
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)

    if args.decide_head_sha:
        decision = decide_push_run(
            args.decide_head_sha,
            args.workflow,
            mode=args.decide_mode,
            repository=args.repository,
        )
        print(json.dumps(decision, indent=2))
        if args.github_output:
            _write(args.github_output, _github_output_lines(decision))
        return 0

    if args.snapshot:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    else:
        snapshot = collect_snapshot(
            args.workflow,
            created_from=args.created_from,
            created_to=args.created_to,
            repository=args.repository,
            limit=args.limit,
            cache_dir=args.cache_dir,
        )
    if args.snapshot_out:
        _write(args.snapshot_out, json.dumps(snapshot, indent=2) + "\n")
    registry = analyze(snapshot)
    payload = json.dumps(registry, indent=2) + "\n"
    markdown = render_markdown(registry)
    if args.check:
        current = args.json_out.read_text(encoding="utf-8")
        if current != payload:
            print(f"[FAIL] {args.json_out} is not synchronized")
            return 1
        print(f"[OK] {args.json_out} is synchronized")
        return 0
    _write(args.json_out, payload)
    _write(args.md_out, markdown)
    print(f"[OK] wrote {args.json_out} and {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
