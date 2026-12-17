# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Architecture guardrails for GitHub Actions supply-chain policy.REQ-DEP-002: GitHub Actions runtime/image policy."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import re
import subprocess
from typing import Any, cast

import pytest
import yaml

from scripts.engineering.repo import check_github_actions_runtime_policy as policy

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_TESTS_WORKFLOW = ROOT / ".github" / "workflows" / "contract-tests.yml"
CODERABBIT_WORKFLOW = ROOT / ".github" / "workflows" / "coderabbit.yml"
NIGHTLY_REPLAY_WORKFLOW = ROOT / ".github" / "workflows" / "nightly-replay-parity.yml"
ARCHITECTURE_WORKFLOW = ROOT / ".github" / "workflows" / "architecture.yml"
TESTS_WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
DOCS_WORKFLOW = ROOT / ".github" / "workflows" / "docs.yml"
GITHUB_POLICY = ROOT / "docs" / "00-project" / "governance" / "05-github-policy.md"
ALWAYS_ON_REQUIRED_CHECKS = {
    "checks-complete": ROOT / ".github" / "workflows" / "import-linter.yml",
    "root-hygiene": ROOT / ".github" / "workflows" / "root-hygiene.yml",
}
SHA_OR_PR_CONCURRENCY_GROUP = (
    "${{ github.workflow }}-${{ github.event.pull_request.number || github.sha }}"
)
SHA_OR_PR_CONCURRENCY_SUFFIX = "${{ github.event.pull_request.number || github.sha }}"
REUSABLE_MAIN_CONCURRENCY_PREFIXES = {
    TESTS_WORKFLOW: "tests-",
    ALWAYS_ON_REQUIRED_CHECKS["checks-complete"]: "lint-architecture-",
    ROOT / ".github" / "workflows" / "codeql.yml": "codeql-",
}
PR_ONLY_CANCEL_IN_PROGRESS = "${{ github.event_name == 'pull_request' }}"
MAIN_REQUIRED_PUSH_CONCURRENCY_WORKFLOWS = (
    ARCHITECTURE_WORKFLOW,
    TESTS_WORKFLOW,
    ALWAYS_ON_REQUIRED_CHECKS["checks-complete"],
    ROOT / ".github" / "workflows" / "codeql.yml",
)
UPLOAD_ARTIFACT_PREFIX = "actions/upload-artifact@"
MAX_ARTIFACT_RETENTION_DAYS = 90


@lru_cache(maxsize=128)
def _parse_policy_yaml(text: str) -> dict[str, Any]:
    return cast(dict[str, Any], yaml.safe_load(text))


def _load_yaml(path: Path) -> dict[str, Any]:
    # The current bytes, not the path or its timestamp, invalidate the cache.
    # Give each check its own mutable copy of the parsed document.
    return deepcopy(_parse_policy_yaml(path.read_text(encoding="utf-8")))


def test_yaml_loader_uses_current_content_without_sharing_mutations(
    tmp_path: Path,
) -> None:
    path = tmp_path / "workflow.yml"
    path.write_text("jobs: [first]\n", encoding="utf-8")

    first = _load_yaml(path)
    first["jobs"].append("mutated")
    assert _load_yaml(path) == {"jobs": ["first"]}

    path.write_text("jobs: [other]\n", encoding="utf-8")
    assert _load_yaml(path) == {"jobs": ["other"]}


def _iter_upload_artifact_steps(node: object) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        uses = node.get("uses")
        if isinstance(uses, str) and uses.startswith(UPLOAD_ARTIFACT_PREFIX):
            yield node
        for value in node.values():
            yield from _iter_upload_artifact_steps(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_upload_artifact_steps(value)


def test_runtime_policy_scans_workflows_and_composite_actions() -> None:
    scanned = {path.relative_to(ROOT).as_posix() for path in policy.iter_yaml_files()}

    assert ".github/workflows/contract-tests.yml" in scanned
    assert ".github/workflows/labeler.yml" in scanned
    assert ".github/actions/setup-python-uv/action.yml" in scanned
    assert ".github/actions/install-trivy/action.yml" in scanned
    assert all("/node_modules/" not in path for path in scanned)
    assert all("/vendor/" not in path for path in scanned)


def test_selected_actions_patterns_cover_third_party_allowed_uses_only() -> None:
    patterns = policy.selected_actions_patterns()
    assert patterns == sorted(patterns)
    assert all(item.endswith("@*") for item in patterns)
    assert all(not item.startswith(("actions/", "github/")) for item in patterns)
    assert "astral-sh/setup-uv@*" in patterns
    assert "aquasecurity/trivy-action@*" in patterns
    assert "aquasecurity/setup-trivy@*" not in patterns
    assert "google/osv-scanner-action@*" in patterns
    assert "google/osv-scanner-action/osv-scanner-action@*" in patterns
    assert "docker/build-push-action@*" in patterns
    assert (
        "SatoryKono/BioactivityDataAcquisition/.github/workflows/docker.yml@*"
        not in patterns
    )
    owners_repos = {
        "/".join(action.split("/")[:2])
        for action in policy.ALLOWED_USES
        if action.split("/")[0] not in {"actions", "github"}
    }
    assert owners_repos <= {item.removesuffix("@*") for item in patterns}


def test_runtime_policy_rejects_mutable_external_action_refs() -> None:
    violation = policy._validate_allowed_uses_ref(
        "actions/github-script@v7", "actions/github-script"
    )

    assert violation is not None
    assert "full 40-character SHA" in violation


def test_runtime_policy_parses_standard_step_uses_entries() -> None:
    parsed = policy._parsed_uses_reference("      - uses: actions/checkout@v4")

    assert parsed == ("actions/checkout@v4", "actions/checkout")


def test_repository_actions_refs_satisfy_runtime_policy() -> None:
    assert not policy._collect_uses_violations()


def test_upload_artifacts_have_bounded_explicit_retention() -> None:
    violations: list[str] = []

    for workflow_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for step in _iter_upload_artifact_steps(_load_yaml(workflow_path)):
            step_name = str(step.get("name", "unnamed upload-artifact step"))
            with_config = step.get("with")
            retention = (
                with_config.get("retention-days")
                if isinstance(with_config, dict)
                else None
            )
            if not isinstance(retention, int) or not (
                1 <= retention <= MAX_ARTIFACT_RETENTION_DAYS
            ):
                violations.append(
                    f"{workflow_path.name}::{step_name}: retention-days must be "
                    f"1..{MAX_ARTIFACT_RETENTION_DAYS}, got {retention!r}"
                )

    assert not violations, "\n".join(violations)


def test_always_upload_artifacts_skip_cancelled_runs() -> None:
    violations: list[str] = []

    for workflow_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for step in _iter_upload_artifact_steps(_load_yaml(workflow_path)):
            condition = step.get("if")
            if (
                isinstance(condition, str)
                and "always()" in condition
                and "!cancelled()" not in condition
            ):
                violations.append(
                    f"{workflow_path.name}::{step.get('name', 'unnamed')}: "
                    "always() upload must include !cancelled()"
                )

    assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    ("workflow_name", "artifact_name"),
    [
        ("duplication-complexity.yml", "duplication-complexity-reports"),
        ("type-checking.yml", "type-checking-reports"),
    ],
)
def test_heavy_diagnostics_are_failure_only_and_path_scoped(
    workflow_name: str,
    artifact_name: str,
) -> None:
    workflow_path = ROOT / ".github" / "workflows" / workflow_name
    matching_steps = [
        step
        for step in _iter_upload_artifact_steps(_load_yaml(workflow_path))
        if isinstance(step.get("with"), dict)
        and step["with"].get("name") == artifact_name
    ]

    assert len(matching_steps) == 1
    step = matching_steps[0]
    assert "failure()" in str(step.get("if", ""))
    assert "!cancelled()" in str(step.get("if", ""))
    assert str(step["with"].get("path", "")).strip() not in {"reports", "reports/"}


