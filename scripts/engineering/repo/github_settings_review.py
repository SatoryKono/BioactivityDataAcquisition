"""Read-only, evidence-producing review of live GitHub repository settings."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypedDict
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[3]
if __package__ in {None, ""}:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.engineering.common.repo_paths import (
    resolve_cli_path,
    resolve_output_path,
)
from scripts.engineering.repo.check_github_actions_runtime_policy import (
    selected_actions_patterns,
)

_REPO_VIEW = ("repo", "view", "--json", "nameWithOwner,defaultBranchRef")
_GITHUB_DIRNAME = ".github"
_CODEQL_HOSTED_WORKFLOW_PATH = "dynamic/github-code-scanning/codeql"
ControlResult = tuple[bool | None, str]


class _CaptureOptions(TypedDict):
    capture_output: bool
    check: bool
    encoding: str
    errors: str
    text: Literal[True]


_CAPTURED_TEXT: _CaptureOptions = {
    "capture_output": True,
    "check": False,
    "encoding": "utf-8",
    "errors": "replace",
    "text": True,
}


class GitHubReviewError(RuntimeError):
    """Raised when the review cannot collect required public metadata."""


def _safe_error(value: str) -> str:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    message = lines[0] if lines else "GitHub API request failed"
    if "token" in message.casefold() or "credential" in message.casefold():
        return "GitHub authentication failed"
    return message[:240]


def _dotenv_tokens(repo_root: Path) -> list[str]:
    env_path = repo_root / ".env"
    if not env_path.is_file():
        return []
    accepted = {
        "GITHUB_TOKEN",
        "GITHUB_PERSONAL_ACCESS_TOKEN",
        "GITHUB_CDX_PERSONAL_ACCESS_TOKEN",
    }
    tokens: list[str] = []
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() not in accepted:
            continue
        token = value.strip().strip("'").strip('"')
        if token and token not in tokens:
            tokens.append(token)
    return tokens


class ReadOnlyGitHubClient:
    """Small gh wrapper that rejects mutating command surfaces."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        explicit = [
            os.environ.get("GH_TOKEN", ""),
            os.environ.get("GITHUB_TOKEN", ""),
        ]
        self._tokens = [
            token for token in [*explicit, *_dotenv_tokens(repo_root)] if token
        ]
        self._active_token: str | None = None

    @staticmethod
    def assert_read_only(args: Sequence[str]) -> None:
        if tuple(args) == _REPO_VIEW:
            return
        if (
            len(args) in (2, 3)
            and args[0] == "api"
            and args[1].startswith("repos/")
            and not any(ch.isspace() for ch in args[1])
            and (len(args) == 2 or args[2] == "--silent")
        ):
            return
        raise GitHubReviewError("mutating or unsupported gh command rejected")

    def _environment(self, token: str | None) -> dict[str, str]:
        environment = os.environ.copy()
        if token:
            environment["GH_TOKEN"] = token
        return environment

    def _authenticate(self) -> None:
        if self._active_token is not None:
            return
        candidates: list[str | None] = list(dict.fromkeys(self._tokens))
        if not candidates:
            candidates.append(None)
        for candidate in candidates:
            completed = subprocess.run(
                # The workflow token is an installation token, without a /user.
                ["gh", "api", "rate_limit", "--silent"],
                cwd=self.repo_root,
                env=self._environment(candidate),
                **_CAPTURED_TEXT,
            )
            if completed.returncode == 0:
                self._active_token = candidate or ""
                return
        raise GitHubReviewError("no working GitHub credential is available")

    def run(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.assert_read_only(args)
        self._authenticate()
        return subprocess.run(
            ["gh", *args],
            cwd=self.repo_root,
            env=self._environment(self._active_token),
            **_CAPTURED_TEXT,
        )

    def json(self, args: Sequence[str]) -> Any:
        completed = self.run(args)
        if completed.returncode != 0:
            raise GitHubReviewError(_safe_error(completed.stderr))
        if not completed.stdout.strip():
            return {}
        return json.loads(completed.stdout)

    def api_optional(self, endpoint: str) -> dict[str, Any]:
        completed = self.run(["api", endpoint])
        if completed.returncode != 0:
            return {
                "available": False,
                "reason": _safe_error(completed.stderr),
            }
        payload: Any = {}
        if completed.stdout.strip():
            payload = json.loads(completed.stdout)
        return {"available": True, "payload": payload}

    def api_enabled(self, endpoint: str) -> dict[str, Any]:
        completed = self.run(["api", endpoint, "--silent"])
        if completed.returncode == 0:
            return {
                "available": True,
                "enabled": True,
                "reason": "",
            }
        if "HTTP 404" in completed.stderr:
            return {
                "available": True,
                "enabled": False,
                "reason": "HTTP 404: setting is disabled or not configured",
            }
        return {
            "available": False,
            "enabled": None,
            "reason": _safe_error(completed.stderr),
        }

    def api_pages(self, endpoint: str, *, page_size: int = 100) -> list[Any]:
        collected: list[Any] = []
        for page in range(1, 101):
            separator = "&" if "?" in endpoint else "?"
            payload = self.json(
                [
                    "api",
                    f"{endpoint}{separator}per_page={page_size}&page={page}",
                ]
            )
            if not isinstance(payload, list):
                raise GitHubReviewError(f"expected list payload from {endpoint}")
            collected.extend(payload)
            if len(payload) < page_size:
                break
        return collected


def _git_head(repo_root: Path, source_ref: str = "HEAD") -> str:
    if (
        source_ref.startswith("-")
        or re.fullmatch(r"[A-Za-z0-9_./^~:-]+", source_ref) is None
    ):
        raise GitHubReviewError("invalid source git ref")
    completed = subprocess.run(
        ["git", "rev-parse", "--verify", source_ref + "^{commit}"],
        cwd=repo_root,
        **_CAPTURED_TEXT,
    )
    return completed.stdout.strip() if completed.returncode == 0 else "unavailable"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _classification(
    name: str,
    *,
    canonical: set[str],
    aliases: dict[str, str],
    deprecated: set[str],
) -> tuple[str, str | None]:
    if name in canonical:
        return "canonical", None
    if name in aliases:
        return "deprecated", aliases[name]
    if name in deprecated:
        return "deprecated", None
    return "retained", None


def _workflow_health(runs: Iterable[dict[str, Any]]) -> dict[str, Any]:
    normalized = list(runs)
    conclusions = Counter(
        str(run.get("conclusion") or run.get("status") or "unknown")
        for run in normalized
    )
    failures = [
        {
            "name": run.get("name"),
            "conclusion": run.get("conclusion"),
            "started_at": run.get("run_started_at"),
            "url": run.get("html_url"),
        }
        for run in normalized
        if run.get("conclusion") in {"failure", "timed_out", "cancelled"}
    ][:10]
    return {
        "sample_size": len(normalized),
        "conclusions": dict(sorted(conclusions.items())),
        "recent_non_successful": failures,
    }


def _hosted_codeql_workflows(
    client: ReadOnlyGitHubClient, repository: str
) -> list[dict[str, Any]]:
    hosted: list[dict[str, Any]] = []
    for page in range(1, 11):
        payload = client.json(
            [
                "api",
                f"repos/{repository}/actions/workflows?per_page=100&page={page}",
            ]
        )
        if not isinstance(payload, dict):
            raise GitHubReviewError("expected object payload from actions/workflows")
        items = payload.get("workflows") or []
        if not isinstance(items, list):
            raise GitHubReviewError("expected workflows list from actions/workflows")
        hosted.extend(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "path": item.get("path"),
                "state": item.get("state"),
            }
            for item in items
            if str(item.get("path") or "") == _CODEQL_HOSTED_WORKFLOW_PATH
        )
        if len(items) < 100:
            break
    return hosted


