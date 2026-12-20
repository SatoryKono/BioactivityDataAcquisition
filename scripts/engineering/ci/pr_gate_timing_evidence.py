"""Read-only evidence for timing the required PR checks, not a merge decision."""

from __future__ import annotations

import base64
import re
from subprocess import CompletedProcess
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Protocol

import yaml

from scripts.engineering.repo.github_settings_review import GitHubReviewError

_SHA = re.compile(r"[0-9a-f]{40}")
_CHECKOUT_FORCE = re.compile(r"checkout --progress --force ([0-9a-f]{40})\s*$", re.M)
_PARTIAL_CONTEXT = "bioetl/no-partial-tree"
ARCHITECTURE_JOBS = (
    "Architecture tests",
    "Architecture tests (shard 1)",
)
_TREE_JOBS = ("Class lane", *ARCHITECTURE_JOBS, "Docs lane / detect-diagram-changes")
ParseTime = Callable[[object], datetime | None]


class EvidenceClient(Protocol):
    def json(self, args: Sequence[str]) -> Any: ...
    def run(self, args: Sequence[str]) -> CompletedProcess[str]: ...


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sha(value: object) -> str | None:
    return value if isinstance(value, str) and _SHA.fullmatch(value) else None


def _fetch(client: EvidenceClient, endpoint: str) -> Any:
    try:
        return client.json(["api", endpoint])
    except GitHubReviewError:
        return None


def _logs(client: EvidenceClient, repository: str, job: dict[str, Any]) -> str:
    job_id = job.get("id")
    if type(job_id) is not int or job_id <= 0:
        return ""
    # gh refuses log ANSI by default; bytes are captured and never printed.
    response = client.run(
        [
            "api",
            f"repos/{repository}/actions/jobs/{job_id}/logs",
            "--allow-escape-sequences",
        ]
    )
    return response.stdout if response.returncode == 0 else ""


def _job(jobs: Sequence[dict[str, Any]], name: str) -> dict[str, Any]:
    matches = [job for job in jobs if job.get("name") == name]
    return matches[0] if len(matches) == 1 else {}


def _env_sha(log: str, name: str) -> str | None:
    values = set(re.findall(rf"Z   {name}: ([0-9a-f]{{40}})\s*$", log, re.M))
    return next(iter(values)) if len(values) == 1 else None


def _checkout_shas(log: str) -> set[str]:
    """Collect checkout SHAs from force-SHA and pull-request-ref checkouts.

    ``actions/checkout`` on a PR merge ref logs
    ``checkout --progress --force refs/remotes/pull/<n>/merge`` without a
    bare SHA; the following ``git log -1 --format=%H`` line carries the tip.
    """
    found = set(_CHECKOUT_FORCE.findall(log))
    lines = log.splitlines()
    for index, line in enumerate(lines):
        if "git log -1 --format=%H" not in line:
            continue
        for follow in lines[index + 1 : index + 4]:
            token = follow.strip().rsplit(" ", 1)[-1]
            if _SHA.fullmatch(token):
                found.add(token)
                break
    return found