def test_docs_workflow_is_tracked_and_not_gitignored() -> None:
    relative_path = DOCS_WORKFLOW.relative_to(ROOT).as_posix()

    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", relative_path],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--quiet", relative_path],
        cwd=ROOT,
        check=False,
    )

    assert DOCS_WORKFLOW.is_file()
    assert tracked.returncode == 0, tracked.stderr
    assert ignored.returncode == 1


def test_github_policy_python_version_claims_match_workflows() -> None:
    tests_workflow = _load_yaml(TESTS_WORKFLOW)
    release_workflow = _load_yaml(RELEASE_WORKFLOW)
    test_matrix = tests_workflow["jobs"]["test-matrix"]["strategy"]["matrix"]
    release_matrix = release_workflow["jobs"]["test-install"]["strategy"]["matrix"]
    policy_doc = GITHUB_POLICY.read_text(encoding="utf-8")

    assert test_matrix["python-version"] == ["3.13"]
    assert len(test_matrix["test-group"]) == 6
    assert release_matrix["python-version"] == ["3.13"]
    assert "full test matrix (Python 3.13, 6 groups)" in policy_doc
    assert "Build and test on Python 3.13" in policy_doc
    assert "2. Test Install  → Python 3.13" in policy_doc


def test_pr_gate_coordinator_materializes_on_every_pr_without_duplicate_owners() -> (
    None
):
    """Coordinator owns every PR and aggregates docs-lane with peer lanes."""
    policy_doc = GITHUB_POLICY.read_text(encoding="utf-8")
    coordinator_path = ROOT / ".github" / "workflows" / "pr-required.yml"
    coordinator = _load_yaml(coordinator_path)
    triggers = coordinator.get("on", coordinator.get(True))

    assert isinstance(triggers, dict)
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    pull_request = triggers["pull_request"]
    assert isinstance(pull_request, dict)
    assert pull_request["branches"] == ["main"]
    assert not {"paths", "paths-ignore"}.intersection(pull_request)
    assert "pr-gate-complete" in coordinator["jobs"]
    assert coordinator["permissions"] == {"contents": "read"}
    continue_on_error_steps = [
        (job_name, step.get("id"))
        for job_name, job in coordinator["jobs"].items()
        for step in job.get("steps", [])
        if "continue-on-error" in step
    ]
    assert continue_on_error_steps == [("class-lane", "osv-scan")]
    class_lane_steps = coordinator["jobs"]["class-lane"]["steps"]
    assert len(continue_on_error_steps) == 1
    osv_step = next(step for step in class_lane_steps if step.get("id") == "osv-scan")
    assert osv_step.get("continue-on-error") is True
    osv_step_index = class_lane_steps.index(osv_step)
    osv_gate = next(step for step in class_lane_steps if step.get("id") == "osv-gate")
    assert class_lane_steps.index(osv_gate) > osv_step_index
    assert "--osv-json osv-results.json" in str(osv_gate.get("run", ""))
    assert "secrets: inherit" not in coordinator_path.read_text(encoding="utf-8")
    catalog = _load_yaml(ROOT / "configs" / "quality" / "github_required_checks.yaml")
    gate_ids = {gate["id"] for gate in catalog["gates"]}
    aggregate_needs = set(coordinator["jobs"]["pr-gate-complete"]["needs"])
    assert aggregate_needs == {
        "classify-changes",
        "fast-governance",
        "architecture-lane",
        "ex012-evidence",
        "class-lane",
        "docs-lane",
        "docker-lane",
    }
    assert coordinator["jobs"]["docker-lane"]["permissions"] == {
        "contents": "read",
        "security-events": "write",
    }
    assert gate_ids
    assert {"commit-governance", "docs-governance"} <= gate_ids
    assert "pr-gate-complete" in policy_doc
    assert "configs/quality/github_required_checks.yaml" in policy_doc

    direct_owner_names = (
        "import-linter.yml",
        "tests.yml",
        "type-checking.yml",
        "security.yml",
        "codeql.yml",
        "docker.yml",
        "duplication-complexity.yml",
        "root-hygiene.yml",
        "schema-governance.yml",
        "compiled-artifacts-block.yml",
        "commit-lint.yml",
        "docs.yml",
    )
    for workflow_name in direct_owner_names:
        workflow = _load_yaml(ROOT / ".github" / "workflows" / workflow_name)
        owner_triggers = workflow.get("on", workflow.get(True))
        assert isinstance(owner_triggers, dict)
        assert "workflow_call" in owner_triggers
        assert "pull_request" not in owner_triggers


def test_main_required_push_workflows_use_sha_scoped_concurrency() -> None:
    """Queued Tests/Lint/CodeQL on main must not share a ref-wide group (#9504)."""
    policy_doc = GITHUB_POLICY.read_text(encoding="utf-8")
    assert SHA_OR_PR_CONCURRENCY_GROUP in policy_doc
    assert PR_ONLY_CANCEL_IN_PROGRESS in policy_doc
    for path in MAIN_REQUIRED_PUSH_CONCURRENCY_WORKFLOWS:
        workflow = _load_yaml(path)
        concurrency = cast(dict[str, Any], workflow["concurrency"])
        group = str(concurrency["group"])
        if path in REUSABLE_MAIN_CONCURRENCY_PREFIXES:
            assert group == (
                REUSABLE_MAIN_CONCURRENCY_PREFIXES[path] + SHA_OR_PR_CONCURRENCY_SUFFIX
            ), path.name
            assert "${{ github.workflow }}" not in group, path.name
        else:
            assert group == SHA_OR_PR_CONCURRENCY_GROUP, path.name
        assert concurrency["cancel-in-progress"] == PR_ONLY_CANCEL_IN_PROGRESS, (
            path.name
        )


def test_runtime_policy_rejects_mutable_docker_image_tags() -> None:
    violation = policy._validate_allowed_uses_ref(
        "docker://codiumai/pr-agent:latest",
        "docker://codiumai/pr-agent:latest",
    )

    assert violation is not None
    assert "immutable ref" in violation


def test_runtime_policy_accepts_approved_docker_image_digest() -> None:
    image = "docker://codiumai/pr-agent"
    digest = next(iter(policy.ALLOWED_DOCKER_IMAGES[image]))

    assert policy._validate_allowed_uses_ref(f"{image}@{digest}", image) is None


def test_runtime_policy_rejects_unrecognized_external_actions() -> None:
    violation = policy._validate_allowed_uses_ref(
        "example/action@0123456789abcdef0123456789abcdef01234567",
        "example/action",
    )

    assert violation is not None
    assert "unrecognized external action" in violation


def test_runtime_policy_accepts_only_approved_sha_refs() -> None:
    allowed = next(iter(policy.ALLOWED_USES["actions/github-script"]))

    assert (
        policy._validate_allowed_uses_ref(
            f"actions/github-script@{allowed}",
            "actions/github-script",
        )
        is None
    )


def test_runtime_policy_allows_cache_restore_and_save_subactions() -> None:
    cache_sha = next(iter(policy.ALLOWED_USES["actions/cache"]))

    assert (
        policy._validate_allowed_uses_ref(
            f"actions/cache/restore@{cache_sha}", "actions/cache/restore"
        )
        is None
    )
    assert (
        policy._validate_allowed_uses_ref(
            f"actions/cache/save@{cache_sha}", "actions/cache/save"
        )
        is None
    )


def test_contract_tests_workflow_uses_least_privilege_issue_permissions() -> None:
    workflow = _load_yaml(CONTRACT_TESTS_WORKFLOW)
    jobs = cast(dict[str, dict[str, Any]], workflow["jobs"])

    assert workflow["permissions"] == {"contents": "read"}
    assert jobs["contract-tests"]["permissions"] == {
        "contents": "read",
        "issues": "write",
    }
    assert jobs["notify-success"]["permissions"] == {"contents": "read"}