def _read_governed_ruleset(
    client: ReadOnlyGitHubClient,
    repository: str,
    rulesets: list[dict[str, Any]],
    expected_id: int,
) -> dict[str, Any]:
    """Only use a positive integer returned by the repository listing in argv."""
    for item in rulesets:
        rule_id = item.get("id")
        if type(rule_id) is int and rule_id > 0 and rule_id == expected_id:
            return client.api_optional(f"repos/{repository}/rulesets/{rule_id:d}")
    return {"available": False, "reason": "governed ruleset not listed"}


def collect_snapshot(
    client: ReadOnlyGitHubClient,
    repo_root: Path,
    policy: dict[str, Any],
    *,
    now: datetime | None = None,
    source_git_ref: str = "HEAD",
) -> dict[str, Any]:
    generated_at = (now or datetime.now(UTC)).astimezone(UTC)
    identity = client.json(_REPO_VIEW)
    repository = identity["nameWithOwner"]
    repo_payload = client.json(["api", f"repos/{repository}"])
    rulesets = client.api_pages(f"repos/{repository}/rulesets")
    labels_payload = client.api_pages(f"repos/{repository}/labels")
    environments_payload = client.json(
        ["api", f"repos/{repository}/environments?per_page=100"]
    )
    runs_payload = client.json(["api", f"repos/{repository}/actions/runs?per_page=100"])

    label_policy = policy["labels"]
    canonical = set(label_policy["canonical"])
    aliases = dict(label_policy["aliases"])
    deprecated = set(label_policy["deprecated_without_replacement"])
    labels: list[dict[str, Any]] = []
    for item in labels_payload:
        classification, replacement = _classification(
            item["name"],
            canonical=canonical,
            aliases=aliases,
            deprecated=deprecated,
        )
        labels.append(
            {
                "name": item["name"],
                "description": item.get("description") or "",
                "color": item.get("color") or "",
                "classification": classification,
                "replacement": replacement,
            }
        )
    labels.sort(key=lambda item: item["name"].casefold())

    issue_template_dir = repo_root / _GITHUB_DIRNAME / "ISSUE_TEMPLATE"
    issue_files = sorted(
        path.name for path in issue_template_dir.iterdir() if path.is_file()
    )
    form_files = [
        name
        for name in issue_files
        if Path(name).suffix.casefold() in {".yml", ".yaml"} and name != "config.yml"
    ]
    codeowners_candidates = [
        repo_root / _GITHUB_DIRNAME / "CODEOWNERS",
        repo_root / "CODEOWNERS",
        repo_root / "docs" / "CODEOWNERS",
    ]
    codeowners_path = next(
        (path for path in codeowners_candidates if path.is_file()),
        None,
    )
    security_analysis = repo_payload.get("security_and_analysis") or {}
    default_branch_ref = identity.get("defaultBranchRef") or {}
    default_branch = default_branch_ref.get("name") or repo_payload.get(
        "default_branch"
    )
    default_branch_rules = (
        client.api_optional(
            f"repos/{repository}/rules/branches/{quote(default_branch, safe='')}"
        )
        if default_branch
        else {"available": False, "reason": "default branch could not be discovered"}
    )

    return {
        "schema_version": "1.0",
        "generated_at": generated_at.isoformat(),
        "source": {
            "git_head": _git_head(repo_root, source_git_ref),
            "git_ref": source_git_ref,
            "policy_sha256": _sha256(
                repo_root / "configs" / "quality" / "github_governance_policy.json"
            ),
            "tool_sha256": _sha256(Path(__file__).resolve()),
        },
        "repository": {
            "name_with_owner": repository,
            "default_branch": default_branch,
            "visibility": repo_payload.get("visibility"),
            "archived": repo_payload.get("archived"),
        },
        "settings": {
            "has_wiki": repo_payload.get("has_wiki"),
            "allow_squash_merge": repo_payload.get("allow_squash_merge"),
            "allow_merge_commit": repo_payload.get("allow_merge_commit"),
            "allow_rebase_merge": repo_payload.get("allow_rebase_merge"),
            "delete_branch_on_merge": repo_payload.get("delete_branch_on_merge"),
            "allow_auto_merge": repo_payload.get("allow_auto_merge"),
            "secret_scanning": (security_analysis.get("secret_scanning") or {}).get(
                "status"
            ),
            "secret_scanning_push_protection": (
                security_analysis.get("secret_scanning_push_protection") or {}
            ).get("status"),
            "secret_scanning_validity_checks": (
                security_analysis.get("secret_scanning_validity_checks") or {}
            ).get("status"),
            "secret_scanning_non_provider_patterns": (
                security_analysis.get("secret_scanning_non_provider_patterns") or {}
            ).get("status"),
        },
        "rulesets": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "enforcement": item.get("enforcement"),
                "target": item.get("target"),
            }
            for item in rulesets
        ],
        "default_branch_rules": default_branch_rules,
        "governed_ruleset": _read_governed_ruleset(
            client,
            repository,
            rulesets,
            policy["default_branch_required_checks"]["ruleset_id"],
        ),
        "workflow_permissions": client.api_optional(
            f"repos/{repository}/actions/permissions/workflow"
        ),
        "actions_permissions": client.api_optional(
            f"repos/{repository}/actions/permissions"
        ),
        "actions_selected": client.api_optional(
            f"repos/{repository}/actions/permissions/selected-actions"
        ),
        "environments": _enrich_agent_runtime_environments(
            client,
            repository,
            [
                {
                    "name": item.get("name"),
                    "protection_rules": item.get("protection_rules") or [],
                    "deployment_branch_policy": item.get("deployment_branch_policy"),
                }
                for item in environments_payload.get("environments", [])
            ],
            policy,
        ),
        "dependabot": {
            "alerts": client.api_enabled(f"repos/{repository}/vulnerability-alerts"),
            "security_updates": client.api_enabled(
                f"repos/{repository}/automated-security-fixes"
            ),
        },
        "codeql": {
            "advanced_workflow_exists": (
                repo_root / ".github" / "workflows" / "codeql.yml"
            ).is_file(),
            "default_setup": client.api_optional(
                f"repos/{repository}/code-scanning/default-setup"
            ),
            "hosted_default_workflows": _hosted_codeql_workflows(client, repository),
        },
        "codeowners": {
            "exists": codeowners_path is not None,
            "path": (
                codeowners_path.relative_to(repo_root).as_posix()
                if codeowners_path
                else None
            ),
        },
        "issue_intake": {
            "files": issue_files,
            "forms": form_files,
            "config_exists": (issue_template_dir / "config.yml").is_file(),
        },
        "labels": {
            "count": len(labels),
            "classification_counts": dict(
                sorted(Counter(item["classification"] for item in labels).items())
            ),
            "items": labels,
        },
        "workflow_health": _workflow_health(runs_payload.get("workflow_runs", [])),
    }