def _exact_ref(
    client: EvidenceClient,
    repository: str,
    run: dict[str, Any],
    jobs: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    head = _sha(run.get("head_sha"))
    result = {
        "head_sha": head,
        "base_sha": None,
        "tested_commit_sha": None,
        "tested_tree_sha": None,
        "classify_job_id": None,
        "tree_job_ids": [],
    }
    if not head or run.get("event") != "pull_request":
        return result
    classify = _job(jobs, "Classify changes (decision matrix)")
    log = _logs(client, repository, classify)
    base = _env_sha(log, "BASE_SHA")
    if not base or _env_sha(log, "HEAD_SHA") != head:
        return result
    result.update(base_sha=base, classify_job_id=classify.get("id"))
    candidates: dict[str, list[int]] = {}
    for name in _TREE_JOBS:
        job = _job(jobs, name)
        for sha in _checkout_shas(_logs(client, repository, job)) - {
            base,
            head,
        }:
            candidates.setdefault(sha, []).append(job["id"])
    for sha, job_ids in candidates.items():
        commit = _mapping(_fetch(client, f"repos/{repository}/git/commits/{sha}"))
        parents = [_mapping(parent).get("sha") for parent in commit.get("parents", [])]
        tree = _sha(_mapping(commit.get("tree")).get("sha"))
        if commit.get("sha") == sha and parents == [base, head] and tree:
            if result["tested_tree_sha"] is not None:
                result.update(
                    tested_commit_sha=None, tested_tree_sha=None, tree_job_ids=[]
                )
                break
            result.update(
                tested_commit_sha=sha, tested_tree_sha=tree, tree_job_ids=job_ids
            )
    return result


def _dependencies(
    client: EvidenceClient,
    repository: str,
    path: str,
    ref: str,
) -> dict[str, list[str]] | None:
    payload = _mapping(_fetch(client, f"repos/{repository}/contents/{path}?ref={ref}"))
    if payload.get("encoding") != "base64" or not isinstance(
        payload.get("content"), str
    ):
        return None
    try:
        raw = yaml.safe_load(base64.b64decode(payload["content"]))
    except (ValueError, yaml.YAMLError):
        return None
    jobs = _mapping(_mapping(raw).get("jobs"))
    if not jobs:
        return None
    graph = {}
    for job_id, job in jobs.items():
        needs = _mapping(job).get("needs", [])
        if isinstance(needs, str):
            needs = [needs]
        if not isinstance(needs, list) or any(
            not isinstance(dep, str) or dep not in jobs for dep in needs
        ):
            return None
        graph[job_id] = needs
    return graph


def _reusable_dependencies(
    client: EvidenceClient, repository: str, run: dict[str, Any]
) -> dict[str, Any]:
    result = {}
    for item in run.get("referenced_workflows") or []:
        record = _mapping(item)
        path = record.get("path")
        ref = _sha(record.get("sha"))
        if not ref or not isinstance(path, str):
            continue
        prefix = f"{repository}/"
        candidate, separator, _ = path.partition("@")
        local = candidate.removeprefix(prefix)
        if (
            not separator
            or not candidate.startswith(prefix)
            or not re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", local, re.ASCII)
        ):
            continue
        result[path] = {
            "sha": ref,
            "job_needs": _dependencies(client, repository, local, ref),
        }
    return result


def _partial_statuses(
    client: EvidenceClient,
    repository: str,
    head: str,
    parse_time: ParseTime,
) -> list[dict[str, Any]] | None:
    rows = []
    for page in range(1, 101):
        payload = _fetch(
            client,
            f"repos/{repository}/commits/{head}/statuses?per_page=100&page={page}",
        )
        if not isinstance(payload, list):
            return None
        rows.extend(
            row
            for row in payload
            if isinstance(row, dict)
            and row.get("context") == _PARTIAL_CONTEXT
            and _mapping(row.get("creator")).get("login") == "github-actions[bot]"
            and parse_time(row.get("created_at")) is not None
        )
        if len(payload) < 100:
            return rows
    return None


def _status_matches(
    client: EvidenceClient,
    repository: str,
    status: dict[str, Any],
    ref: dict[str, Any],
    gate_done: datetime,
    parse_time: ParseTime,
) -> bool:
    prefix = f"https://github.com/{repository}/actions/runs/"
    target = status.get("target_url")
    if not isinstance(target, str) or not target.startswith(prefix):
        return False
    run_id = target.removeprefix(prefix)
    if not re.fullmatch(r"[1-9]\d*", run_id, re.ASCII):
        return False
    endpoint = f"repos/{repository}/actions/runs/{run_id}"
    run = _mapping(_fetch(client, endpoint))
    guard_created = parse_time(run.get("created_at"))
    status_created = parse_time(status.get("created_at"))
    if (
        run.get("id") != int(run_id)
        # A pull_request_target run can report the base SHA; the published
        # status and the guard logs below bind the actual protected candidate.
        or run.get("event") != "pull_request_target"
        or run.get("run_attempt") != 1
        or run.get("path") != ".github/workflows/no-partial-tree-commits.yml"
        or guard_created is None
        or status_created is None
        or guard_created > min(gate_done, status_created)
    ):
        # The status URL has no attempt ID; never attach logs from a later attempt.
        return False
    jobs = _mapping(_fetch(client, f"{endpoint}/attempts/1/jobs?per_page=100&page=1"))
    rows = jobs.get("jobs")
    if not isinstance(rows, list) or jobs.get("total_count") != len(rows):
        return False
    log = "\n".join(
        _logs(client, repository, job) for job in rows if isinstance(job, dict)
    )
    return (
        _env_sha(log, "BASE_SHA") == ref["base_sha"]
        and _env_sha(log, "TIP_SHA") == ref["head_sha"]
    )


def _checks(
    client: EvidenceClient,
    repository: str,
    run: dict[str, Any],
    jobs: Sequence[dict[str, Any]],
    ref: dict[str, Any],
    parse_time: ParseTime,
) -> tuple[dict[str, Any], datetime | None]:
    gate = _job(jobs, "pr-gate-complete")
    checks = {
        "pr-gate-complete": {
            key: gate.get(key)
            for key in ("id", "conclusion", "completed_at", "html_url")
        }
        if gate
        else None,
        _PARTIAL_CONTEXT: None,
    }
    if not ref["head_sha"] or not ref["base_sha"]:
        return checks, None
    created = parse_time(run.get("created_at"))
    gate_done = parse_time(gate.get("completed_at"))
    if created is None or gate_done is None or gate_done < created:
        return checks, None
    history = _partial_statuses(client, repository, ref["head_sha"], parse_time)
    if history is None:
        return checks, None
    # Keep statuses published before pr-required.yml created_at: an independent
    # pull_request_target guard often finishes first. Candidate binding stays in
    # BASE_SHA/TIP_SHA log checks inside _status_matches.
    dated = [
        (timestamp, row)
        for row in history
        if (timestamp := parse_time(row.get("created_at"))) is not None
    ]
    before = sorted(
        (item for item in dated if item[0] <= gate_done),
        key=lambda item: (item[0], item[1].get("id") or 0),
    )
    after = sorted(
        (item for item in dated if item[0] > gate_done),
        key=lambda item: (item[0], item[1].get("id") or 0),
    )
    # Observe the status effective at gate completion or the first qualifying
    # later transition. Its independent guard run must already exist at gate
    # completion; do not borrow a guard run created later for the same HEAD.
    ceiling = parse_time(run.get("next_attempt_at"))
    candidates = before[-1:] + [
        item for item in after if ceiling is None or item[0] < ceiling
    ]
    for stamp, status in candidates:
        if not _status_matches(client, repository, status, ref, gate_done, parse_time):
            continue
        checks[_PARTIAL_CONTEXT] = {
            key: status.get(key) for key in ("id", "state", "created_at", "target_url")
        }
        if status.get("state") == "success":
            return checks, max(stamp, gate_done)
    return checks, None


def _pull_request_number(
    client: EvidenceClient,
    repository: str,
    run: dict[str, Any],
    head: str | None,
    parse_time: ParseTime,
) -> int | None:
    created = parse_time(run.get("created_at"))
    if not head or created is None or run.get("event") != "pull_request":
        return None
    candidates = run.get("pull_requests")
    if not candidates:
        candidates = _fetch(
            client, f"repos/{repository}/commits/{head}/pulls?per_page=100"
        )
        if not isinstance(candidates, list) or len(candidates) >= 100:
            return None
    matched = set()
    for item in candidates:
        row = _mapping(item)
        number = row.get("number")
        opened = parse_time(row.get("created_at"))
        closed = parse_time(row.get("closed_at"))
        if (
            type(number) is int
            and number > 0
            and _mapping(row.get("head")).get("sha") == head
            and (opened is None or opened <= created)
            and (closed is None or created <= closed)
        ):
            matched.add(number)
    return next(iter(matched)) if len(matched) == 1 else None


def observe_exact_evidence(
    client: EvidenceClient,
    repository: str,
    run: dict[str, Any],
    jobs: Sequence[dict[str, Any]],
    parse_time: ParseTime,
) -> dict[str, Any]:
    """Observe exact workflow evidence; absent or contradictory data stay null."""
    ref = _exact_ref(client, repository, run, jobs)
    commit = ref["tested_commit_sha"]
    path = run.get("path")
    graph = None
    if commit and path == ".github/workflows/pr-required.yml":
        graph = _dependencies(client, repository, path, commit)
    checks, check_time = _checks(client, repository, run, jobs, ref, parse_time)
    gate = _mapping(checks["pr-gate-complete"])
    # both_required_checks_at follows the two required checks only. Advisory
    # jobs such as pr-gate-evidence can fail the whole workflow after a
    # successful aggregator without changing that timing.
    eligible = (
        check_time
        if ref["tested_tree_sha"]
        and gate.get("conclusion") == "success"
        and run.get("status") == "completed"
        else None
    )
    return {
        **ref,
        "pull_request_number": _pull_request_number(
            client, repository, run, ref["head_sha"], parse_time
        ),
        "workflow_graph_ref": commit if graph is not None else None,
        "reusable_workflow_job_needs": _reusable_dependencies(client, repository, run),
        "workflow_job_needs": graph,
        "required_checks": checks,
        "both_required_checks_at": eligible.isoformat() if eligible else None,
    }