def test_contract_tests_workflow_declares_boolean_dispatch_input() -> None:
    workflow = _load_yaml(CONTRACT_TESTS_WORKFLOW)
    triggers = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    dispatch = cast(dict[str, Any], triggers["workflow_dispatch"])
    inputs = cast(dict[str, dict[str, Any]], dispatch["inputs"])

    assert inputs["skip_slow"]["type"] == "boolean"


def test_nightly_replay_checksums_use_run_root_relative_paths() -> None:
    workflow = NIGHTLY_REPLAY_WORKFLOW.read_text(encoding="utf-8")

    assert "cd .artifacts/nightly-replay/determinism/run1" in workflow
    assert "cd .artifacts/nightly-replay/determinism/run2" in workflow
    assert workflow.count("find . -type f -print0 | sort -z | xargs -0 sha256sum") == 2
    assert "find .artifacts/nightly-replay/determinism/run1 -type f" not in workflow
    assert "find .artifacts/nightly-replay/determinism/run2 -type f" not in workflow


def test_coderabbit_installer_guard_ignores_documentation_comments() -> None:
    workflow = CODERABBIT_WORKFLOW.read_text(encoding="utf-8")
    header = workflow.split("on:", maxsplit=1)[0]
    document = _load_yaml(CODERABBIT_WORKFLOW)
    triggers = document.get("on", document.get(True))

    assert isinstance(triggers, dict)
    assert set(triggers) == {"workflow_dispatch"}
    assert "workflow_dispatch" in header
    assert "push" not in header
    assert "cli.coderabbit.ai/install.sh" not in workflow
    assert "sha256sum -c" in workflow
    assert (
        "0b47cb4de75188c0184f290d8d6818a793a9528e8f79cf660c6a65f225b045c1" in workflow
    )
    assert "CODERABBIT_CLI_VERSION" in workflow
    assert "coderabbit-linux-x64.zip" in workflow


def test_runtime_policy_rejects_coderabbit_mutable_installer() -> None:
    sample = "curl -fsSL https://cli.coderabbit.ai/install.sh | bash\n"
    violations = policy.remote_download_violations_in_text(
        sample,
        rel_path="fixture.yml",
    )

    assert any("forbidden mutable installer" in item for item in violations)
    assert any("pipe-to-shell" in item for item in violations)


def test_runtime_policy_requires_pinned_coderabbit_zip_digest() -> None:
    url = "https://cli.coderabbit.ai/releases/0.7.5/coderabbit-linux-x64.zip"
    digest = "0b47cb4de75188c0184f290d8d6818a793a9528e8f79cf660c6a65f225b045c1"
    missing = policy.remote_download_violations_in_text(
        f"curl -fsSL {url} -o archive.zip\n",
        rel_path="fixture.yml",
    )
    pinned = policy.remote_download_violations_in_text(
        f"curl -fsSL {url} -o archive.zip\necho {digest}  archive.zip | sha256sum -c -\n",
        rel_path="fixture.yml",
    )

    assert any("missing pinned sha256" in item for item in missing)
    assert pinned == []


def test_trivy_cli_installer_is_checksum_pinned_and_avoids_setup_trivy() -> None:
    action = (ROOT / ".github" / "actions" / "install-trivy" / "action.yml").read_text(
        encoding="utf-8"
    )
    digest = "8b4376d5d6befe5c24d503f10ff136d9e0c49f9127a4279fd110b727929a5aa9"
    url = (
        "https://github.com/aquasecurity/trivy/releases/download/"
        "v0.70.0/trivy_0.70.0_Linux-64bit.tar.gz"
    )

    assert "uses: aquasecurity/setup-trivy" not in action
    assert "uses: aquasecurity/trivy-action" not in action
    assert url in action
    assert digest in action
    assert "sha256sum -c" in action
    assert (
        policy.remote_download_violations_in_text(
            action,
            rel_path=".github/actions/install-trivy/action.yml",
        )
        == []
    )
    assert "trivy-cli-linux-64bit" in (
        ROOT / "configs/quality/github_actions_remote_artifacts.yaml"
    ).read_text(encoding="utf-8")


def test_release_publish_requires_same_sha_quality_gates() -> None:
    release = _load_yaml(RELEASE_WORKFLOW)
    security = _load_yaml(ROOT / ".github/workflows/security.yml")
    jobs = release["jobs"]
    on_field = security.get("on") or security.get(True) or {}

    assert "workflow_call" in on_field
    assert jobs["security-gate"]["uses"] == "./.github/workflows/security.yml"
    step_runs = " ".join(
        str(step.get("run", "")) for step in jobs["release-tests"]["steps"]
    )
    assert "pytest" in step_runs
    for publish in ("publish-testpypi",):
        needs = jobs[publish]["needs"]
        assert "security-gate" in needs
        assert "release-tests" in needs
        assert "test-install" in needs


def test_release_wheel_smoke_installs_locked_dependencies_before_local_artifact() -> (
    None
):
    """The isolated wheel smoke must exercise CLI dependencies and fail on errors."""
    steps = _load_yaml(RELEASE_WORKFLOW)["jobs"]["test-install"]["steps"]
    names = [step["name"] for step in steps]
    by_name = {step["name"]: step for step in steps}
    assert (
        names.index("Checkout dependency lock")
        < names.index("Install locked runtime dependencies")
        < names.index("Install from wheel")
        < names.index("Verify installation")
    )
    dependency_run = by_name["Install locked runtime dependencies"]["run"]
    for flag in ("--frozen", "--no-dev", "--no-emit-project", "--require-hashes"):
        assert flag in dependency_run
    wheel_run = by_name["Install from wheel"]["run"]
    for flag in ("--require-hashes", "--no-deps", "--no-index", "--find-links=dist"):
        assert flag in wheel_run
    assert "bioetl --help" in by_name["Verify installation"]["run"]
    version_run = by_name["Verify CLI entrypoint"]["run"]
    assert "bioetl --version" in version_run
    assert "||" not in version_run


def _step_uses(workflow: dict[str, Any], job_name: str) -> list[str]:
    jobs = cast(dict[str, dict[str, Any]], workflow["jobs"])
    return [
        str(step.get("uses", ""))
        for step in jobs[job_name]["steps"]
        if isinstance(step, dict)
    ]


def test_dependency_review_workflow_is_pr_scoped_and_sha_pinned() -> None:
    workflow_path = ROOT / ".github/workflows/dependency-review.yml"
    workflow = _load_yaml(workflow_path)
    triggers = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    coordinator = _load_yaml(ROOT / ".github/workflows/pr-required.yml")
    review_step = next(
        step
        for step in coordinator["jobs"]["fast-governance"]["steps"]
        if str(step.get("uses", "")).startswith("actions/dependency-review-action@")
    )

    assert workflow["permissions"] == {"contents": "read"}
    assert set(triggers) == {"workflow_dispatch"}
    review_sha = review_step["uses"].removeprefix("actions/dependency-review-action@")
    assert review_sha in policy.ALLOWED_USES["actions/dependency-review-action"]
    assert review_step["with"]["fail-on-severity"] == "high"
    assert review_step["if"] == "github.event_name == 'pull_request'"


