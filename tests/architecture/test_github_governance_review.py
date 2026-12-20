from __future__ import annotations

from datetime import UTC, datetime
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = ROOT / "scripts" / "engineering" / "repo" / "github_settings_review.py"
POLICY_PATH = ROOT / "configs" / "quality" / "github_governance_policy.json"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("github_settings_review", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


TOOL = _load_tool()

pytestmark = pytest.mark.architecture


def _policy() -> dict:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    assert isinstance(policy, dict)
    return policy


def _passing_snapshot() -> dict:
    policy = _policy()
    labels = [
        {
            "name": name,
            "description": "",
            "color": "ededed",
            "classification": "canonical",
            "replacement": None,
        }
        for name in policy["labels"]["automation_required"]
    ]
    return {
        "generated_at": "2026-08-30T12:00:00+00:00",
        "settings": {
            "has_wiki": False,
            "allow_squash_merge": True,
            "allow_merge_commit": False,
            "allow_rebase_merge": False,
            "secret_scanning": "enabled",
            "secret_scanning_validity_checks": "enabled",
            "secret_scanning_non_provider_patterns": "disabled",
        },
        "rulesets": [
            # Live GET 2026-09-10T02:53:01+03:00: ruleset main is active (#10267).
            {"name": "main", "enforcement": "active"}
        ],
        "governed_ruleset": {
            "available": True,
            "payload": {
                "id": 13643213,
                "target": "branch",
                "enforcement": "active",
                "bypass_actors": [],
            },
        },
        "workflow_permissions": {
            "available": True,
            "payload": {
                "default_workflow_permissions": "read",
                "can_approve_pull_request_reviews": False,
            },
        },
        "default_branch_rules": {
            "available": True,
            "payload": [
                {
                    "type": "required_status_checks",
                    "ruleset_id": 13643213,
                    "parameters": {
                        "strict_required_status_checks_policy": True,
                        "required_status_checks": [
                            {"context": "pr-gate-complete", "integration_id": 15368},
                            {
                                "context": "bioetl/no-partial-tree",
                                "integration_id": 15368,
                            },
                        ],
                    },
                },
                {
                    "type": "pull_request",
                    "ruleset_id": 13643213,
                    "parameters": {
                        "allowed_merge_methods": ["squash"],
                        "required_review_thread_resolution": True,
                    },
                },
                {"type": "deletion", "ruleset_id": 13643213},
                {"type": "non_fast_forward", "ruleset_id": 13643213},
            ],
        },
        "actions_permissions": {
            "available": True,
            "payload": {
                "sha_pinning_required": True,
                "allowed_actions": "selected",
            },
        },
        "actions_selected": {
            "available": True,
            "payload": {
                "github_owned_allowed": True,
                "verified_allowed": False,
                "patterns_allowed": TOOL.selected_actions_patterns(),
            },
        },
        "environments": [
            *[
                {
                    "name": name,
                    "protection_rules": [{"type": "required_reviewers"}],
                    "deployment_branch_policy": {
                        "protected_branches": False,
                        "custom_branch_policies": True,
                    },
                }
                for name in policy["protected_environments"]
            ],
            *[
                {
                    "name": name,
                    "protection_rules": [{"type": "required_reviewers"}],
                    "deployment_branch_policy": {
                        "protected_branches": False,
                        "custom_branch_policies": True,
                    },
                    "deployment_branch_policies": [
                        {"name": f"{name}/**", "type": "branch"}
                    ],
                    "secret_count": 0,
                }
                for name in policy.get("agent_runtime_environments") or []
            ],
        ],
        "dependabot": {
            "alerts": {"enabled": True},
            "security_updates": {"enabled": True},
        },
        "codeql": {
            "advanced_workflow_exists": True,
            "default_setup": {
                "available": True,
                "payload": {"state": "not-configured"},
            },
            "hosted_default_workflows": [],
        },
        "codeowners": {"exists": True, "path": ".github/CODEOWNERS"},
        "issue_intake": {
            "forms": sorted(
                policy["issue_intake"]["primary_forms"]
                + policy["issue_intake"]["specialized_forms"]
            ),
            "config_exists": True,
        },
        "labels": {"items": labels},
    }


def test_captured_subprocess_output_uses_utf8() -> None:
    assert TOOL._CAPTURED_TEXT["encoding"] == "utf-8"
    assert TOOL._CAPTURED_TEXT["errors"] == "replace"
    assert TOOL._CAPTURED_TEXT["text"] is True


def test_client_rejects_mutating_gh_surfaces() -> None:
    with pytest.raises(TOOL.GitHubReviewError):
        TOOL.ReadOnlyGitHubClient.assert_read_only(
            ["api", "repos/owner/repo", "-X", "PATCH"]
        )
    with pytest.raises(TOOL.GitHubReviewError):
        TOOL.ReadOnlyGitHubClient.assert_read_only(["issue", "create"])
    with pytest.raises(TOOL.GitHubReviewError):
        TOOL._git_head(ROOT, "--output=unexpected")


@pytest.mark.parametrize(
    "flag", ["--method=PUT", "-XPOST", "-fkey=value", "--input=data"]
)
def test_review_rejects_combined_flags(flag: str) -> None:
    TOOL.ReadOnlyGitHubClient.assert_read_only(["api", "repos/o/r?per_page=100&page=2"])
    with pytest.raises(TOOL.GitHubReviewError):
        TOOL.ReadOnlyGitHubClient.assert_read_only(["api", "repos/o/r", flag])
    with pytest.raises(TOOL.GitHubReviewError):
        TOOL.ReadOnlyGitHubClient.assert_read_only(["api", flag])


def test_only_listed_numeric_ruleset_ids_reach_github() -> None:
    requests = []

    class Client:
        def api_optional(self, endpoint: str) -> dict:
            requests.append(endpoint)
            return {"available": True}

    client = Client()
    for invalid in ("--method=POST", "42", -1, True):
        result = TOOL._read_governed_ruleset(client, "o/r", [{"id": invalid}], invalid)
        assert not result["available"]
    assert not TOOL._read_governed_ruleset(client, "o/r", [{"id": 43}], 42)["available"]
    assert not requests
    TOOL._read_governed_ruleset(client, "o/r", [{"id": 42}], 42)
    assert requests == ["repos/o/r/rulesets/42"]


def test_cli_paths_are_confined_but_explicit_runner_temp_is_supported(
    tmp_path: Path,
) -> None:
    assert TOOL.REPO_ROOT == ROOT
    with pytest.raises(ValueError):
        TOOL.resolve_cli_path(ROOT.parent / "outside-policy.json", root=ROOT)

    external_output = tmp_path / "github-settings-review.json"
    assert (
        TOOL.resolve_output_path(external_output, root=ROOT)
        == external_output.resolve()
    )


def test_unused_github_environments_are_not_required_protection_surfaces() -> None:
    protected = set(_policy()["protected_environments"])
    unused = set(_policy()["unused_environments"])
    agent_runtime = set(_policy()["agent_runtime_environments"])
    assert "ghcr-publish" in protected
    assert "observability-render-host" in protected
    assert unused == {"staging"}
    assert agent_runtime == {"copilot"}
    assert protected.isdisjoint(unused)
    assert protected.isdisjoint(agent_runtime)
    assert unused.isdisjoint(agent_runtime)


def test_agent_runtime_environment_requires_protected_copilot() -> None:
    now = datetime(2026, 9, 11, tzinfo=UTC)
    passing = TOOL.evaluate_snapshot(_passing_snapshot(), _policy(), now=now)
    by_id = {item["id"]: item for item in passing["controls"]}
    assert by_id["GH-ENV-003"]["status"] == "pass"

    missing = _passing_snapshot()
    missing["environments"] = [
        item for item in missing["environments"] if item["name"] != "copilot"
    ]
    drifted_missing = TOOL.evaluate_snapshot(missing, _policy(), now=now)
    by_id = {item["id"]: item for item in drifted_missing["controls"]}
    assert drifted_missing["overall"] == "drift"
    assert by_id["GH-ENV-003"]["status"] == "drift"
    assert "missing=['copilot']" in by_id["GH-ENV-003"]["evidence"]

    unprotected = _passing_snapshot()
    for item in unprotected["environments"]:
        if item["name"] == "copilot":
            item["protection_rules"] = []
            item["deployment_branch_policy"] = None
            item["deployment_branch_policies"] = [{"name": "main", "type": "branch"}]
            item["secret_count"] = 1
    drifted_unprotected = TOOL.evaluate_snapshot(unprotected, _policy(), now=now)
    by_id = {item["id"]: item for item in drifted_unprotected["controls"]}
    assert by_id["GH-ENV-003"]["status"] == "drift"
    assert "unprotected=['copilot']" in by_id["GH-ENV-003"]["evidence"]
    assert "copilot:main" in by_id["GH-ENV-003"]["evidence"]
    assert "secrets=['copilot=1']" in by_id["GH-ENV-003"]["evidence"]


def test_unknown_labels_are_retained_by_default() -> None:
    classification, replacement = TOOL._classification(
        "project-specific-label",
        canonical={"bug"},
        aliases={"docs": "documentation"},
        deprecated={"obsolete"},
    )
    assert classification == "retained"
    assert replacement is None


def test_evaluation_maps_drift_to_existing_issues() -> None:
    snapshot = _passing_snapshot()
    snapshot["settings"]["has_wiki"] = True
    snapshot["labels"]["items"] = []

    result = TOOL.evaluate_snapshot(
        snapshot,
        _policy(),
        now=datetime(2026, 8, 30, tzinfo=UTC),
    )
    by_id = {item["id"]: item for item in result["controls"]}

    assert result["overall"] == "drift"
    assert by_id["GH-WIKI-001"]["known_issue"] == 9787
    assert by_id["GH-WIKI-001"]["status"] == "drift"
    assert by_id["GH-LABELS-001"]["known_issue"] == 9787
    assert result["automation_mutated_github"] is False


def test_disabled_rulesets_are_gh_ruleset_001_drift() -> None:
    """Disabled rulesets fail GH-RULESET-001 even after #10267 activation."""
    snapshot = _passing_snapshot()
    snapshot["rulesets"] = [
        {"name": "main", "enforcement": "disabled"},
        {"name": "release-tags", "enforcement": "active", "target": "tag"},
    ]
    snapshot["default_branch_rules"]["payload"] = []
    result = TOOL.evaluate_snapshot(
        snapshot,
        _policy(),
        now=datetime(2026, 9, 10, tzinfo=UTC),
    )
    by_id = {item["id"]: item for item in result["controls"]}

    assert result["overall"] == "drift"
    assert by_id["GH-RULESET-001"]["status"] == "drift"
    assert (
        "active rulesets on default branch: none" in by_id["GH-RULESET-001"]["evidence"]
    )
    assert by_id["GH-RULESET-002"]["status"] == "drift"


@pytest.mark.parametrize(
    "defect", ["missing", "publisher", "strict", "other-ruleset", "duplicate"]
)
def test_required_checks_report_drift_from_effective_branch_rules(defect: str) -> None:
    snapshot = _passing_snapshot()
    rule = snapshot["default_branch_rules"]["payload"][0]
    params = rule["parameters"]
    checks = params["required_status_checks"]
    if defect == "missing":
        checks.pop()
    elif defect == "publisher":
        checks[0]["integration_id"] = None
    elif defect == "strict":
        params["strict_required_status_checks_policy"] = False
    elif defect == "other-ruleset":
        rule["ruleset_id"] = 1
    else:
        checks.append(checks[0])

    result = TOOL.evaluate_snapshot(snapshot, _policy())
    by_id = {item["id"]: item for item in result["controls"]}
    assert by_id["GH-RULESET-001"]["status"] == "pass"
    assert by_id["GH-RULESET-002"]["status"] == "drift"


@pytest.mark.parametrize(
    ("methods", "expected"),
    [(["merge", "squash", "rebase"], "drift"), ([], "drift"), (None, "unavailable")],
)
def test_squash_only_checks_effective_pr_rule(
    methods: list[str] | None, expected: str
) -> None:
    snapshot = _passing_snapshot()
    rule = snapshot["default_branch_rules"]["payload"][1]
    rule["parameters"] = {} if methods is None else {"allowed_merge_methods": methods}
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    control = next(c for c in result["controls"] if c["id"] == "GH-MERGE-001")
    assert control["status"] == expected


@pytest.mark.parametrize(
    ("key", "field", "value", "control_id"),
    [
        ("governed_ruleset", "bypass_actors", [{"actor_id": 5}], "GH-RULESET-003"),
        ("governed_ruleset", "enforcement", "disabled", "GH-RULESET-003"),
        ("governed_ruleset", "target", "tag", "GH-RULESET-003"),
        ("governed_ruleset", "id", 42, "GH-RULESET-003"),
        (
            "workflow_permissions",
            "default_workflow_permissions",
            "write",
            "GH-ACTIONS-004",
        ),
        (
            "workflow_permissions",
            "can_approve_pull_request_reviews",
            True,
            "GH-ACTIONS-004",
        ),
    ],
)
def test_settings_drift_despite_passing_required_checks(
    key: str, field: str, value: object, control_id: str
) -> None:
    snapshot = _passing_snapshot()
    snapshot[key]["payload"][field] = value
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    controls = {c["id"]: c for c in result["controls"]}
    assert controls["GH-RULESET-002"]["status"] == "pass"
    assert controls[control_id]["status"] == "drift"


@pytest.mark.parametrize("kind", ["deletion", "non_fast_forward", "pull_request"])
def test_branch_guardrails_cannot_come_from_another_ruleset(kind: str) -> None:
    snapshot = _passing_snapshot()
    rules = snapshot["default_branch_rules"]["payload"]
    next(rule for rule in rules if rule["type"] == kind)["ruleset_id"] = 42
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    item = next(c for c in result["controls"] if c["id"] == "GH-RULESET-004")
    assert item["status"] == "drift"


def test_hidden_merge_flags_do_not_mask_known_drift() -> None:
    snapshot = _passing_snapshot()
    policy = _policy()
    for key in ("allow_squash_merge", "allow_merge_commit", "allow_rebase_merge"):
        snapshot["settings"][key] = None
    assert TOOL._control_squash_only(snapshot, policy)[0] is None
    snapshot["settings"]["allow_merge_commit"] = True
    assert TOOL._control_squash_only(snapshot, policy)[0] is False
    snapshot["settings"]["allow_merge_commit"] = None
    snapshot["default_branch_rules"]["payload"][1]["parameters"][
        "allowed_merge_methods"
    ] = ["squash", "rebase"]
    assert TOOL._control_squash_only(snapshot, policy)[0] is False


@pytest.mark.parametrize(
    ("section", "hidden", "change", "control_id"),
    [
        ("governed_ruleset", "id", {}, "GH-RULESET-003"),
        ("governed_ruleset", "target", {}, "GH-RULESET-003"),
        ("governed_ruleset", "enforcement", {}, "GH-RULESET-003"),
        ("governed_ruleset", "bypass_actors", {"target": "tag"}, "GH-RULESET-003"),
        (
            "governed_ruleset",
            "bypass_actors",
            {"enforcement": "disabled"},
            "GH-RULESET-003",
        ),
        (
            "governed_ruleset",
            "target",
            {"bypass_actors": [{"actor_id": 5}]},
            "GH-RULESET-003",
        ),
        ("workflow_permissions", "default_workflow_permissions", {}, "GH-ACTIONS-004"),
        (
            "workflow_permissions",
            "can_approve_pull_request_reviews",
            {},
            "GH-ACTIONS-004",
        ),
        (
            "workflow_permissions",
            "default_workflow_permissions",
            {"can_approve_pull_request_reviews": True},
            "GH-ACTIONS-004",
        ),
        (
            "workflow_permissions",
            "can_approve_pull_request_reviews",
            {"default_workflow_permissions": "write"},
            "GH-ACTIONS-004",
        ),
    ],
)
def test_partial_settings_preserve_confirmed_drift(
    section: str, hidden: str, change: dict[str, object], control_id: str
) -> None:
    snapshot = _passing_snapshot()
    payload = snapshot[section]["payload"]
    del payload[hidden]
    payload.update(change)
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    control = next(c for c in result["controls"] if c["id"] == control_id)
    assert control["status"] == ("drift" if change else "unavailable")


def test_non_object_policy_is_rejected(tmp_path: Path) -> None:
    policy = tmp_path / "invalid.json"
    policy.write_text("[]", encoding="utf-8")
    with pytest.raises(TOOL.GitHubReviewError, match="unsupported"):
        TOOL._load_policy(policy)


@pytest.mark.parametrize(
    ("hidden", "drift"),
    [
        ("strict_required_status_checks_policy", False),
        ("strict_required_status_checks_policy", True),
        ("required_status_checks", False),
        ("required_status_checks", True),
    ],
)
def test_partial_status_policy(hidden: str, drift: bool) -> None:
    snapshot = _passing_snapshot()
    params = snapshot["default_branch_rules"]["payload"][0]["parameters"]
    del params[hidden]
    if drift:
        if hidden == "required_status_checks":
            params["strict_required_status_checks_policy"] = False
        else:
            params["required_status_checks"].pop()
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    control = next(c for c in result["controls"] if c["id"] == "GH-RULESET-002")
    assert control["status"] == ("drift" if drift else "unavailable")


def test_hidden_bypasses_and_token_policy_are_not_passes() -> None:
    snapshot = _passing_snapshot()
    del snapshot["governed_ruleset"]["payload"]["bypass_actors"]
    snapshot["workflow_permissions"] = {"available": False, "reason": "HTTP 403"}
    snapshot["default_branch_rules"]["payload"][1]["parameters"][
        "required_review_thread_resolution"
    ] = False
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    controls = {c["id"]: c for c in result["controls"]}
    assert controls["GH-RULESET-003"]["status"] == "unavailable"
    assert controls["GH-RULESET-004"]["status"] == "drift"
    assert controls["GH-ACTIONS-004"]["status"] == "unavailable"
    assert "403" in controls["GH-ACTIONS-004"]["evidence"]


def test_required_checks_report_unavailable_for_historical_snapshot() -> None:
    snapshot = _passing_snapshot()
    del snapshot["default_branch_rules"]
    result = TOOL.evaluate_snapshot(snapshot, _policy())
    by_id = {item["id"]: item for item in result["controls"]}
    assert by_id["GH-RULESET-001"]["status"] == "unavailable"
    assert by_id["GH-RULESET-002"]["status"] == "unavailable"
    assert by_id["GH-RULESET-004"]["status"] == "unavailable"
    assert by_id["GH-MERGE-001"]["status"] == "unavailable"


def test_passing_snapshot_is_conformant_and_default_setup_drift_is_detected() -> None:
    now = datetime(2026, 8, 30, tzinfo=UTC)
    passing = TOOL.evaluate_snapshot(_passing_snapshot(), _policy(), now=now)
    assert passing["overall"] == "conformant"
    by_id = {item["id"]: item for item in passing["controls"]}
    assert by_id["GH-RULESET-002"]["status"] == "pass"
    assert {
        item["id"]
        for item in passing["controls"]
        if item["id"].startswith("GH-CODEQL-")
    } == {
        "GH-CODEQL-001",
        "GH-CODEQL-002",
    }

    snapshot = _passing_snapshot()
    snapshot["codeql"]["default_setup"]["payload"]["state"] = "configured"
    drifted = TOOL.evaluate_snapshot(snapshot, _policy(), now=now)
    by_id = {item["id"]: item for item in drifted["controls"]}
    assert drifted["overall"] == "drift"
    assert by_id["GH-CODEQL-002"]["status"] == "drift"
    assert "state=configured" in by_id["GH-CODEQL-002"]["evidence"]


@pytest.mark.parametrize(
    ("day", "visibility", "value", "expected"),
    [
        (29, "public", "disabled", "accepted_exception"),
        (30, "public", "disabled", "drift"),
        (29, "private", "disabled", "drift"),
        (29, "public", None, "unavailable"),
        (29, "public", "enabled", "pass"),
    ],
)
def test_validity_exception_has_bounded_scope(
    day: int, visibility: str, value: str | None, expected: str
) -> None:
    snapshot = _passing_snapshot()
    snapshot["repository"] = {
        "name_with_owner": "SatoryKono/BioactivityDataAcquisition",
        "visibility": visibility,
    }
    snapshot["settings"]["secret_scanning_validity_checks"] = value
    now = datetime(2026, 12, day, tzinfo=UTC)
    result = TOOL.evaluate_snapshot(snapshot, _policy(), now=now)
    item = next(c for c in result["controls"] if c["id"] == "GH-SECRET-002")
    assert item["status"] == expected
    if expected == "accepted_exception":
        assert item["due_date"] == "2026-12-30"
        assert "disabled" in item["evidence"]
        assert result["overall"] == "accepted_exception"
        snapshot["settings"]["has_wiki"] = True
        mixed = TOOL.evaluate_snapshot(snapshot, _policy(), now=now)
        assert mixed["overall"] == "drift"


def test_supply_chain_controls_detect_validity_and_allowlist_drift() -> None:
    now = datetime(2026, 9, 10, tzinfo=UTC)
    passing = TOOL.evaluate_snapshot(_passing_snapshot(), _policy(), now=now)
    by_id = {item["id"]: item for item in passing["controls"]}
    assert by_id["GH-SECRET-002"]["status"] == "pass"
    assert by_id["GH-SECRET-003"]["status"] == "pass"
    assert by_id["GH-ACTIONS-002"]["status"] == "pass"
    assert by_id["GH-ACTIONS-003"]["status"] == "pass"
    assert by_id["GH-ENV-002"]["status"] == "pass"
    assert by_id["GH-ENV-003"]["status"] == "pass"

    snapshot = _passing_snapshot()
    snapshot["settings"]["secret_scanning_validity_checks"] = "disabled"
    snapshot["actions_permissions"]["payload"]["allowed_actions"] = "all"
    snapshot["environments"] = [
        *snapshot["environments"],
        {
            "name": "staging",
            "protection_rules": [],
            "deployment_branch_policy": None,
        },
    ]
    drifted = TOOL.evaluate_snapshot(snapshot, _policy(), now=now)
    by_id = {item["id"]: item for item in drifted["controls"]}
    assert drifted["overall"] == "drift"
    assert by_id["GH-SECRET-002"]["status"] == "drift"
    assert by_id["GH-ACTIONS-002"]["status"] == "drift"
    assert by_id["GH-ACTIONS-003"]["status"] == "drift"
    assert by_id["GH-ENV-002"]["status"] == "drift"
    assert "present=['staging']" in by_id["GH-ENV-002"]["evidence"]
    assert by_id["GH-ENV-003"]["status"] == "pass"


def test_policy_and_workflow_preserve_read_only_contract() -> None:
    policy = _policy()
    by_id = {item["id"]: item for item in policy["controls"]}
    assert by_id["GH-SECRET-002"]["known_issue"] == 10310
    assert by_id["GH-ENV-002"]["known_issue"] is None
    assert by_id["GH-ENV-003"]["known_issue"] is None
    assert by_id["GH-ENV-003"]["check"] == "agent_runtime_environment_protected"
    canonical = set(policy["labels"]["canonical"])
    assert set(policy["labels"]["aliases"].values()) <= canonical
    assert policy["migration"]["delete_not_before"] == "2026-11-30"

    workflow = (
        ROOT / ".github" / "workflows" / "github-settings-quarterly-review.yml"
    ).read_text(encoding="utf-8")
    assert "issues: write" not in workflow
    assert "pull-requests: write" not in workflow
    assert "workflow_dispatch:" in workflow
    assert "  schedule:" not in workflow
    nightly = (ROOT / ".github" / "workflows" / "nightly.yml").read_text(
        encoding="utf-8"
    )
    assert "uses: ./.github/workflows/github-settings-quarterly-review.yml" in nightly
    assert "needs.clock.outputs.dom == '01'" in nightly
    assert "needs.clock.outputs.month == '01'" in nightly
    assert "needs.clock.outputs.month == '04'" in nightly
    assert "needs.clock.outputs.month == '07'" in nightly
    assert "needs.clock.outputs.month == '10'" in nightly
    assert "--fail-on-drift" not in workflow
    assert "::warning::Settings review:" in workflow
    assert "if-no-files-found: error" in workflow
    job_header = workflow.split("    steps:", 1)[0]
    assert "runner.temp" not in job_header
    assert "$RUNNER_TEMP/github-settings-review.json" in workflow
    assert "python -m scripts.engineering.repo github-settings-review" in workflow
    assert "python -m scripts.engineering.repo.github_settings_review" not in workflow
    assert "python scripts/engineering/repo/github_settings_review.py" not in workflow
    assert ".github/tooling/github_settings_review.py" not in workflow


def test_issue_forms_and_automation_use_canonical_labels() -> None:
    policy = _policy()
    intake = policy["issue_intake"]
    form_names = {
        path.name
        for path in (ROOT / ".github" / "ISSUE_TEMPLATE").glob("*.y*ml")
        if path.name != "config.yml"
    }
    assert form_names == set(intake["primary_forms"] + intake["specialized_forms"])
    directory = ROOT / ".github" / "ISSUE_TEMPLATE"
    chooser = yaml.safe_load((directory / intake["chooser_config"]).read_text("utf-8"))
    assert chooser["blank_issues_enabled"] is False
    private_url = "https://github.com/SatoryKono/BioactivityDataAcquisition/security/advisories/new"
    assert private_url in {link["url"] for link in chooser["contact_links"]}
    canonical = set(policy["labels"]["canonical"])
    for name in form_names:
        form = yaml.safe_load((directory / name).read_text("utf-8"))
        assert form["labels"] and set(form["labels"]) <= canonical
        fields = [field for field in form["body"] if field["type"] != "markdown"]
        assert len({field["id"] for field in fields}) == len(fields)
        required = {
            field["id"]
            for field in fields
            if field.get("validations", {}).get("required")
        }
        if name == "bug_report.yml":
            assert form["labels"] == ["bug"]
            assert private_url in form["body"][0]["attributes"]["value"]
            assert required == {"description", "steps", "expected"}
        elif name == "feature_request.yml":
            assert form["labels"] == ["enhancement"]
            assert required == {"problem", "outcome"}

    dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert '- "ci"' not in dependabot
    assert '- "ci/cd"' in dependabot