def _optional_payload_value(container: dict[str, Any], key: str) -> Any:
    if not container.get("available"):
        return None
    payload = container.get("payload")
    return payload.get(key) if isinstance(payload, dict) else None


def _default_branch_rules(
    snapshot: dict[str, Any],
) -> tuple[list[dict[str, Any]] | None, str]:
    response = snapshot.get("default_branch_rules", {})
    if not response.get("available"):
        return None, response.get(
            "reason"
        ) or "effective branch rules were not collected"
    payload = response.get("payload")
    if not isinstance(payload, list) or not all(
        isinstance(rule, dict) for rule in payload
    ):
        return None, "unexpected effective branch rules payload"
    return payload, ""


def _control_active_ruleset(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    rules, reason = _default_branch_rules(snapshot)
    if rules is None:
        return None, reason
    active = sorted(
        {
            rule["ruleset_id"]
            for rule in rules
            if isinstance(rule.get("ruleset_id"), int)
        }
    )
    return bool(active), f"active rulesets on default branch: {active or 'none'}"


def _control_default_branch_required_checks(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    rules, reason = _default_branch_rules(snapshot)
    if rules is None:
        return None, reason
    expected = policy["default_branch_required_checks"]
    ruleset_id = expected["ruleset_id"]
    status_rules = [
        rule
        for rule in rules
        if rule.get("type") == "required_status_checks"
        and rule.get("ruleset_id") == ruleset_id
    ]
    if len(status_rules) != 1:
        return (
            False,
            f"ruleset {ruleset_id}: expected one effective required-status rule, found {len(status_rules)}",
        )
    parameters = status_rules[0].get("parameters")
    if not isinstance(parameters, dict):
        return None, f"ruleset {ruleset_id}: required-status parameters unavailable"
    strict = parameters.get("strict_required_status_checks_policy")
    checks = parameters.get("required_status_checks")
    if not isinstance(checks, list):
        return (
            False if strict is False else None,
            f"ruleset {ruleset_id}: strict={strict}; required checks unavailable",
        )
    publishers = {
        check["context"]: check.get("integration_id")
        for check in checks
        if isinstance(check, dict) and isinstance(check.get("context"), str)
    }
    evidence = f"ruleset {ruleset_id}; strict={strict}; contexts={dict(sorted(publishers.items()))}"
    if (
        strict is False
        or publishers != expected["contexts"]
        or len(checks) != len(publishers)
    ):
        return False, evidence
    return (True if strict is True else None), evidence


def _control_default_branch_no_bypass(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    ruleset_id = policy["default_branch_required_checks"]["ruleset_id"]
    response = snapshot.get("governed_ruleset", {})
    # A visible violation takes precedence over missing fields in the same GET.
    observed = _optional_payload_value(response, "id")
    target = _optional_payload_value(response, "target")
    enforcement = _optional_payload_value(response, "enforcement")
    actors = _optional_payload_value(response, "bypass_actors")
    count = len(actors) if isinstance(actors, list) else None
    evidence = (
        f"ruleset {observed}; target={target}; enforcement={enforcement}; "
        f"bypass actors={count}"
    )
    if (
        (observed is not None and observed != ruleset_id)
        or (target is not None and target != "branch")
        or (enforcement is not None and enforcement != "active")
        or count
    ):
        return False, evidence
    if None in (observed, target, enforcement, count):
        return None, response.get("reason") or evidence
    return True, evidence


def _control_default_branch_guardrails(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    rules, reason = _default_branch_rules(snapshot)
    if rules is None:
        return None, reason
    ruleset_id = policy["default_branch_required_checks"]["ruleset_id"]
    governed = [rule for rule in rules if rule.get("ruleset_id") == ruleset_id]
    missing = {"deletion", "non_fast_forward", "pull_request"} - {
        rule.get("type") for rule in governed
    }
    if missing:
        return False, f"ruleset {ruleset_id}: missing {sorted(missing)}"
    pr = next(rule for rule in governed if rule.get("type") == "pull_request")
    parameters = pr.get("parameters")
    if not isinstance(parameters, dict):
        return None, f"ruleset {ruleset_id}: PR parameters unavailable"
    resolved = parameters.get("required_review_thread_resolution")
    if resolved is None:
        return None, f"ruleset {ruleset_id}: thread resolution unavailable"
    return (
        resolved is True,
        f"ruleset {ruleset_id}: deletion and force push blocked; resolve threads={resolved}",
    )


def _control_workflow_token_permissions(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    response = snapshot.get("workflow_permissions", {})
    default = _optional_payload_value(response, "default_workflow_permissions")
    approval = _optional_payload_value(response, "can_approve_pull_request_reviews")
    evidence = f"default={default}; can approve PRs={approval}"
    if default == "write" or approval is True:
        return False, evidence
    if default != "read" or approval is not False:
        return None, response.get("reason") or evidence
    return True, evidence


def _control_sha_pinning_required(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = _optional_payload_value(
        snapshot["actions_permissions"], "sha_pinning_required"
    )
    if value is None:
        return None, f"sha_pinning_required={value}"
    return value is True, f"sha_pinning_required={value}"


def _control_protected_environments(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    by_name = {item["name"]: item for item in snapshot["environments"]}
    missing: list[str] = []
    unprotected: list[str] = []
    for name in policy["protected_environments"]:
        item = by_name.get(name)
        if item is None:
            missing.append(name)
        elif not item["protection_rules"] and not item["deployment_branch_policy"]:
            unprotected.append(name)
    evidence = f"missing={missing or 'none'}; unprotected={unprotected or 'none'}"
    return not missing and not unprotected, evidence


def _control_dependabot_security_updates(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    alerts = snapshot["dependabot"]["alerts"].get("enabled")
    updates = snapshot["dependabot"]["security_updates"].get("enabled")
    evidence = f"alerts={alerts}; security_updates={updates}"
    if alerts is None or updates is None:
        return None, evidence
    return alerts is True and updates is True, evidence


def _control_advanced_codeql(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    exists = snapshot["codeql"]["advanced_workflow_exists"]
    return exists, f"{_GITHUB_DIRNAME}/workflows/codeql.yml exists={exists}"


def _control_codeql_default_setup_off(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    container = snapshot.get("codeql", {}).get("default_setup") or {}
    if not container.get("available"):
        return None, f"default_setup unavailable: {container.get('reason')}"
    payload = container.get("payload")
    if not isinstance(payload, dict):
        return None, "default_setup payload missing"
    state = payload.get("state")
    hosted = snapshot.get("codeql", {}).get("hosted_default_workflows") or []
    hosted_states = [item.get("state") for item in hosted]
    evidence = f"state={state}; hosted={hosted_states or 'none'}"
    return state == "not-configured", evidence


def _control_secret_scanning(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = snapshot["settings"]["secret_scanning"]
    if value is None:
        return None, f"secret_scanning={value}"
    return value == "enabled", f"secret_scanning={value}"


def _control_secret_scanning_validity(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = snapshot["settings"].get("secret_scanning_validity_checks")
    if value is None:
        return None, f"secret_scanning_validity_checks={value}"
    return value == "enabled", f"secret_scanning_validity_checks={value}"


def _control_secret_scanning_non_provider_off(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = snapshot["settings"].get("secret_scanning_non_provider_patterns")
    if value is None:
        return None, f"secret_scanning_non_provider_patterns={value}"
    return (
        value == "disabled",
        f"secret_scanning_non_provider_patterns={value}",
    )


def _control_allowed_actions_selected(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    allowed = _optional_payload_value(
        snapshot["actions_permissions"], "allowed_actions"
    )
    sha_pin = _optional_payload_value(
        snapshot["actions_permissions"], "sha_pinning_required"
    )
    if allowed is None or sha_pin is None:
        return None, f"allowed_actions={allowed}; sha_pinning_required={sha_pin}"
    passed = allowed == "selected" and sha_pin is True
    return passed, f"allowed_actions={allowed}; sha_pinning_required={sha_pin}"


def _control_selected_actions_cover_allowlist(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    allowed = _optional_payload_value(
        snapshot["actions_permissions"], "allowed_actions"
    )
    if allowed is None:
        return None, f"allowed_actions={allowed}"
    if allowed != "selected":
        return False, f"allowed_actions={allowed}"
    selected = snapshot.get("actions_selected") or {}
    if not selected.get("available"):
        return None, f"selected-actions unavailable: {selected.get('reason')}"
    payload = selected.get("payload")
    if not isinstance(payload, dict):
        return None, "selected-actions payload missing"
    patterns = set(payload.get("patterns_allowed") or [])
    expected = set(selected_actions_patterns())
    missing = sorted(expected - patterns)
    extra = sorted(patterns - expected)
    github_owned = payload.get("github_owned_allowed") is True
    verified = payload.get("verified_allowed") is False
    passed = github_owned and verified and not missing and not extra
    evidence = (
        f"github_owned_allowed={payload.get('github_owned_allowed')}; "
        f"verified_allowed={payload.get('verified_allowed')}; "
        f"missing={missing or 'none'}; extra={extra or 'none'}"
    )
    return passed, evidence


def _control_unused_environments_absent(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    unused = list(policy.get("unused_environments") or [])
    present_names = {item["name"] for item in snapshot["environments"]}
    present = sorted(name for name in unused if name in present_names)
    return not present, f"present={present or 'none'}"


def _agent_runtime_branch_allowed(env_name: str, policy_name: str) -> bool:
    if policy_name == f"{env_name}/**":
        return True
    return policy_name.startswith(f"{env_name}/") and policy_name != env_name


def _agent_runtime_custom_branch_policy(item: dict[str, Any]) -> bool:
    branch_policy = item.get("deployment_branch_policy") or {}
    return (
        isinstance(branch_policy, dict)
        and branch_policy.get("custom_branch_policies") is True
    )


def _agent_runtime_branch_findings(name: str, item: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    if not _agent_runtime_custom_branch_policy(item):
        findings.append(f"{name}:not_custom")
    policies = item.get("deployment_branch_policies")
    if not isinstance(policies, list):
        return findings
    policy_names = [str(row.get("name") or "") for row in policies]
    if not policy_names:
        findings.append(f"{name}:empty")
        return findings
    findings.extend(
        f"{name}:{policy_name}"
        for policy_name in policy_names
        if not _agent_runtime_branch_allowed(name, policy_name)
    )
    return findings


def _agent_runtime_secret_finding(name: str, item: dict[str, Any]) -> str | None:
    secret_count = item.get("secret_count")
    if isinstance(secret_count, int) and secret_count != 0:
        return f"{name}={secret_count}"
    return None


def _agent_runtime_item_findings(
    name: str, item: dict[str, Any] | None
) -> tuple[str | None, str | None, list[str], str | None]:
    if item is None:
        return name, None, [], None
    unprotected = None if (item.get("protection_rules") or []) else name
    return (
        None,
        unprotected,
        _agent_runtime_branch_findings(name, item),
        _agent_runtime_secret_finding(name, item),
    )


def _enrich_agent_runtime_environments(
    client: ReadOnlyGitHubClient,
    repository: str,
    environments: list[dict[str, Any]],
    policy: dict[str, Any],
) -> list[dict[str, Any]]:
    names = {str(name) for name in (policy.get("agent_runtime_environments") or [])}
    enriched: list[dict[str, Any]] = []
    for item in environments:
        name = str(item.get("name") or "")
        if name not in names:
            enriched.append(item)
            continue
        policies_container = client.api_optional(
            f"repos/{repository}/environments/{name}/deployment-branch-policies"
        )
        secrets_container = client.api_optional(
            f"repos/{repository}/environments/{name}/secrets"
        )
        branch_policies: list[dict[str, Any]] | None = None
        if policies_container.get("available"):
            payload = policies_container.get("payload") or {}
            branch_policies = [
                {"name": row.get("name"), "type": row.get("type")}
                for row in (payload.get("branch_policies") or [])
            ]
        secret_count: int | None = None
        if secrets_container.get("available"):
            payload = secrets_container.get("payload") or {}
            raw = payload.get("total_count")
            secret_count = int(raw) if isinstance(raw, int) else None
        enriched.append(
            {
                **item,
                "deployment_branch_policies": branch_policies,
                "secret_count": secret_count,
            }
        )
    return enriched


def _control_agent_runtime_environment_protected(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    names = [str(name) for name in (policy.get("agent_runtime_environments") or [])]
    protected = {str(name) for name in (policy.get("protected_environments") or [])}
    overlap = sorted(set(names) & protected)
    if overlap:
        return False, f"overlap_with_publish={overlap}"
    by_name = {item["name"]: item for item in snapshot["environments"]}
    missing: list[str] = []
    unprotected: list[str] = []
    bad_branch: list[str] = []
    secrets: list[str] = []
    for name in names:
        miss, unprot, branches, secret = _agent_runtime_item_findings(
            name, by_name.get(name)
        )
        if miss is not None:
            missing.append(miss)
            continue
        if unprot is not None:
            unprotected.append(unprot)
        bad_branch.extend(branches)
        if secret is not None:
            secrets.append(secret)
    evidence = (
        f"missing={missing or 'none'}; unprotected={unprotected or 'none'}; "
        f"branch={bad_branch or 'ok'}; secrets={secrets or 'none'}"
    )
    passed = not missing and not unprotected and not bad_branch and not secrets
    return passed, evidence


def _control_codeowners(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = snapshot["codeowners"]["exists"]
    return value, f"path={snapshot['codeowners']['path']}"


def _control_squash_only(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    settings = snapshot["settings"]
    squash = settings.get("allow_squash_merge")
    merge = settings.get("allow_merge_commit")
    rebase = settings.get("allow_rebase_merge")
    evidence = f"squash={squash}; merge_commit={merge}; rebase={rebase}"
    if squash is False or merge is True or rebase is True:
        return False, evidence
    rules, reason = _default_branch_rules(snapshot)
    if rules is None:
        return None, f"{evidence}; {reason}"
    ruleset_id = policy["default_branch_required_checks"]["ruleset_id"]
    pr_rules = [
        rule
        for rule in rules
        if rule.get("type") == "pull_request" and rule.get("ruleset_id") == ruleset_id
    ]
    if len(pr_rules) != 1:
        return False, f"{evidence}; ruleset {ruleset_id}: {len(pr_rules)} PR rules"
    parameters = pr_rules[0].get("parameters")
    methods = (
        parameters.get("allowed_merge_methods")
        if isinstance(parameters, dict)
        else None
    )
    if not isinstance(methods, list):
        return None, f"{evidence}; ruleset {ruleset_id}: merge methods unavailable"
    evidence = f"{evidence}; ruleset {ruleset_id}: {methods}"
    if methods != ["squash"]:
        return False, evidence
    if squash is not True or merge is not False or rebase is not False:
        return None, f"{evidence}; repository merge settings unavailable"
    return True, evidence


def _control_wiki_disabled(
    snapshot: dict[str, Any], _policy: dict[str, Any]
) -> ControlResult:
    value = snapshot["settings"]["has_wiki"]
    if value is None:
        return None, f"has_wiki={value}"
    return value is False, f"has_wiki={value}"


def _control_issue_forms(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    intake = policy["issue_intake"]
    expected = set(intake["primary_forms"] + intake["specialized_forms"])
    actual = set(snapshot["issue_intake"]["forms"])
    value = actual == expected and snapshot["issue_intake"]["config_exists"]
    evidence = (
        f"forms={sorted(actual)}; config_exists="
        f"{snapshot['issue_intake']['config_exists']}"
    )
    return value, evidence


def _control_automation_labels(
    snapshot: dict[str, Any], policy: dict[str, Any]
) -> ControlResult:
    actual = {item["name"] for item in snapshot["labels"]["items"]}
    missing = sorted(set(policy["labels"]["automation_required"]) - actual)
    return not missing, f"missing={missing or 'none'}"


_CONTROL_CHECKS: dict[
    str, Callable[[dict[str, Any], dict[str, Any]], ControlResult]
] = {
    "active_ruleset": _control_active_ruleset,
    "default_branch_required_checks": _control_default_branch_required_checks,
    "default_branch_no_bypass": _control_default_branch_no_bypass,
    "default_branch_guardrails": _control_default_branch_guardrails,
    "workflow_token_permissions": _control_workflow_token_permissions,
    "sha_pinning_required": _control_sha_pinning_required,
    "protected_environments": _control_protected_environments,
    "dependabot_security_updates": _control_dependabot_security_updates,
    "advanced_codeql": _control_advanced_codeql,
    "codeql_default_setup_off": _control_codeql_default_setup_off,
    "secret_scanning": _control_secret_scanning,
    "secret_scanning_validity": _control_secret_scanning_validity,
    "secret_scanning_non_provider_off": _control_secret_scanning_non_provider_off,
    "allowed_actions_selected": _control_allowed_actions_selected,
    "selected_actions_cover_allowlist": _control_selected_actions_cover_allowlist,
    "unused_environments_absent": _control_unused_environments_absent,
    "agent_runtime_environment_protected": (
        _control_agent_runtime_environment_protected
    ),
    "codeowners": _control_codeowners,
    "squash_only": _control_squash_only,
    "wiki_disabled": _control_wiki_disabled,
    "issue_forms": _control_issue_forms,
    "automation_labels": _control_automation_labels,
}


def _check_control(
    check: str,
    snapshot: dict[str, Any],
    policy: dict[str, Any],
) -> ControlResult:
    handler = _CONTROL_CHECKS.get(check)
    if handler is None:
        raise GitHubReviewError(f"unknown governance control: {check}")
    return handler(snapshot, policy)


def _control_status(passed: bool | None) -> str:
    if passed is True:
        return "pass"
    if passed is None:
        return "unavailable"
    return "drift"


def evaluate_snapshot(
    snapshot: dict[str, Any],
    policy: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    reviewed_at = (now or datetime.fromisoformat(snapshot["generated_at"])).astimezone(
        UTC
    )
    results: list[dict[str, Any]] = []
    for control in policy["controls"]:
        passed, evidence = _check_control(control["check"], snapshot, policy)
        status = _control_status(passed)
        due_date = (
            (reviewed_at + timedelta(days=control["due_days"])).date().isoformat()
        )
        known_issue = control.get("known_issue")
        exception = control.get("accepted_exception")
        repository = snapshot.get("repository", {})
        if status == "pass":
            decision = "No action required."
        elif (
            status == "drift"
            and control["id"] == "GH-SECRET-002"
            and exception
            and known_issue
            and repository.get("name_with_owner") == exception["repository"]
            and repository.get("visibility") == "public"
            and snapshot["settings"]["secret_scanning_validity_checks"] == "disabled"
            and reviewed_at.date() < date.fromisoformat(exception["review_on"])
        ):
            status = "accepted_exception"
            due_date = exception["review_on"]
            decision = f"{exception['reason']} (#{known_issue}). Recheck eligibility."
        elif status == "unavailable":
            decision = "Repeat the read with sufficient access; no result verified."
        elif exception:
            decision = f"Reassess exception #{known_issue}; it does not cover this observation."
        elif known_issue:
            decision = f"Track remediation in existing issue #{known_issue}."
        else:
            decision = "Owner must open a labelled follow-up issue manually."
        results.append(
            {
                "id": control["id"],
                "title": control["title"],
                "status": status,
                "evidence": evidence,
                "owner": control["owner"],
                "risk": control["risk"],
                "decision": decision,
                "known_issue": known_issue,
                "due_date": due_date,
            }
        )
    counts = Counter(item["status"] for item in results)
    overall = "conformant"
    if counts["drift"] or counts["unavailable"]:
        overall = "drift"
    elif counts["accepted_exception"]:
        overall = "accepted_exception"
    return {
        "overall": overall,
        "counts": dict(sorted(counts.items())),
        "controls": results,
        "automation_mutated_github": False,
    }


def build_report(
    snapshot: dict[str, Any],
    policy: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "review": evaluate_snapshot(snapshot, policy, now=now),
        "snapshot": snapshot,
        "governance": {
            "owner": policy["owner"],
            "cadence": policy["cadence"],
            "migration": policy["migration"],
            "wiki": policy["wiki"],
        },
    }


def _md(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    snapshot = report["snapshot"]
    review = report["review"]
    lines = [
        "# GitHub settings review",
        "",
        f"- Repository: `{snapshot['repository']['name_with_owner']}`",
        f"- Discovered default branch: `{snapshot['repository']['default_branch']}`",
        f"- Generated: `{snapshot['generated_at']}`",
        f"- Git HEAD: `{snapshot['source']['git_head']}`",
        f"- Overall: **{review['overall']}**",
        "- Mutation posture: read-only; this automation did not change GitHub state.",
        "",
        "## Controls",
        "",
        "| ID | Status | Risk | Owner | Evidence | Decision | Due |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in review["controls"]:
        lines.append(
            "| {id} | {status} | {risk} | {owner} | {evidence} | {decision} | {due} |".format(
                id=_md(item["id"]),
                status=_md(item["status"]),
                risk=_md(item["risk"]),
                owner=_md(item["owner"]),
                evidence=_md(item["evidence"]),
                decision=_md(item["decision"]),
                due=_md(item["due_date"]),
            )
        )
    lines.extend(
        [
            "",
            "## Workflow health sample",
            "",
            f"- Runs sampled: {snapshot['workflow_health']['sample_size']}",
            f"- Conclusions: `{json.dumps(snapshot['workflow_health']['conclusions'], sort_keys=True)}`",
            "",
            "## Label inventory",
            "",
            f"- Total: {snapshot['labels']['count']}",
            f"- Classification counts: `{json.dumps(snapshot['labels']['classification_counts'], sort_keys=True)}`",
            "",
            "| Label | Classification | Replacement | Description |",
            "| --- | --- | --- | --- |",
        ]
    )
    for item in snapshot["labels"]["items"]:
        lines.append(
            f"| {_md(item['name'])} | {_md(item['classification'])} | "
            f"{_md(item['replacement'] or '')} | {_md(item['description'])} |"
        )
    lines.extend(
        [
            "",
            "## Escalation rule",
            "",
            "The workflow never opens or edits issues. For any drift without an existing issue, "
            "the accountable owner copies the control ID, evidence, risk, decision, and due date "
            "into a manually created `governance` issue and links this report.",
            "",
        ]
    )
    return "\n".join(lines)


def _load_policy(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
        raise GitHubReviewError("unsupported GitHub governance policy schema")
    return payload


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument(
        "--policy",
        type=Path,
        default=Path("configs/quality/github_governance_policy.json"),
    )
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--markdown-out", type=Path, required=True)
    parser.add_argument(
        "--source-git-ref",
        default="HEAD",
        help="Read-only git ref recorded as the reviewed source (default: HEAD).",
    )
    parser.add_argument("--fail-on-drift", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = resolve_cli_path(args.repo_root)
    policy_path = resolve_cli_path(args.policy, root=repo_root)
    policy = _load_policy(policy_path)
    client = ReadOnlyGitHubClient(repo_root)
    snapshot = collect_snapshot(
        client,
        repo_root,
        policy,
        source_git_ref=args.source_git_ref,
    )
    report = build_report(snapshot, policy)

    for output_path, content in (
        (args.json_out, json.dumps(report, indent=2, sort_keys=True) + "\n"),
        (args.markdown_out, render_markdown(report)),
    ):
        target = resolve_output_path(output_path, root=repo_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp, target)

    sys.stdout.write(
        "GitHub governance review: "
        f"{report['review']['overall']} "
        f"({json.dumps(report['review']['counts'], sort_keys=True)})\n"
    )
    if args.fail_on_drift and report["review"]["overall"] != "conformant":
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (GitHubReviewError, json.JSONDecodeError, OSError, ValueError) as error:
        sys.stderr.write(f"GitHub governance review failed: {error}\n")
        raise SystemExit(2) from error