def test_security_workflow_runs_gitleaks_and_osv_scanner() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/security.yml")
    jobs = cast(dict[str, dict[str, Any]], workflow["jobs"])
    gitleaks_sha = next(iter(policy.ALLOWED_USES["gitleaks/gitleaks-action"]))
    osv_allowed = policy.ALLOWED_USES["google/osv-scanner-action/osv-scanner-action"]
    gitleaks_env = jobs["gitleaks"]["steps"][1]["env"]
    osv_step = next(
        step
        for step in jobs["osv-scanner"]["steps"]
        if str(step.get("uses", "")).startswith(
            "google/osv-scanner-action/osv-scanner-action@"
        )
    )
    osv_gate = " ".join(
        str(step.get("run", "")) for step in jobs["osv-scanner"]["steps"]
    )
    pip_audit_run = " ".join(
        str(step.get("run", "")) for step in jobs["pip-audit"]["steps"]
    )

    assert "gitleaks" in jobs
    assert "osv-scanner" in jobs
    assert f"gitleaks/gitleaks-action@{gitleaks_sha}" in _step_uses(
        workflow, "gitleaks"
    )
    assert jobs["gitleaks"]["steps"][0]["with"]["fetch-depth"] == 0
    assert gitleaks_env["GITLEAKS_CONFIG"] == ".gitleaks.toml"
    assert gitleaks_env["GITLEAKS_ENABLE_COMMENTS"] == "false"
    osv_uses = [
        uses
        for uses in _step_uses(workflow, "osv-scanner")
        if uses.startswith("google/osv-scanner-action/osv-scanner-action@")
    ]
    assert osv_uses
    assert all(uses.rsplit("@", 1)[-1] in osv_allowed for uses in osv_uses)
    assert osv_step.get("continue-on-error") is True
    scan_args = str(osv_step["with"]["scan-args"])
    assert "--lockfile=uv.lock" in scan_args
    tracked_npm_locks = subprocess.check_output(
        ["git", "ls-files", "**/package-lock.json", "package-lock.json"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    assert tracked_npm_locks
    scanned_npm_locks = {
        line.strip().removeprefix("--lockfile=")
        for line in scan_args.splitlines()
        if line.strip().startswith("--lockfile=")
        and line.strip().endswith("package-lock.json")
    }
    assert scanned_npm_locks == set(tracked_npm_locks)
    assert "uv export --frozen" in pip_audit_run
    assert "--all-extras" in pip_audit_run
    assert "--no-emit-project" in pip_audit_run
    assert "--format=json" in str(osv_step["with"]["scan-args"])
    assert "--osv-json osv-results.json" in osv_gate
    assert "PYSEC-2026-3721" in pip_audit_run
    assert "CVE-2026-3219" in pip_audit_run
    assert "2027-01-05" in pip_audit_run
    assert "#9853" in pip_audit_run or "9853" in pip_audit_run
    assert not (ROOT / "osv-scanner.toml").exists()

    coordinator = _load_yaml(ROOT / ".github/workflows/pr-required.yml")
    class_lane = cast(dict[str, Any], coordinator["jobs"]["class-lane"])
    lane_osv_step = next(
        step
        for step in class_lane["steps"]
        if str(step.get("uses", "")).startswith(
            "google/osv-scanner-action/osv-scanner-action@"
        )
    )
    lane_recorder = next(
        str(step.get("run", ""))
        for step in class_lane["steps"]
        if step.get("id") == "record"
    )
    assert lane_osv_step.get("continue-on-error") is True
    assert '"osv-gate": "${{ steps.osv-gate.outcome }}"' in lane_recorder
    assert '"osv-scan"' not in lane_recorder
    assert "toJson(steps)" not in lane_recorder


def test_codeql_workflow_covers_python_and_actions_and_is_sha_pinned() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/codeql.yml")
    jobs = cast(dict[str, dict[str, Any]], workflow["jobs"])
    uses = _step_uses(workflow, "analyze")
    allowed_init = policy.ALLOWED_USES["github/codeql-action/init"]
    allowed_analyze = policy.ALLOWED_USES["github/codeql-action/analyze"]
    init_step = next(
        step
        for step in jobs["analyze"]["steps"]
        if str(step.get("uses", "")).startswith("github/codeql-action/init@")
    )

    assert workflow["permissions"] == {"contents": "read"}
    assert jobs["analyze"]["permissions"] == {
        "contents": "read",
        "security-events": "write",
    }
    assert init_step["with"]["languages"] == "python, actions"
    assert init_step["with"]["build-mode"] == "none"
    assert "matrix" not in jobs["analyze"]
    assert any(f"github/codeql-action/init@{sha}" in uses for sha in allowed_init)
    assert any(f"github/codeql-action/analyze@{sha}" in uses for sha in allowed_analyze)

    forbidden = (
        "c-cpp",
        "language: cpp",
        "codeql-action/autobuild",
        "build-mode: autobuild",
    )
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for fragment in forbidden:
            if fragment in text:
                raise AssertionError(
                    f"{path.relative_to(ROOT).as_posix()} must not contain {fragment!r}"
                )


def test_codeql_ownership_and_triage_are_documented() -> None:
    policy_doc = GITHUB_POLICY.read_text(encoding="utf-8")
    security_md = (ROOT / ".github" / "SECURITY.md").read_text(encoding="utf-8")
    dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")

    assert "### 2.3.1 CodeQL ownership and alert triage" in policy_doc
    assert "advanced CodeQL setup" in policy_doc
    assert "not-configured" in policy_doc
    assert "default setup MUST remain" in policy_doc
    assert "build-mode: autobuild" in policy_doc
    assert "dynamic/github-code-scanning/codeql" in policy_doc
    assert "Alert triage owner" in policy_doc
    assert "Weekly on Monday" in policy_doc
    assert "advanced setup only" in security_md
    assert 'directory: "/.github/tooling/jscpd"' in dependabot
    assert 'package-ecosystem: "npm"' in dependabot


PIP_INSTALL_RE = re.compile(r"(?i)pip(?:3)?\s+install")
NPM_INSTALL_RE = re.compile(r"(?i)npm\s+install\b")


def test_workflows_do_not_use_unhashed_pip_or_npm_install() -> None:
    jscpd_lock = ROOT / ".github" / "tooling" / "jscpd" / "package-lock.json"
    assert jscpd_lock.is_file()

    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for line_no, raw in enumerate(text.splitlines(), 1):
            line = raw.split("#", 1)[0]
            match = PIP_INSTALL_RE.search(line)
            if match is not None:
                raise AssertionError(
                    f"{path.relative_to(ROOT).as_posix()}:{line_no} uses "
                    f"unpinned pip install ({match.group(0)!r})"
                )
            npm_match = NPM_INSTALL_RE.search(line)
            if npm_match is not None:
                raise AssertionError(
                    f"{path.relative_to(ROOT).as_posix()}:{line_no} uses "
                    f"npm install; use npm ci with a committed lockfile"
                )

    duplication = (
        ROOT / ".github" / "workflows" / "duplication-complexity.yml"
    ).read_text(encoding="utf-8")
    assert "npm ci --ignore-scripts" in duplication
    assert ".github/tooling/jscpd" in duplication


def test_scorecard_workflow_is_non_blocking_weekly_baseline() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/scorecard.yml")
    triggers = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    scorecard_sha = "23f22cd43608bae7a1f1fa2603d7314dee9538a5"
    assert scorecard_sha in policy.ALLOWED_USES["ossf/scorecard-action"]
    jobs = cast(dict[str, dict[str, Any]], workflow["jobs"])

    nightly = _load_yaml(ROOT / ".github/workflows/nightly.yml")
    assert "pull_request" not in triggers
    assert "schedule" not in triggers
    assert "workflow_call" in triggers
    assert "workflow_dispatch" in triggers
    assert nightly["jobs"]["scorecard"]["uses"].endswith("scorecard.yml")
    assert nightly["jobs"]["scorecard"]["needs"] == "clock"
    assert nightly["jobs"]["scorecard"]["if"] == (
        "github.event.schedule == '17 3 * * 1' || inputs.scorecard_only"
    )
    assert nightly["jobs"]["scorecard"]["permissions"] == {
        "contents": "read",
        "security-events": "write",
        "id-token": "write",
    }
    assert f"ossf/scorecard-action@{scorecard_sha}" in _step_uses(workflow, "analysis")
    upload = next(
        step
        for step in jobs["analysis"]["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    )
    assert upload["with"]["retention-days"] == 30
    assert "!cancelled()" in str(upload.get("if", ""))


_DAILY_DETERMINISTIC_JOBS = (
    "tests",
    "e2e",
    "duplication",
    "import-linter",
    "generated-artifact-daily",
)


def test_nightly_deterministic_lanes_stay_daily_until_shadow_acceptance() -> None:
    """#12452 weekly gate is rolled back for five jobs only (#12362)."""
    nightly = _load_yaml(ROOT / ".github/workflows/nightly.yml")
    triggers = cast(dict[str, Any], nightly.get("on", nightly.get(True)))
    jobs = cast(dict[str, dict[str, Any]], nightly["jobs"])

    assert triggers["schedule"] == [{"cron": "0 3 * * *"}, {"cron": "17 3 * * 1"}]
    flag = triggers["workflow_dispatch"]["inputs"]["scorecard_only"]
    assert flag["type"] == "boolean" and flag["default"] is False
    full = "github.event.schedule != '17 3 * * 1' && !inputs.scorecard_only"
    assert jobs["actions-health"]["if"] == full
    assert jobs["codeql-freshness"]["if"] == "${{ !cancelled() && " + full + " }}"
    assert "inputs.scorecard_only" in nightly["concurrency"]["group"]
    assert "Nightly / Scorecard only" in nightly["run-name"]
    for name in _DAILY_DETERMINISTIC_JOBS:
        assert "if" not in jobs[name]
        assert jobs[name]["needs"] == "actions-health"
    for name in ("security", "zizmor"):
        assert "if" not in jobs[name]
        assert jobs[name]["needs"] == "actions-health"
    for name in ("codeql", "branch-hygiene"):
        assert jobs[name]["if"] == "needs.clock.outputs.dow == 'Mon'"
    assert jobs["mutation"]["if"] == "needs.clock.outputs.dow == 'Sun'"
    daily = jobs["generated-artifact-daily"]
    uploads = {
        step["name"]: step
        for step in daily["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    }
    assert uploads["Upload success evidence"]["with"]["retention-days"] == 7
    assert uploads["Upload success evidence"]["if"] == (
        "always() && !cancelled() && steps.partition.outputs.bucket == 'success'"
    )
    assert uploads["Upload non-success diagnostics"]["if"] == (
        "always() && !cancelled() && (steps.partition.outputs.bucket == 'diagnostics' || steps.partition.outcome != 'success')"
    )
    assert uploads["Upload non-success diagnostics"]["with"]["retention-days"] == 90
    cancelled = uploads["Upload cancellation diagnostics best effort"]
    assert cancelled["if"] == "cancelled()"
    assert cancelled["with"]["retention-days"] == 90
    assert cancelled["with"]["if-no-files-found"] == "warn"
    assert "shadow-guard" not in jobs
    assert str(jobs["tests"]["uses"]).endswith("tests.yml")
    assert jobs["tests"]["with"]["generated-artifacts"] is True
    assert str(jobs["e2e"]["uses"]).endswith("e2e-matrix-health.yml")
    assert str(jobs["duplication"]["uses"]).endswith("duplication-complexity.yml")
    assert str(jobs["import-linter"]["uses"]).endswith("import-linter.yml")


def test_syft_sbom_is_generated_on_release_and_ghcr_push() -> None:
    release = _load_yaml(RELEASE_WORKFLOW)
    docker = _load_yaml(ROOT / ".github/workflows/docker-publish.yml")
    sbom_sha = "dfcb83b97731532d72be422cbc51ee64adb6fd56"
    assert sbom_sha in policy.ALLOWED_USES["anchore/sbom-action"]
    release_uses = _step_uses(release, "build")
    docker_uses = _step_uses(docker, "docker-push")

    assert f"anchore/sbom-action@{sbom_sha}" in release_uses
    assert f"anchore/sbom-action@{sbom_sha}" in docker_uses


_WRITE_PERMISSION_KEYS = (
    "packages",
    "contents",
    "id-token",
    "security-events",
    "issues",
    "pull-requests",
)


def _effective_permissions(workflow: dict[str, Any], job: dict[str, Any]) -> object:
    return job["permissions"] if "permissions" in job else workflow.get("permissions")


def _permissions_have_any_write(permissions: object) -> bool:
    if permissions == "write-all":
        return True
    if not isinstance(permissions, dict):
        return False
    return any(str(value).lower() == "write" for value in permissions.values())


def _job_has_write_permission(workflow: dict[str, Any], job: dict[str, Any]) -> bool:
    permissions = _effective_permissions(workflow, job)
    if permissions == "write-all":
        return True
    if not isinstance(permissions, dict):
        return False
    return any(
        str(permissions.get(key, "")).lower() == "write"
        for key in _WRITE_PERMISSION_KEYS
    )


def test_checkouts_without_git_push_disable_credentials() -> None:
    missing: list[str] = []
    for workflow_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = _load_yaml(workflow_path)
        jobs = workflow.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            job_text = "\n".join(
                str(step.get("run", ""))
                for step in (job.get("steps") or [])
                if isinstance(step, dict)
            )
            if "git push" in job_text:
                continue
            for step in job.get("steps") or []:
                if not isinstance(step, dict):
                    continue
                uses = str(step.get("uses", ""))
                if not uses.startswith("actions/checkout@"):
                    continue
                persist = (step.get("with") or {}).get("persist-credentials")
                if persist is not False:
                    missing.append(f"{workflow_path.name}:{job_name}")
    assert not missing, (
        "checkout steps without git push must set persist-credentials: false:\n"
        + "\n".join(missing)
    )


def test_write_capable_jobs_disable_checkout_credentials() -> None:
    missing: list[str] = []
    for workflow_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = _load_yaml(workflow_path)
        jobs = workflow.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            if not _job_has_write_permission(workflow, job):
                continue
            for step in job.get("steps") or []:
                if not isinstance(step, dict):
                    continue
                uses = str(step.get("uses", ""))
                if not uses.startswith("actions/checkout@"):
                    continue
                persist = (step.get("with") or {}).get("persist-credentials")
                if persist is not False:
                    missing.append(f"{workflow_path.name}:{job_name}")
    assert not missing, (
        "write-capable jobs must set persist-credentials: false on checkout:\n"
        + "\n".join(missing)
    )


def test_write_capable_jobs_do_not_checkout_pull_request_merge_refs() -> None:
    violations: list[str] = []
    for workflow_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = _load_yaml(workflow_path)
        jobs = workflow.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            permissions = _effective_permissions(workflow, job)
            if not _permissions_have_any_write(permissions):
                continue
            for step in job.get("steps") or []:
                if not isinstance(step, dict):
                    continue
                uses = str(step.get("uses", ""))
                if not uses.startswith("actions/checkout@"):
                    continue
                checkout_ref = str((step.get("with") or {}).get("ref", ""))
                if "refs/pull/" in checkout_ref:
                    violations.append(f"{workflow_path.name}:{job_name}:{checkout_ref}")
    assert not violations, (
        "write-capable jobs must not execute pull-request merge refs:\n"
        + "\n".join(violations)
    )


def test_workflows_do_not_ship_temporary_files() -> None:
    forbidden = (
        re.compile(r"^tmp-"),
        re.compile(r"^temporary-"),
        re.compile(r"^codex-.*diagnostic"),
        re.compile(r"^codex-temp-"),
        re.compile(r"^temp-.*diagnosis"),
    )
    shipped = sorted(
        path.name
        for path in (ROOT / ".github" / "workflows").glob("*.yml")
        if any(pattern.search(path.stem) for pattern in forbidden)
    )
    assert shipped == [], (
        "temporary GitHub Actions workflows must not remain on the default branch:\n"
        + "\n".join(shipped)
    )


def test_named_workflows_declare_top_level_contents_read() -> None:
    for name in (
        "branch-hygiene.yml",
        "contract-governance-fast-check.yml",
        "schema-governance.yml",
        "stale.yml",
    ):
        workflow = _load_yaml(ROOT / ".github" / "workflows" / name)
        perms = workflow.get("permissions")
        assert isinstance(perms, dict), name
        assert perms.get("contents") == "read", name


def test_canonical_uv_action_pair_is_setup_python_uv() -> None:
    action = (
        ROOT / ".github" / "actions" / "setup-python-uv" / "action.yml"
    ).read_text(encoding="utf-8")
    assert "37802adc94f370d6bfd71619e3f0bf239e1f3b78" in action
    assert 'version: "0.11.26"' in action
    assert 'default: "3.12"' in action
    contract_path = (
        ROOT / ".github" / "workflows" / "contract-governance-fast-check.yml"
    )
    contract = contract_path.read_text(encoding="utf-8")
    assert "UV_VERSION" not in contract
    assert "./.github/actions/setup-python-uv" in contract


def test_zizmor_workflow_is_path_filtered_and_sha_pinned() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/zizmor.yml")
    triggers = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    zizmor_sha = "1b4550e929643b8b26a62303c6bd64814271a4f1"
    assert zizmor_sha in policy.ALLOWED_USES["zizmorcore/zizmor-action"]
    zizmor_step = next(
        step
        for step in workflow["jobs"]["zizmor"]["steps"]
        if str(step.get("uses", "")).startswith("zizmorcore/zizmor-action@")
    )
    labeler = (ROOT / ".github/workflows/labeler.yml").read_text(encoding="utf-8")

    coordinator = (ROOT / ".github/workflows/pr-required.yml").read_text(
        encoding="utf-8"
    )
    assert set(triggers) == {"workflow_call", "workflow_dispatch"}
    assert "pull_request" not in triggers
    assert "push" not in triggers
    assert zizmor_step["uses"] == f"zizmorcore/zizmor-action@{zizmor_sha}"
    assert f"zizmorcore/zizmor-action@{zizmor_sha}" in coordinator
    assert zizmor_step["with"]["min-severity"] == "high"
    assert zizmor_step["with"]["min-confidence"] == "high"
    assert zizmor_step["with"]["version"] == "1.29.0"
    assert "pull_request_target removed (#11234)" in labeler
    assert "dangerous-triggers exception was dropped in #12071" in labeler
    assert "if: ${{ false }}" in labeler
    # #12071: with pull_request_target staying off (#11234), the labeler.yml
    # dangerous-triggers ignore was removed; the policy must carry no ignores.
    zizmor_policy = _load_yaml(ROOT / ".github/zizmor.yml")
    assert not zizmor_policy.get("rules")


def test_labeler_pilot_is_manual_additive_and_read_only_by_default() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/labeler.yml")
    triggers = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    jobs = workflow["jobs"]
    assert set(triggers) == {"workflow_dispatch"}
    assert triggers["workflow_dispatch"]["inputs"]["apply"]["default"] is False
    assert workflow["permissions"] == {}
    assert jobs["preview"]["permissions"] == {"pull-requests": "read"}
    assert jobs["apply"]["permissions"] == {"pull-requests": "write"}
    assert jobs["apply"]["needs"] == "preview"
    assert "inputs.apply" in jobs["apply"]["if"]
    assert all("refs/heads/main" in jobs[job]["if"] for job in ("preview", "apply"))
    preview = jobs["preview"]["steps"][0]["run"]
    label_config = _load_yaml(ROOT / ".github/labeler.yml")
    for label in ("ci/cd", "documentation", "config"):
        path = label_config[label][0]["changed-files"][0]["any-glob-to-any-file"]
        assert path.endswith("**")
        assert f'"{label}": "{path.removesuffix("**")}"' in preview
    apply = jobs["apply"]["steps"][0]["run"]
    assert '"$current" != "$EXPECTED_HEAD"' in apply
    assert "--method POST" in apply and "--method PUT" not in apply


def test_labeler_preview_rules_match_config_and_stay_out_of_apply() -> None:
    workflow = _load_yaml(ROOT / ".github/workflows/labeler.yml")
    preview = workflow["jobs"]["preview"]["steps"][0]["run"]
    config = _load_yaml(ROOT / ".github/labeler.yml")
    governance = _load_yaml(ROOT / "configs/quality/github_governance_policy.json")
    required = set(governance["labels"]["automation_required"])
    groups = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in ast.parse(preview).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in {"prefixes", "preview_only"}
    }
    assert set(groups["prefixes"]) == {"ci/cd", "documentation", "config"}
    assert set(groups["preview_only"]) == {
        "testing",
        *(name for name in config if name.startswith("layer:")),
    }
    for group in groups.values():
        assert group.keys() <= required
        for name, prefix in group.items():
            pattern = config[name][0]["changed-files"][0]["any-glob-to-any-file"]
            assert pattern == f"{prefix}**"
    assert "json.dumps(labels)" in preview
    assert "json.dumps(suggestions)" not in preview


def test_osv_high_critical_gate_ignores_medium_and_fails_high() -> None:
    medium = {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "pip", "version": "26.1.2"},
                        "vulnerabilities": [
                            {
                                "id": "PYSEC-2026-3721",
                                "database_specific": {"severity": "MEDIUM"},
                                "severity": [{"score": 6.5}],
                            }
                        ],
                    }
                ]
            }
        ]
    }
    high = {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "demo", "version": "1.0"},
                        "vulnerabilities": [
                            {
                                "id": "GHSA-high",
                                "database_specific": {"severity": "HIGH"},
                            }
                        ],
                    }
                ]
            }
        ]
    }

    vector_medium = {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "pip", "version": "26.1.2"},
                        "vulnerabilities": [
                            {
                                "id": "PYSEC-2026-3721",
                                "severity": [
                                    {
                                        "type": "CVSS_V3",
                                        "score": (
                                            "CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:U/C:N/I:H/A:N"
                                        ),
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        ]
    }

    assert policy.collect_blocking_osv_findings(medium) == []
    assert policy.collect_blocking_osv_findings(vector_medium) == []
    assert policy.collect_blocking_osv_findings(high) == ["GHSA-high HIGH demo==1.0"]

    # Picomatch residual allowlisting is forbidden; vulnerable versions stay
    # fail-closed. Consumers remediates via .github/tooling/picomatch-backport.
    picomatch_vulnerable = {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "picomatch", "version": "4.0.7"},
                        "vulnerabilities": [
                            {
                                "id": "GHSA-fc5q-39xc-vjpf",
                                "database_specific": {"severity": "HIGH"},
                            }
                        ],
                    }
                ]
            }
        ]
    }
    assert policy.collect_blocking_osv_findings(picomatch_vulnerable) == [
        "GHSA-fc5q-39xc-vjpf HIGH picomatch==4.0.7"
    ]


