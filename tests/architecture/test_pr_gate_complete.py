# pyright: reportArgumentType=false
"""Architecture guards for pr-gate-complete aggregator (#9975)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "configs/quality/github_required_checks.yaml"
COORDINATOR = ROOT / ".github/workflows/pr-required.yml"
GITHUB_POLICY = ROOT / "docs/00-project/governance/05-github-policy.md"

EXPECTED_GATES = {
    "lint-arch",
    "tests",
    "type-checking",
    "security",
    "docker",
    "duplication",
    "root-hygiene",
    "generated-artifacts",
    "compiled-artifacts",
    "commit-governance",
    "docs-governance",
}
EXPECTED_CANONICAL_CHECKS = {
    "ruff",
    "mypy",
    "dependency-lock",
    "architecture",
    "integration",
    "dq-consistency",
    "root-hygiene",
    "compiled-artifacts",
    "security-scans",
    "canonical-manifest-hashes",
    "commit-governance",
    "docs-governance",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_full_suite_affected_pass_has_bounded_workload_budget() -> None:
    """The suite root gets the full budget even with residual architecture nodes."""
    job = _load_yaml(COORDINATOR)["jobs"]["class-lane"]
    step = next(step for step in job["steps"] if step.get("id") == "affected-pytest")
    script = step["run"]
    assert "parallel_timeout=900" in script
    assert 'for target in "${targets[@]}"; do' in script
    assert 'if [[ "${target%/}" == "tests" ]]; then' in script
    assert 'if [[ "$full_suite" == "true" ]]; then' in script
    assert "parallel_timeout=2400" in script
    assert '--parallel-timeout-seconds "$parallel_timeout"' in script
    assert '--target "${targets[@]}"' in script
    assert '--parallel-marker "not serial"' in script
    assert '--serial-marker "serial"' in script
    assert "--no-fallback" in script
    assert "subtract-affected" in script
    assert "--fixed-targets tests/architecture" in script
    assert "affected-nodes-deduplicated.txt" in script
    assert "affected-fixed-ignores.txt" in script
    assert "already covered by the fixed architecture lane" in script
    assert "--ignore=${ignore_path}" in script
    assert job["timeout-minutes"] == 90


@pytest.mark.parametrize(
    ("job_id", "pytest_step", "artifact_name"),
    [
        ("architecture-lane", "arch-pytest", "pr-architecture-pytest"),
        ("class-lane", "affected-pytest", "pr-affected-pytest"),
    ],
)
def test_pr_test_lanes_retain_per_case_execution_evidence(
    job_id: str, pytest_step: str, artifact_name: str
) -> None:
    """Each executed PR test lane keeps its SHA-bound JUnit outcomes."""
    steps = _load_yaml(COORDINATOR)["jobs"][job_id]["steps"]
    executed = next(step for step in steps if step.get("id") == pytest_step)
    uploads = [
        step
        for step in steps
        if step.get("uses", "").startswith("actions/upload-artifact@")
        and step.get("with", {}).get("name", "").startswith(artifact_name)
    ]
    assert len(uploads) == 1
    upload = uploads[0]
    assert steps.index(executed) < steps.index(upload)
    assert "always()" in upload["if"] and "!cancelled()" in upload["if"]
    assert f"steps.{pytest_step}.outcome != 'skipped'" in upload["if"]
    assert "github.event.pull_request.head.sha" in upload["with"]["name"]
    assert "github.sha" in upload["with"]["name"]
    if job_id == "architecture-lane":
        assert "matrix.shard" in upload["with"]["name"]
    assert "reports/quality/junit_parallel.xml" in upload["with"]["path"]
    assert "reports/quality/junit_serial.xml" in upload["with"]["path"]


def test_catalog_exists_and_has_expected_gates() -> None:
    assert CATALOG.is_file(), (
        "catalog configs/quality/github_required_checks.yaml must exist"
    )
    data = _load_yaml(CATALOG)
    assert data.get("aggregator") == "pr-gate-complete"
    assert data.get("coordinator_workflow") == ".github/workflows/pr-required.yml"
    assert data.get("version") == 4
    assert data.get("schema_version") == 1
    gates = {g["id"] for g in data.get("gates", [])}
    assert gates == EXPECTED_GATES, f"gate mismatch: {gates ^ EXPECTED_GATES}"
    policy = data.get("policy", {})
    assert policy.get("allow_skipped_as_success") is False
    assert policy.get("require_sha_binding") is True
    for gate in data["gates"]:
        assert "owner_workflow" in gate
        assert "allowed_results" in gate

    canonical_checks = data.get("canonical_checks", [])
    assert {check["id"] for check in canonical_checks} == EXPECTED_CANONICAL_CHECKS
    assert len({check["id"] for check in canonical_checks}) == len(canonical_checks)
    for check in canonical_checks:
        assert check["owner_workflow"].startswith(".github/workflows/")
        assert check["owner_jobs"]
        assert check["selectors"]
        assert check["events"]
        assert check["status"] in {"blocking", "advisory_evidence"}
        assert check["duplicate_policy"] == "forbidden"


def test_coordinator_materializes_on_supported_pr_bases_after_owner_cutover() -> None:
    assert COORDINATOR.is_file(), "pr-required.yml must exist"
    data = _load_yaml(COORDINATOR)
    on = data.get("on", data.get(True, {}))
    assert isinstance(on, dict)
    assert set(on) == {"pull_request", "workflow_dispatch"}
    assert on["pull_request"] == {"branches": ["main"]}
    perms = data.get("permissions", {})
    assert perms == {"contents": "read"} or perms.get("contents") == "read"
    conc = data.get("concurrency", {})
    group = str(conc.get("group", ""))
    assert "github.workflow" in group
    assert "github.event.pull_request.number" in group or "github.sha" in group
    assert "cancel-in-progress" in conc


def test_coordinator_has_classify_and_aggregate_jobs() -> None:
    """Aggregator needs every lane owner, including the reusable docs-lane."""
    data = _load_yaml(COORDINATOR)
    jobs = data.get("jobs", {})
    assert "classify-changes" in jobs
    assert "pr-gate-complete" in jobs
    agg = jobs["pr-gate-complete"]
    assert str(agg.get("if", "")).strip() == "${{ always() }}"
    needs = set(agg.get("needs", []))
    assert needs == {
        "classify-changes",
        "fast-governance",
        "architecture-lane",
        "ex012-evidence",
        "class-lane",
        "docs-lane",
        "docker-lane",
    }
    # The docs owner runs in the first wave, but its result still gates the PR.
    assert not {"needs", "if", "continue-on-error"} & jobs["docs-lane"].keys()
    classify = jobs["classify-changes"]
    assert "head_sha" in str(classify.get("outputs", {}))
    assert int(classify.get("timeout-minutes", 0)) >= 15


def test_decision_summary_renders_matrix_without_changed_paths(tmp_path: Path) -> None:
    steps = _load_yaml(COORDINATOR)["jobs"]["classify-changes"]["steps"]
    step = next(s for s in steps if s["name"] == "Publish decision matrix summary")
    matrix = tmp_path / "reports/quality/pr-gate-decisions.json"
    matrix.parent.mkdir(parents=True)
    matrix.write_text(
        json.dumps(
            {
                "decisions": {
                    "tests": {"decision": "required", "reason": "path_match"},
                },
                "changed_files": ["private-path"],
            }
        ),
        encoding="utf-8",
    )
    summary = tmp_path / "summary.md"
    subprocess.run(
        [sys.executable, "-c", step["run"]],
        cwd=tmp_path,
        env={"GITHUB_STEP_SUMMARY": str(summary)},
        check=True,
    )
    text = summary.read_text(encoding="utf-8")
    assert "| `tests` | required | path_match |" in text
    assert "private-path" not in text


@pytest.mark.parametrize("blocked", [True, False])
def test_blocked_pr_summary_fails_before_setup_only_for_blocked_lanes(
    tmp_path: Path, *, blocked: bool
) -> None:
    job = _load_yaml(COORDINATOR)["jobs"]["pr-gate-complete"]
    steps = job["steps"]
    step = next(s for s in steps if s["name"] == "Report blocked PR lanes")
    assert step["if"] == "github.event_name == 'pull_request'"
    assert steps[steps.index(step) + 1]["name"] == "Set up Python + uv"
    results = {f"${{{{ needs.{name}.result }}}}": "success" for name in job["needs"]}
    assert set(results) == set(step["env"].values()) - {step["env"]["HEAD_SHA"]}
    results["${{ needs.docker-lane.result }}"] = "skipped"
    if blocked:
        results["${{ needs.architecture-lane.result }}"] = "failure"
        results["${{ needs.class-lane.result }}"] = "cancelled"
    summary = tmp_path / "summary.md"
    env = {k: results.get(v, "a" * 40) for k, v in step["env"].items()}
    run = subprocess.run(
        [sys.executable, "-c", step["run"]],
        env={**env, "GITHUB_STEP_SUMMARY": str(summary)},
        check=False,
    )
    if blocked:
        assert run.returncode == 1
        text = summary.read_text(encoding="utf-8")
        assert "**Architecture tests**: failure" in text
        assert "**Class lane**: cancelled" in text
        assert "Docker" not in text
    else:
        assert run.returncode == 0
        assert not summary.exists()


def test_architecture_runs_in_parallel_on_the_ci_sha() -> None:
    jobs = _load_yaml(COORDINATOR)["jobs"]
    architecture = jobs["architecture-lane"]
    assert architecture["needs"] == jobs["class-lane"]["needs"] == "classify-changes"
    assert (
        architecture["if"]
        == "needs['classify-changes'].outputs['lint-arch'] == 'required'"
    )
    assert architecture["steps"][0]["with"]["ref"] == "${{ github.sha }}"
    assert architecture["steps"][0]["with"]["fetch-depth"] == 0
    assert architecture["strategy"] == {"fail-fast": False, "matrix": {"shard": [0, 1]}}
    assert architecture["outputs"] == {
        f"pytest_shard_{i}": f"${{{{ matrix.shard == {i} && steps.arch-pytest.outcome || '' }}}}"
        for i in range(2)
    }
    assert (
        sum(
            step.get("id") == "arch-pytest"
            for job in jobs.values()
            for step in job.get("steps", [])
        )
        == 1
    )


@pytest.mark.parametrize("architecture", ["success", "skipped"])
def test_pr_gate_artifact_links_current_sha_and_run_attempt(
    tmp_path: Path, architecture: str
) -> None:
    head = "a" * 40
    job = _load_yaml(COORDINATOR)["jobs"]["pr-gate-evidence"]
    writer, uploader = job["steps"]
    assert job["permissions"] == {}
    assert "reports/quality/pr-gate-review.md" in uploader["with"]["path"]
    assert writer["shell"] == "python"
    assert writer["env"]["PR_HEAD_SHA"] == ("${{ github.event.pull_request.head.sha }}")
    assert writer["env"]["ARCHITECTURE_RESULT"] == (
        "${{ needs.architecture-lane.result }}"
    )
    env = {
        "PR_HEAD_SHA": head,
        "DECISION_MATRIX": json.dumps({"head_sha": head}),
        "AGGREGATE_RESULTS": "{}",
        "ARCHITECTURE_RESULT": architecture,
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_RUN_ID": "1234",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    result = subprocess.run(
        [sys.executable, "-c", writer["run"]],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    report = (tmp_path / "reports/quality/pr-gate-review.md").read_text(
        encoding="utf-8"
    )
    assert (tmp_path / "summary.md").read_text(encoding="utf-8") == report
    assert "https://github.com/owner/repo/actions/runs/1234/attempts/2" in report
    assert f"https://api.github.com/repos/owner/repo/commits/{head}/status" in report
    assert f"Architecture tests: {architecture}" in report

    wrong_head = subprocess.run(
        [sys.executable, "-c", writer["run"]],
        cwd=tmp_path,
        env={**env, "PR_HEAD_SHA": "b" * 40},
        capture_output=True,
        check=False,
        text=True,
    )
    assert wrong_head.returncode != 0
    assert "does not match the current head SHA" in wrong_head.stderr


@pytest.mark.parametrize(
    ("decision", "job_status", "shard_0", "shard_1", "accepted"),
    [
        ("required", "success", "success", "success", True),
        ("required", "failure", "failure", "success", False),
        ("required", "skipped", "", "", False),
        ("required", "success", "skipped", "success", False),
        ("required", "success", "success", "skipped", False),
        ("required", "cancelled", "success", "", False),
        ("required", "success", "", "success", False),
        ("required", "success", "success", "", False),
        ("not_applicable", "skipped", "", "", True),
        ("not_applicable", "skipped", "success", "", False),
        ("", "skipped", "", "", False),
    ],
)
def test_pr_gate_requires_architecture_success(
    decision: str, job_status: str, shard_0: str, shard_1: str, *, accepted: bool
) -> None:
    jobs = _load_yaml(COORDINATOR)["jobs"]
    steps = jobs["pr-gate-complete"]["steps"]
    index = next(
        i for i, step in enumerate(steps) if step.get("id") == "require-architecture"
    )
    guard = steps[index]
    assert guard["shell"] == "python"
    assert "if" not in guard and "continue-on-error" not in guard
    assert steps[index + 1]["id"] == "validate-aggregate"
    assert guard["env"] == {
        "ARCHITECTURE_DECISION": "${{ needs.classify-changes.outputs['lint-arch'] }}",
        "ARCHITECTURE_RESULT": "${{ needs.architecture-lane.result }}",
        "ARCHITECTURE_PYTEST_SHARD_0": "${{ needs.architecture-lane.outputs.pytest_shard_0 }}",
        "ARCHITECTURE_PYTEST_SHARD_1": "${{ needs.architecture-lane.outputs.pytest_shard_1 }}",
    }
    assert (
        "needs.pr-gate-complete.result == 'success'" in jobs["pr-gate-evidence"]["if"]
    )
    result = subprocess.run(
        [sys.executable, "-c", guard["run"]],
        env={
            "ARCHITECTURE_DECISION": decision,
            "ARCHITECTURE_RESULT": job_status,
            "ARCHITECTURE_PYTEST_SHARD_0": shard_0,
            "ARCHITECTURE_PYTEST_SHARD_1": shard_1,
        },
        capture_output=True,
        check=False,
        text=True,
    )
    assert (result.returncode == 0) is accepted, result.stderr
    if not accepted:
        assert "Unexpected architecture pytest result" in result.stderr


def test_leaf_workflows_expose_workflow_call() -> None:
    data = _load_yaml(CATALOG)
    for gate in data["gates"]:
        if gate["id"] not in EXPECTED_GATES:
            continue
        wf_path = ROOT / gate["owner_workflow"]
        assert wf_path.is_file(), f"{wf_path} missing"
        wf = _load_yaml(wf_path)
        on = wf.get("on", wf.get(True, {}))
        assert isinstance(on, dict)
        assert "workflow_call" in on, (
            f"{wf_path.name} must expose workflow_call for reusable invocation"
        )
        assert "pull_request" not in on


def test_policy_doc_mentions_shadow_aggregator() -> None:
    text = GITHUB_POLICY.read_text(encoding="utf-8")
    assert "pr-gate-complete" in text
    assert "configs/quality/github_required_checks.yaml" in text
    assert "shadow" in text.lower()
    assert "live required context" in text.lower()


def test_classify_and_aggregate_checkout_base_ref() -> None:
    text = COORDINATOR.read_text(encoding="utf-8")
    assert (
        text.count("ref: ${{ github.event.pull_request.base.sha || github.sha }}") == 2
    )
    jobs = _load_yaml(COORDINATOR)["jobs"]
    for name in ("classify-changes", "pr-gate-complete"):
        assert jobs[name]["steps"][0]["with"]["ref"] == (
            "${{ github.event.pull_request.base.sha || github.sha }}"
        )
    head_checkouts = [
        name
        for name, job in jobs.items()
        for step in job.get("steps", [])
        if step.get("with", {}).get("ref")
        == "${{ github.event.pull_request.head.sha || github.sha }}"
    ]
    assert head_checkouts == ["ex012-evidence"]
    assert jobs["ex012-evidence"]["permissions"] == {"contents": "read"}


def test_catalog_keeps_target_context_distinct_from_ruleset_mode() -> None:
    """Catalog prose must not treat the coordinator name as a stored ruleset context."""

    data = _load_yaml(CATALOG)
    deployment = data["deployment"]
    policy = data["policy"]
    assert deployment["provider"] == "github_actions"
    assert deployment["required_context"] == "pr-gate-complete"
    assert not str(deployment["required_context"]).startswith("ci/")
    for key in (
        "github_ruleset_13643213_enforcement",
        "github_ruleset_15730586_enforcement",
    ):
        assert policy[key] in {"disabled", "active", "evaluate", "deleted"}
    assert policy["allow_skipped_as_success"] is False
    assert policy["allow_cancelled_as_success"] is False
    assert policy["require_sha_binding"] is True
    header = "\n".join(COORDINATOR.read_text(encoding="utf-8").splitlines()[:16])
    assert "Enforcement stays disabled (#11180)" not in header
    assert "is the context stored" in header
    assert "not active CircleCI protection" in header
    assert "not configured GitHub Actions enforcement" in header


def test_policy_section_3_separates_enforcement_from_stored_contexts() -> None:
    text = GITHUB_POLICY.read_text(encoding="utf-8")
    current = text.split("## 3. Status Checks and Ruleset Contract", maxsplit=1)[1]
    current = current.split("### Historical CircleCI activation", maxsplit=1)[0]
    assert "Current CircleCI protection" not in current
    assert "the active provider is" not in current.lower()
    assert "enforcement: disabled" in current
    assert "`ci/circleci: pr-gate-complete`" in current
    assert "is the context stored" in current
    assert "deleted" in current
    assert "enforcement_verified_date" in current
    assert "2026-10-09" in current
    assert "2026-10-16" in current


def test_only_osv_scanner_uses_continue_on_error_before_severity_gate() -> None:
    text = COORDINATOR.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    steps = workflow["jobs"]["class-lane"]["steps"]
    continuing_steps = [step for step in steps if step.get("continue-on-error")]
    assert len(continuing_steps) == 1
    assert continuing_steps[0]["name"] == "Run OSV-Scanner"
    assert continuing_steps[0].get("continue-on-error") is True
    osv_gate = next(
        step
        for step in steps
        if step.get("name") == "Fail on HIGH/CRITICAL OSV findings"
    )
    assert steps.index(osv_gate) > steps.index(continuing_steps[0])
    assert "--osv-json osv-results.json" in osv_gate["run"]
    record_step = next(
        step for step in steps if step.get("name") == "Record required step outcomes"
    )
    record_run = str(record_step["run"])
    assert '"osv-gate": "${{ steps.osv-gate.outcome }}"' in record_run
    assert '"osv-scan"' not in record_run
    assert "toJson(steps)" not in record_run


def test_aggregator_does_not_use_continue_on_error() -> None:
    """The aggregator must not swallow a failed required check.

    The class lane may continue past the OSV scanner only so the following
    HIGH/CRITICAL gate can fail closed. A GitHub expression such as
    ``${{ true }}`` is rejected: only a missing field or a literal false is
    allowed, except the literal true on Run OSV-Scanner.
    """
    workflow = yaml.safe_load(COORDINATOR.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    for job_name, job in jobs.items():
        assert job.get("continue-on-error", False) is False, job_name
    continuing: list[tuple[str, object, object]] = []
    for job_name, job in jobs.items():
        for step in job.get("steps", []):
            if "continue-on-error" not in step:
                continue
            value = step["continue-on-error"]
            assert value is True or value is False, (job_name, step.get("id"), value)
            if value is True:
                continuing.append((job_name, step.get("name"), step.get("id")))
    assert continuing == [("class-lane", "Run OSV-Scanner", "osv-scan")]
    aggregator_steps = jobs["pr-gate-complete"].get("steps", [])
    assert all("continue-on-error" not in step for step in aggregator_steps)


def test_called_owner_workflows_reject_duplicate_yaml_keys() -> None:
    """GitHub fails pr-required.yml at startup when a reusable owner is invalid YAML."""

    class _UniqueKeyLoader(yaml.SafeLoader):
        pass

    def _construct_mapping(
        loader: yaml.SafeLoader, node: yaml.nodes.MappingNode, deep: bool = False
    ) -> dict[str, Any]:
        mapping: dict[str, Any] = {}
        duplicates: list[object] = []
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in mapping:
                duplicates.append(key)
            mapping[key] = loader.construct_object(value_node, deep=deep)
        if duplicates:
            mark = node.start_mark
            raise yaml.constructor.ConstructorError(
                None,
                None,
                f"duplicate keys {duplicates} at line {mark.line + 1}",
                mark,
            )
        return mapping

    _UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        _construct_mapping,
    )
    catalog = _load_yaml(CATALOG)
    owners = {gate["owner_workflow"] for gate in catalog["gates"]}
    owners.add(".github/workflows/pr-required.yml")
    for relative in sorted(owners):
        path = ROOT / relative
        parsed = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)  # noqa: S506, bandit:nosec
        assert parsed is not None, relative


def test_docs_governance_anchors_grafana_reports_and_tests() -> None:
    data = _load_yaml(CATALOG)
    docs_gate = next(gate for gate in data["gates"] if gate["id"] == "docs-governance")
    include = docs_gate["paths"]["include"]
    assert "grafana/**" in include
    assert "reports/**" in include
    assert "tests/**" in include


def test_gitleaks_root_configs_are_security_paths() -> None:
    data = _load_yaml(CATALOG)
    security = next(gate for gate in data["gates"] if gate["id"] == "security")
    include = security["paths"]["include"]
    assert ".gitleaks.toml" in include
    assert ".gitleaksignore" in include
    assert ".secrets.baseline" in include


def test_class_pilot_gitleaks_keeps_the_pr_and_off_paths() -> None:
    workflow = _load_yaml(COORDINATOR)
    lane = workflow["jobs"]["class-lane"]
    steps = {step["id"]: step for step in lane["steps"] if "id" in step}
    native = steps["gitleaks"]
    pilot = steps["gitleaks-pilot"]
    assert native["uses"].startswith("gitleaks/gitleaks-action@e0c47f4f")
    assert "github.event_name != 'workflow_dispatch' || !contains(" in native["if"]
    assert "github.event_name == 'workflow_dispatch' && contains(" in pilot["if"]
    assert (
        '["combined", "split"]' in pilot["if"]
        and '["combined", "split"]' in native["if"]
    )
    for step in (native, pilot):
        assert "matrix.shard != 'core'" in step["if"]
        assert "outputs['security'] == 'required'" in step["if"]
        assert step["env"]["GITLEAKS_CONFIG"] == ".gitleaks.toml"
    assert pilot["timeout-minutes"] == 12
    assert '--proto "=https" --proto-redir "=https"' in pilot["run"]
    script = pilot["run"]
    assert script.index("validate_pr\n") < script.index("curl -fsSL")
    assert ".base.sha == $base and .head.sha == $head" in script
    assert "length > 0 and length < 30" in script
    assert 'test "$last" = "$TESTED_HEAD"' in script
    assert "sha256sum --check --status" in script
    assert "detect --redact -v --exit-code=2" in script
    assert "--log-opts=--no-merges --first-parent $first^..$last" in script
    outcomes = next(
        step
        for step in lane["steps"]
        if step["name"] == "Record required step outcomes"
    )
    assert "steps.gitleaks-pilot.outcome || steps.gitleaks.outcome" in outcomes["run"]


def test_class_pilot_is_dispatch_only_and_does_not_supply_pr_context() -> None:
    workflow = _load_yaml(COORDINATOR)
    jobs = workflow["jobs"]
    class_lane = jobs["class-lane"]
    matrix = class_lane["strategy"]["matrix"]["shard"]
    assert "github.event_name == 'workflow_dispatch'" in matrix
    assert "inputs.class-lane-pilot == 'split'" in matrix
    assert '["core","security-duplication"]' in matrix
    assert '["combined"]' in matrix
    assert class_lane["strategy"]["fail-fast"] is False

    gate = jobs["pr-gate-complete"]
    assert "github.event_name == 'workflow_dispatch'" in gate["name"]
    assert "'class-pilot-gate' || 'pr-gate-complete'" in gate["name"]
    assert "class-lane" in gate["needs"]
    split_gate = next(
        s for s in gate["steps"] if s["name"] == "Require both Class pilot receipts"
    )
    assert "inputs.class-lane-pilot == 'split'" in split_gate["if"]
    assert "receipts != expected.keys()" in split_gate["run"]


@pytest.mark.parametrize(
    ("case", "valid"),
    [
        ("exact", True),
        ("missing", False),
        ("duplicate", False),
        ("wrong-sha", False),
        ("wrong-attempt", False),
        ("cancelled", False),
        ("not-applicable", True),
    ],
)
def test_class_pilot_receipt_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, valid: bool
) -> None:
    steps = _load_yaml(COORDINATOR)["jobs"]["pr-gate-complete"]["steps"]
    validator = next(
        s for s in steps if s["name"] == "Require both Class pilot receipts"
    )
    sha = "a" * 40
    values = {
        "CLASS_RESULT": "cancelled" if case == "cancelled" else "success",
        "CORE_REQUIRED": "true",
        "SECURITY_REQUIRED": "true",
        "GITHUB_SHA": sha,
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "3",
        "RUNNER_TEMP": str(tmp_path),
    }
    receipt_root = tmp_path / "class-pilot"
    shards = ["core", "security-duplication"]
    if case == "missing":
        shards.pop()
    if case == "not-applicable":
        shards.clear()
        values.update(
            CLASS_RESULT="skipped", CORE_REQUIRED="false", SECURITY_REQUIRED="false"
        )
    for shard in shards:
        receipt = {
            "shard": shard,
            "tested_sha": "b" * 40 if case == "wrong-sha" and shard == "core" else sha,
            "run_id": "42",
            "run_attempt": "2" if case == "wrong-attempt" else "3",
        }
        shard_dir = receipt_root / f"class-pilot-{shard}-3"
        shard_dir.mkdir(parents=True)
        (shard_dir / f"class-pilot-{shard}.json").write_text(
            json.dumps(receipt), encoding="utf-8"
        )
    if case == "duplicate":
        (receipt_root / "unexpected.json").write_text("{}", encoding="utf-8")
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", validator["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is valid, result.stderr