def test_osv_gate_fails_closed_for_unknown_severity() -> None:
    payload = {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "demo", "version": "2.0"},
                        "vulnerabilities": [{"id": "GHSA-unknown"}],
                    }
                ]
            }
        ]
    }

    assert policy.collect_blocking_osv_findings(payload) == [
        "GHSA-unknown UNKNOWN demo==2.0"
    ]
    assert policy.collect_blocking_osv_findings({}) == [
        "OSV JSON missing results array"
    ]


def test_osv_gate_ignores_malformed_nested_entries_without_reordering() -> None:
    payload = {
        "results": [
            None,
            {"packages": [None, {"package": "invalid"}]},
            {
                "packages": [
                    {
                        "package": {"name": "first", "version": "1"},
                        "vulnerabilities": [
                            None,
                            {
                                "id": "LOW-id",
                                "database_specific": {"severity": "LOW"},
                            },
                            {
                                "id": "HIGH-id",
                                "database_specific": {"severity": "HIGH"},
                            },
                        ],
                    },
                    {
                        "vulnerabilities": [
                            {
                                "id": "CRITICAL-id",
                                "database_specific": {"severity": "CRITICAL"},
                            }
                        ]
                    },
                ]
            },
        ]
    }

    assert policy.collect_blocking_osv_findings(payload) == [
        "HIGH-id HIGH first==1",
        "CRITICAL-id CRITICAL unknown==?",
    ]


def test_cvss_vector_parser_rejects_non_v3_and_incomplete_vectors() -> None:
    assert policy._cvss_from_vector("not-a-vector") is None
    assert policy._cvss_from_vector("CVSS:3.1/AV:N/AC:L") is None


def test_security_policy_lists_canonical_supply_chain_scanners() -> None:
    security_md = (ROOT / ".github/SECURITY.md").read_text(encoding="utf-8")

    for needle in (
        "Dependency review",
        "Gitleaks",
        "OSV-Scanner",
        "CodeQL",
        "OpenSSF Scorecard",
        "Syft SBOM",
        "zizmor",
    ):
        assert needle in security_md


ARCHITECTURE_FULL_MARKERS = "not slow and not benchmark and not memory"
WINDOWS_ATOMIC_REL = "tests/integration/infrastructure/storage/test_atomic.py"
RETIRED_IDE_ARCH_FULL = "pytest-architecture-full"
IDE_SLOW_ARCH_NAME = "pytest-architecture-slow-governance"


def _pytest_marker_expression(command: str) -> str:
    match = re.search(r'-m\s+"([^"]+)"', command)
    assert match is not None, command
    return str(match.group(1))


def test_architecture_full_hook_matches_ci_arch_tests_and_test_matrix() -> None:
    """GHA-021 / #9738: architecture-full ≡ arch-tests ≡ test_matrix architecture."""
    pre_commit = yaml.safe_load(
        (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    )
    hook_entry = ""
    for repo in pre_commit.get("repos", []):
        for hook in repo.get("hooks", []):
            if hook.get("id") == "architecture-full":
                hook_entry = str(hook.get("entry") or "")
                break
    assert hook_entry, "missing pre-commit hook architecture-full"
    hook_markers = _pytest_marker_expression(hook_entry.replace("\n", " "))

    import_linter = _load_yaml(ALWAYS_ON_REQUIRED_CHECKS["checks-complete"])
    arch_job = import_linter["jobs"]["arch-tests"]
    arch_runs = [
        str(step.get("run") or "")
        for step in arch_job["steps"]
        if isinstance(step, dict)
    ]
    pytest_run = next(run for run in arch_runs if "run_pytest_sharded.sh" in run)
    ci_markers = _pytest_marker_expression(pytest_run)

    matrix = yaml.safe_load(
        (ROOT / "configs/quality/test_matrix.yaml").read_text(encoding="utf-8")
    )
    lane_markers = str(
        matrix["test_lanes"]["lanes"]["architecture"]["marker_expression"]
    )

    assert hook_markers == ARCHITECTURE_FULL_MARKERS
    assert ci_markers == ARCHITECTURE_FULL_MARKERS
    assert lane_markers == ARCHITECTURE_FULL_MARKERS
    assert '--shard "${{ matrix.shard }}"' in pytest_run
    assert "--no-cov" in pytest_run

    policy = GITHUB_POLICY.read_text(encoding="utf-8")
    assert "### Architecture lane names (`architecture-full`)" in policy
    assert "`arch-tests`" in policy
    assert IDE_SLOW_ARCH_NAME in policy
    assert RETIRED_IDE_ARCH_FULL not in policy
    assert "unconditional GitHub required checks" in policy


def test_ide_slow_architecture_sweep_is_not_named_architecture_full() -> None:
    """GHA-021 / #9738: IDE slow sweep must not be branded architecture-full."""
    run_dir = ROOT / "configs/ide/pycharm/runConfigurations"
    assert not (run_dir / "Pytest_Architecture_Full.xml").exists()
    slow_xml = run_dir / "Pytest_Architecture_Slow_Governance.xml"
    text = slow_xml.read_text(encoding="utf-8")
    assert f'name="{IDE_SLOW_ARCH_NAME}"' in text
    assert RETIRED_IDE_ARCH_FULL not in text
    assert "architecture and not benchmark and not memory" in text


def test_windows_atomic_write_stress_pytest_path_exists() -> None:
    """GHA-022 / #9739: nightly Windows job must point at the live integration module."""
    workflow = _load_yaml(ARCHITECTURE_WORKFLOW)
    job = workflow["jobs"]["windows-atomic-write-stress-nightly"]
    runs = "\n".join(
        str(step.get("run") or "") for step in job["steps"] if isinstance(step, dict)
    )
    assert WINDOWS_ATOMIC_REL in runs
    assert "tests/unit/infrastructure/storage/test_atomic.py" not in runs
    assert "windows_lock_stress" in runs
    assert (ROOT / WINDOWS_ATOMIC_REL).is_file()


def test_test_fast_and_test_matrix_use_distinct_python_versions() -> None:
    """GHA-023 / #9740: 3.12 fail-fast vs 3.13 coverage; keep coverage-verify."""
    workflow = _load_yaml(TESTS_WORKFLOW)
    fast_versions: list[str] = []
    for step in workflow["jobs"]["test-fast"]["steps"]:
        if not isinstance(step, dict):
            continue
        uses = str(step.get("uses") or "")
        if uses.endswith("setup-python-uv"):
            pinned = (step.get("with") or {}).get("python-version")
            fast_versions.append(str(pinned))
    assert fast_versions == ["3.12"]
    matrix_versions = workflow["jobs"]["test-matrix"]["strategy"]["matrix"][
        "python-version"
    ]
    assert matrix_versions == ["3.13"]
    assert "coverage-verify" in workflow["jobs"]


def test_all_pull_request_workflows_define_cancellation_concurrency() -> None:
    """Every PR-facing workflow cancels superseded runs for the same PR."""
    violations: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = _load_yaml(path)
        triggers = workflow.get("on", workflow.get(True))
        if not isinstance(triggers, dict) or not {
            "pull_request",
            "pull_request_target",
        }.intersection(triggers):
            continue
        concurrency = workflow.get("concurrency")
        if not isinstance(concurrency, dict):
            violations.append(f"{path.name}: missing workflow concurrency")
            continue
        group = str(concurrency.get("group", ""))
        cancel = concurrency.get("cancel-in-progress")
        if "${{ github.workflow }}" not in group:
            violations.append(f"{path.name}: group must include github.workflow")
        has_pr_number = "github.event.pull_request.number" in group
        has_pr_ref = "pull_request_target" not in triggers and any(
            ref in group for ref in ("github.ref", "github.head_ref")
        )
        if not (has_pr_number or has_pr_ref):
            violations.append(f"{path.name}: group must include stable PR identity")
        if cancel in {None, False, "false", ""}:
            violations.append(
                f"{path.name}: PR concurrency must cancel superseded runs"
            )
    assert violations == []


def test_scorecard_token_permissions_define_workflow_readonly_defaults() -> None:
    """Scorecard Token-Permissions requires an explicit read-only workflow default."""
    for rel in (
        ".github/workflows/tests.yml",
        ".github/workflows/e2e-matrix-health.yml",
        ".github/workflows/pr-required.yml",
        ".github/workflows/release.yml",
    ):
        workflow = _load_yaml(ROOT / rel)
        permissions = workflow.get("permissions")
        assert isinstance(permissions, dict), rel
        assert permissions.get("contents") == "read", rel
        assert "write-all" not in {
            str(value).lower() for value in permissions.values()
        }, rel


def test_build_provenance_binds_release_files_and_published_ghcr_digest() -> None:
    """Provenance covers built files and the exact promoted manifest, with scoped OIDC."""
    release = _load_yaml(RELEASE_WORKFLOW)
    docker = _load_yaml(ROOT / ".github/workflows/docker-publish.yml")
    action = "actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8"
    build = release["jobs"]["build"]
    publish = docker["jobs"]["docker-push"]
    for job in (build, publish):
        assert job["permissions"]["attestations"] == "write"
        assert job["permissions"]["id-token"] == "write"
        assert not job.get("continue-on-error", False)
    dist_attest = next(step for step in build["steps"] if step.get("uses") == action)
    image_attest = next(step for step in publish["steps"] if step.get("uses") == action)
    assert dist_attest["with"]["subject-path"] == "dist/*"
    assert image_attest["with"] == {
        "subject-name": "${{ steps.ghcr.outputs.image_base }}",
        "subject-digest": "${{ steps.publish.outputs.digest }}",
        "push-to-registry": True,
    }
    push_step = next(step for step in publish["steps"] if step.get("id") == "publish")
    assert 'docker push "${sha_ref}"' in push_step["run"]
    assert "imagetools inspect" in push_step["run"]
    assert 'sha256sum "${manifest}"' in push_step["run"]
    sbom = next(
        step for step in publish["steps"] if step["name"] == "Generate GHCR image SBOM"
    )
    assert sbom["with"]["image"] == (
        "${{ steps.ghcr.outputs.image_base }}@${{ steps.publish.outputs.digest }}"
    )
    promote = next(
        step
        for step in publish["steps"]
        if step["name"] == "Promote the attested image to the main tag"
    )
    assert publish["steps"].index(sbom) < publish["steps"].index(image_attest)
    assert publish["steps"].index(image_attest) < publish["steps"].index(promote)
    assert promote["env"]["EXPECTED_DIGEST"] == "${{ steps.publish.outputs.digest }}"
    assert "imagetools create --prefer-index=false" in promote["run"]
    assert promote["run"].index("/branches/main") < promote["run"].index(
        "imagetools create"
    )
    assert '"sha256:${actual_digest%% *}" != "${EXPECTED_DIGEST}"' in promote["run"]
    assert 'echo "digest=${digest}" >> "$GITHUB_OUTPUT"' in push_step["run"]
    assert publish["steps"].index(push_step) < publish["steps"].index(image_attest)
    assert publish["environment"] == "ghcr-publish"
    assert publish["if"] == (
        "needs.docker-publish-gate.result == 'success' && "
        "needs.docker-publish-gate.outputs.current == 'true'"
    )
    assert release["permissions"] == docker["permissions"] == {"contents": "read"}
    caller = _load_yaml(ROOT / ".github/workflows/main-ghcr-publish.yml")["jobs"][
        "publish"
    ]
    for permission in ("id-token", "attestations"):
        assert caller["permissions"][permission] == publish["permissions"][permission]
    for name, job in docker["jobs"].items():
        if name != "docker-push":
            assert job.get("permissions", {}).get("id-token") != "write"
            assert job.get("permissions", {}).get("attestations") != "write"


def test_opencode_phase1_jobs_have_timeout() -> None:
    """#11042: review and triage must not inherit the 360-minute runner default."""
    for relative in (
        ".github/workflows/opencode-pr-review.yml",
        ".github/workflows/opencode-triage.yml",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        live = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        assert "anomalyco/opencode" not in live
        assert "id-token:" not in live
        assert "secrets." not in live
        assert "pull_request:" not in live
        assert "issues:" not in live
        assert "\non:\n  workflow_dispatch:\n" in text
        document = _load_yaml(ROOT / relative)
        for name, job in document["jobs"].items():
            if "runs-on" not in job:
                continue
            timeout = int(job.get("timeout-minutes", 0))
            assert timeout >= 15, f"{relative}::{name} timeout-minutes={timeout}"
    assert "anomalyco/opencode/github" not in policy.ALLOWED_USES


def test_action_sha_version_comments_match_allowlist() -> None:
    """#11044: a uses-line version comment must match the ALLOWED_USES comment."""
    assert policy.collect_version_comment_mismatches() == []


def test_runtime_policy_rejects_sha_pin_missing_version_comment() -> None:
    """#14207: a valid full-SHA pin still fails without the version comment."""
    allowlist = {"cf430e030ddbb5b0abf93d22962f4752f3646cd9": {"v7.0.2"}}
    missing = policy._workflow_version_comment_violation(
        Path("workflow.yml"),
        1,
        "        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
        allowlist,
    )
    present = policy._workflow_version_comment_violation(
        Path("workflow.yml"),
        2,
        "        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
        allowlist,
    )
    local = policy._workflow_version_comment_violation(
        Path("workflow.yml"),
        3,
        "        uses: ./.github/actions/setup-python-uv",
        allowlist,
    )

    assert missing is not None
    assert "missing required version comment" in missing
    assert present is None
    assert local is None


def test_diagram_nightly_phase2_has_timeout() -> None:
    """#11043: the write-capable nightly job keeps a bound before if:false is lifted."""
    job = _load_yaml(ROOT / ".github/workflows/diagram-nightly.yml")["jobs"][
        "nightly-phase2"
    ]
    assert int(job.get("timeout-minutes", 0)) >= 15


def test_pr_required_fetch_depth_keeps_class_lane_history() -> None:
    """Class lane must see base...head. Shallow clones stay on history-free jobs."""
    jobs = _load_yaml(ROOT / ".github/workflows/pr-required.yml")["jobs"]

    def checkout_steps(job_name: str) -> list[dict[str, Any]]:
        return [
            step
            for step in jobs[job_name]["steps"]
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]

    def checkout_depth(job_name: str) -> int:
        return int(checkout_steps(job_name)[0]["with"]["fetch-depth"])

    assert checkout_depth("classify-changes") == 0
    assert checkout_depth("fast-governance") == 1
    assert checkout_depth("pr-gate-complete") == 1

    pull_request, dispatch = checkout_steps("class-lane")
    assert pull_request["if"] == "github.event_name == 'pull_request'"
    assert pull_request["with"]["persist-credentials"] is False
    assert pull_request["with"]["ref"] == "${{ github.sha }}"
    assert "head_sha" not in str(pull_request["with"]["ref"])
    assert int(pull_request["with"]["fetch-depth"]) == 0
    assert pull_request["with"]["filter"] == "blob:none"
    assert dispatch["if"] == "github.event_name == 'workflow_dispatch'"
    assert dispatch["with"]["ref"] == "${{ github.sha }}"
    assert "needs" not in str(dispatch["with"]["ref"])
    assert "head_sha" not in str(dispatch["with"]["ref"])
    assert dispatch["with"]["persist-credentials"] is False
    assert int(dispatch["with"]["fetch-depth"]) == 0
    assert dispatch["with"]["filter"] == "blob:none"
    setup_node = next(
        step for step in jobs["class-lane"]["steps"] if step.get("id") == "setup-node"
    )
    assert "cache" not in (setup_node.get("with") or {})


def test_commitlint_uses_pinned_git_range_without_github_cli() -> None:
    """Both commit gates must work without PR API credentials or Docker Hub."""
    for workflow, job, base, head in (
        (
            "pr-required",
            "fast-governance",
            "needs.classify-changes.outputs.base_sha",
            "needs.classify-changes.outputs.head_sha",
        ),
        (
            "commit-lint",
            "commit-lint",
            "github.event.pull_request.base.sha || github.event.before",
            "github.event.pull_request.head.sha || github.sha",
        ),
    ):
        jobs = _load_yaml(ROOT / f".github/workflows/{workflow}.yml")["jobs"]
        steps = jobs[job]["steps"]
        assert not any("wagoid/" in step.get("uses", "") for step in steps)
        lint = next(
            step for step in steps if step.get("name") == "Lint commit messages"
        )
        setup_node = steps[steps.index(lint) - 1]
        assert setup_node["uses"].startswith("actions/setup-node@")
        assert setup_node["with"]["node-version"] == "24"
        assert lint["env"] == {
            "BASE_SHA": "${{ " + base + " }}",
            "HEAD_SHA": "${{ " + head + " }}",
        }
        run = lint["run"]
        assert "gh api" not in run
        assert "npm ci --ignore-scripts" in run
        assert 'git rev-list --count "$BASE_SHA..$HEAD_SHA"' in run
        assert (
            'commitlint --config commitlint.config.mjs --from "$BASE_SHA" --to "$HEAD_SHA"'
            in run
        )
        if job == "fast-governance":
            assert run.index("--unshallow") < run.index("git rev-list")
        else:
            assert int(steps[0]["with"]["fetch-depth"]) == 0
