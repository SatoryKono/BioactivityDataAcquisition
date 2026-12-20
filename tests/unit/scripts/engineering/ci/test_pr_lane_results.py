"""Unit tests for coordinator job-result mapping."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest
from scripts.engineering.ci.pr_gate import classify_changes, load_catalog
from scripts.engineering.ci.pr_lane_results import (
    NIGHTLY_SHADOW_ARCHIVE_TEST,
    REQUIREMENTS_TRACEABILITY_CATALOG_TEST,
    _iter_import_nodes,
    affected_pytest_targets,
    assert_step_outcomes,
    build_results,
    build_shadow_compare,
    main as lane_main,
)

pytestmark = pytest.mark.unit

HEAD = "a" * 40


def test_pruned_import_scan_matches_full_ast_walk() -> None:
    """Imports in nested statements and non-statement body wrappers stay visible."""
    tree = ast.parse(
        """
import top_level
if typing.TYPE_CHECKING:
    from .relative import name
class Example:
    def method(self):
        with context():
            import nested
        try:
            pass
        except ValueError:
            import on_error
        else:
            import on_success
        finally:
            import on_exit
        try:
            pass
        except* ValueError:
            import on_group_error
        match subject:
            case 1 if predicate():
                import in_case
unrelated = [call(x) for x in items]
"""
    )
    expected = {
        ast.dump(node, include_attributes=True)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
    }
    actual = [
        ast.dump(node, include_attributes=True) for node in _iter_import_nodes(tree)
    ]
    assert len(actual) == len(expected) == 8
    assert set(actual) == expected


@pytest.mark.parametrize("shadow", [False, True])
def test_script_import_cache_is_scoped_to_one_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shadow: bool
) -> None:
    """Overlapping script scans reuse parses but fresh calls see source edits."""
    from scripts.engineering.ci import pr_lane_results as lane

    test_dir = tmp_path / "tests/unit/scripts"
    test_dir.mkdir(parents=True)
    shared = test_dir / "test_shared.py"
    replacement = test_dir / "test_replacement.py"
    shared.write_text("from scripts import alpha, beta\n", encoding="utf-8")
    replacement.write_text("value = 1\n", encoding="utf-8")
    paths = ["scripts/alpha.py", "scripts/beta.py"]

    calls: list[Path] = []
    original = lane._read_import_nodes

    def counted(path: Path) -> tuple[ast.Import | ast.ImportFrom, ...]:
        calls.append(path)
        return original(path)

    monkeypatch.setattr(lane, "_read_import_nodes", counted)

    def select() -> list[str]:
        if shadow:
            return list(build_shadow_compare(paths, repo_root=tmp_path)["selected"])
        return affected_pytest_targets(paths, repo_root=tmp_path)

    assert select() == ["tests/unit/scripts/test_shared.py"]
    assert sorted(calls) == [replacement, shared]

    calls.clear()
    shared.write_text("value = 1\n", encoding="utf-8")
    replacement.write_text("from scripts import alpha, beta\n", encoding="utf-8")

    assert select() == ["tests/unit/scripts/test_replacement.py"]
    assert sorted(calls) == [replacement, shared]


def test_not_applicable_gate_does_not_inherit_job_success() -> None:
    """Keep a nonapplicable gate skipped even when its owner job succeeds."""
    results = build_results(
        {
            "docs-governance": {
                "decision": "not_applicable",
                "reason": "no_path_match",
            }
        },
        {"fast-governance": "success"},
        head_sha=HEAD,
    )

    assert results["docs-governance"] == {
        "required": "skipped",
        "not_applicable": "success",
        "na_head_sha": HEAD,
        "na_reason": "no_path_match",
    }


def test_required_gate_is_red_when_owner_job_is_skipped() -> None:
    """Keep required evidence missing when the owning CI job is skipped."""
    results = build_results(
        {"tests": {"decision": "required", "reason": "path_match"}},
        {"class-lane": "skipped"},
        head_sha=HEAD,
    )

    assert results["tests"]["required"] == "skipped"
    assert results["tests"]["not_applicable"] == "skipped"


def test_required_gate_passes_only_when_owner_job_succeeds() -> None:
    """Map a successful owner job to a successful required gate."""
    results = build_results(
        {"lint-arch": {"decision": "required", "reason": "path_match"}},
        {"class-lane": "success"},
        head_sha=HEAD,
    )

    assert results["lint-arch"]["required"] == "success"


def test_cancelled_job_is_failure() -> None:
    """Treat a cancelled owner job as failure for its required gate."""
    results = build_results(
        {"security": {"decision": "required", "reason": "path_match"}},
        {"class-lane": "cancelled"},
        head_sha=HEAD,
    )

    assert results["security"]["required"] == "failure"


def test_assert_steps_ignores_not_applicable_gates() -> None:
    """Allow missing step evidence for gates classified as nonapplicable."""
    failures = assert_step_outcomes(
        {"docker": {"decision": "not_applicable", "reason": "no_path_match"}},
        {},
        owner="class-lane",
    )

    assert failures == []


def test_docs_governance_requires_docs_lane_jobs() -> None:
    """A selected docs-governance gate fails when an owner job outcome is skipped."""
    failures = assert_step_outcomes(
        {"docs-governance": {"decision": "required", "reason": "path_match"}},
        {
            "docs-governance": "success",
            "validate-mkdocs": "success",
            "check-diagram-drift": "skipped",
        },
        owner="docs-lane",
    )

    assert failures == ["docs-governance:check-diagram-drift=skipped"]


def test_assert_steps_fails_when_required_step_is_skipped() -> None:
    """Report a skipped required type-checking step as a failure."""
    failures = assert_step_outcomes(
        {"type-checking": {"decision": "required", "reason": "path_match"}},
        {
            "mypy": "skipped",
            "newtype-protocol": "success",
            "any-usage": "success",
        },
        owner="class-lane",
    )

    assert failures == ["type-checking:mypy=skipped"]


def test_assert_steps_fails_on_unrelated_step_failure() -> None:
    """Report failed job steps even when all required gate steps pass."""
    failures = assert_step_outcomes(
        {"type-checking": {"decision": "required", "reason": "path_match"}},
        {
            "mypy": "success",
            "newtype-protocol": "success",
            "any-usage": "success",
            "checkout": "failure",
        },
        owner="class-lane",
    )

    assert "step:checkout=failure" in failures


def test_empty_diff_selects_full_python_suite() -> None:
    """An empty diff still has a required tests gate, so run the whole suite."""
    repo_root = Path(__file__).resolve().parents[5]
    assert affected_pytest_targets([], repo_root=repo_root) == ["tests"]
    assert affected_pytest_targets(["   "], repo_root=repo_root) == ["tests"]


def test_empty_diff_fails_closed_when_suite_root_is_missing(tmp_path: Path) -> None:
    """A missing tests tree cannot satisfy the empty-diff tests gate."""
    with pytest.raises(ValueError, match="Missing mandatory mapped test targets"):
        affected_pytest_targets([], repo_root=tmp_path)


def test_empty_diff_cli_prints_full_suite(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lane command must emit the full suite when git reports no paths."""
    from scripts.engineering.ci import pr_lane_results as lane

    def _empty_diff(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["git"], returncode=0, stdout="")

    monkeypatch.setattr(lane.subprocess, "run", _empty_diff)
    repo_root = Path(__file__).resolve().parents[5]
    assert (
        lane_main(
            [
                "affected-tests",
                "--repo-root",
                str(repo_root),
                "--base-sha",
                HEAD,
                "--head-sha",
                HEAD,
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == ["tests"]


def test_shadow_compare_records_selection_without_activation(tmp_path: Path) -> None:
    """Shadow mode records a narrow selection and does not mark it activated."""
    unit_domain = tmp_path / "tests" / "unit" / "domain"
    unit_domain.mkdir(parents=True)
    (unit_domain / "test_sample.py").write_text(
        "def test_sample():\n    assert True\n",
        encoding="utf-8",
    )

    report = build_shadow_compare(
        ["tests/unit/domain/test_sample.py"],
        repo_root=tmp_path,
    )

    assert report == {
        "activation": "not_applied",
        "covers_full_suite": False,
        "full_suite_root": "tests",
        "mode": "shadow",
        "selected": ["tests/unit/domain/test_sample.py"],
        "selected_count": 1,
    }


def test_shadow_compare_routes_monitoring_guide() -> None:
    """Monitoring guide edits keep the published-port and docs inventory route."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "docs/05-operations/01-monitoring-guide.md",
            "scripts/ops/observability/check_published_observability_endpoints.py",
            "tests/unit/scripts/ops/observability/test_check_published_observability_endpoints.py",
        ],
        repo_root=repo_root,
    )

    for target in (
        "tests/integration/test_grafana_dashboard_links.py",
        "tests/unit/scripts/ops/observability/test_check_published_observability_endpoints.py",
        "tests/architecture/test_documentation_cleanup_inventory.py",
    ):
        assert target in report["selected"]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_inc05_control_plane_and_scenes_parity() -> None:
    """INC-05 control-plane rules and scenes-parity reports keep fail-closed routes."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "grafana/prometheus-rules/bioetl_control_plane_current_status.yml",
            "grafana/prometheus-rules/tests/inc05_partial_telemetry.test.yml",
            "reports/observability/scenes-parity-ledger.json",
        ],
        repo_root=repo_root,
    )

    for target in (
        "tests/integration/test_prometheus_rules_config.py",
        "tests/integration/test_prometheus_rules_inc05_partial_telemetry.py",
        "tests/architecture/test_dashboard_scenes_contract.py",
        "tests/unit/scripts/qa/test_report_dashboard_scenes_parity.py",
    ):
        assert target in report["selected"]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_domain_layer_doc() -> None:
    """Domain layer doc edits keep a fail-closed impact route."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["docs/02-architecture/01-domain-layer.md"],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_sync.py",
        "tests/architecture/test_domain_io_taint_inventory.py",
    ]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_selected_run_status_doc() -> None:
    """Selected-run-status reference stays on its HTTP contract owners."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["docs/04-reference/selected-run-status.md"],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_sync.py",
        "tests/unit/interfaces/http/test_selected_run_status.py",
        "tests/unit/interfaces/http/test_selected_run_status_cache.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "docs/00-project/ai/agents/guides/MEMORY_USAGE.md",
        "docs/00-project/ai/agents/guides/MUSE.md",
    ],
)
def test_shadow_compare_routes_mcp_runtime_guides(path: str) -> None:
    """Runtime guide edits retain explicit MCP contract owners in shadow mode."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare([path], repo_root=repo_root)

    assert report["selected"] == [
        "tests/unit/repo_backed/scripts/ai/mcp/test_agent_audit_regressions.py",
        "tests/unit/repo_backed/scripts/ai/mcp/test_repo_env_loaders.py",
        "tests/unit/scripts/test_setup_copilot_codex_mcp.py",
    ]
    assert report["covers_full_suite"] is False
    assert report["activation"] == "not_applied"


def test_shadow_compare_rejects_unmapped_runtime_guide() -> None:
    """Known guide routes do not waive the fail-closed policy for other docs."""
    repo_root = Path(__file__).resolve().parents[5]

    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["docs/00-project/ai/agents/guides/UNMAPPED.md"],
            repo_root=repo_root,
        )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            ".github/actions/setup-mermaid/action.yml",
            [
                "tests/architecture/test_diagram_regression_workflow.py",
                "tests/architecture/test_github_actions_runtime_policy.py",
                "tests/architecture/test_residual_osv_9853.py",
            ],
        ),
        (
            ".github/actions/setup-mermaid/package.json",
            [
                "tests/architecture/test_github_actions_runtime_policy.py",
                "tests/architecture/test_residual_osv_9853.py",
            ],
        ),
        (
            ".github/actions/setup-mermaid/package-lock.json",
            [
                "tests/architecture/test_github_actions_runtime_policy.py",
                "tests/architecture/test_residual_osv_9853.py",
            ],
        ),
        (
            ".github/workflows/labeler.yml",
            ["tests/architecture/test_github_actions_runtime_policy.py"],
        ),
        (
            ".github/labeler.yml",
            ["tests/architecture/test_github_actions_runtime_policy.py"],
        ),
        *[
            (
                f".github/ISSUE_TEMPLATE/{name}.yml",
                ["tests/architecture/test_github_governance_review.py"],
            )
            for name in (
                "bug_report",
                "feature_request",
                "retention_sensitive_cleanup",
                "config",
            )
        ],
        (
            "reports/governance/github-labels-20261216.csv",
            ["tests/architecture/test_github_governance_review.py"],
        ),
        (
            "reports/governance/github-settings-readback-20261216.json",
            ["tests/architecture/test_github_governance_review.py"],
        ),
        (
            "configs/quality/github_governance_policy.json",
            ["tests/architecture/test_github_governance_review.py"],
        ),
        (
            "docs/00-project/governance/github-label-taxonomy.md",
            [
                "tests/architecture/test_documentation_sync.py",
                "tests/architecture/test_github_governance_review.py",
            ],
        ),
    ],
)
def test_shadow_compare_routes_github_governance_changes(
    path: str, expected: list[str]
) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=repo_root)

    assert report["selected"] == expected


@pytest.mark.parametrize(
    "skill",
    [
        "source-command-post-change",
        "source-command-pre-commit",
        "source-command-qodo-sync",
        "source-command-review",
        "another-skill",
    ],
)
def test_agent_skill_entry_points_route_to_scoped_checks(skill: str) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    catalog = load_catalog(repo_root / "configs/quality/github_required_checks.yaml")
    path = f".agents/skills/{skill}/SKILL.md"
    matrix = classify_changes(catalog, [path], head_sha=HEAD)

    assert matrix["unclassified_files"] == []
    assert matrix["decisions"]["tests"]["decision"] == "required"
    assert matrix["decisions"]["docs-governance"]["decision"] == "required"
    assert matrix["decisions"]["docker"]["decision"] == "not_applicable"
    report = build_shadow_compare([path], repo_root=repo_root)

    assert report["selected"] == [
        "tests/architecture/test_cursor_skill_sync_safety.py",
        "tests/architecture/test_gitignore_secret_and_agents_policy.py",
        "tests/architecture/test_tech_debt_issues_5847_5852_closeout.py",
    ]


@pytest.mark.parametrize(
    "path",
    [".agents/skills/example/README.md", ".agents/skills/example/nested/SKILL.md"],
)
def test_other_agent_skill_paths_still_fail_closed(path: str) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    catalog = load_catalog(repo_root / "configs/quality/github_required_checks.yaml")

    matrix = classify_changes(catalog, [path], head_sha=HEAD)

    assert matrix["unclassified_files"] == [path]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([path], repo_root=repo_root)


def test_shadow_compare_routes_billing_pr_non_code_changes() -> None:
    """Billing documentation and its manifest have explicit test routes."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "CHANGELOG.md",
            "docs/02-architecture/finances-github-billing.md",
            "reports/engineering/finances/billing_manifest.json",
        ],
        repo_root=repo_root,
    )

    assert "tests/architecture/test_docs_version_sync.py" in report["selected"]
    assert "tests/architecture/test_documentation_sync.py" in report["selected"]
    assert "tests/unit/scripts/test_github_billing.py" in report["selected"]


def test_shadow_compare_routes_epoch2208_variant_b_evidence() -> None:
    """Variant B evidence selects the cleanup-inventory contract."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "reports/epoch2208/b/12371_b_handoff.md",
            "reports/epoch2208/b/architecture_collection.txt",
        ],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_cleanup_inventory.py"
    ]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_12375_a_evidence() -> None:
    """Issue 12375 A evidence selects the cleanup-inventory contract."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "reports/engineering/12375-a/consumers.md",
            "reports/engineering/12375-a/handoff.md",
            "reports/engineering/12375-a/profile_summary.md",
        ],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_cleanup_inventory.py"
    ]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_12380_acceptance_report() -> None:
    """Issue 12380 acceptance markdown is a docs/report artifact, not code."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["reports/engineering/12380_acceptance_report.md"],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_cleanup_inventory.py"
    ]
    assert report["covers_full_suite"] is False


def test_shadow_compare_routes_12553_runtime_acceptance_report() -> None:
    """Issue 12553 acceptance markdown selects the cleanup-inventory contract."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["reports/12553_runtime_acceptance_report.md"],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/architecture/test_documentation_cleanup_inventory.py"
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    (
        "reports/audit/hygiene-passport.md",
        "reports/audit/pack-v2.1/P02-ddd-domain.md",
        "reports/audit/pack-v2.1/P02-invariant-runs.log",
        "reports/audit/pack-v2.1/domain-pylint-duplicate-code-scan.log",
        "reports/audit/pack-v2.1/domain-vulture-dead-code-scan.log",
        "reports/audit/pack-v2.1/P05-interfaces-contracts.md",
    ),
)
def test_shadow_compare_routes_pack_v21_stage_audit_reports(path: str) -> None:
    """pack-v2.1 stage handoffs stay on the cleanup-inventory contract."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare([path], repo_root=repo_root)

    assert report["selected"] == [
        "tests/architecture/test_documentation_cleanup_inventory.py"
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize("path", [".gitleaksignore", ".gitleaks.toml"])
def test_shadow_compare_routes_secret_scanner_policy(path: str) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=repo_root)
    expected = ["tests/architecture/test_secret_shape_and_operator_guide_contracts.py"]
    if path == ".gitleaks.toml":
        expected.append(
            "tests/unit/scripts/engineering/qa/test_runtime_acceptance_12553.py"
        )
    assert report["selected"] == expected
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    (
        "configs/composites/activity.yaml",
        "configs/composites/target.yaml",
        "configs/composites/field_groups/shared_policy.yaml",
    ),
)
def test_shadow_compare_routes_composite_configs(path: str) -> None:
    """Every composite YAML selects the schema test that loads the family."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=repo_root)
    assert (
        "tests/unit/infrastructure/schemas/test_composite_config_schema.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    "path",
    (
        "configs/entities/chembl/activity.yaml",
        "configs/entities/chembl/target.yaml",
        "configs/entities/pubchem/compound.yaml",
    ),
)
def test_shadow_compare_routes_entity_configs(path: str) -> None:
    """Every entity YAML selects fail-closed pipeline load + filter schema tests."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=repo_root)
    assert "tests/architecture/test_config_strict_keys.py" in report["selected"]
    assert (
        "tests/unit/infrastructure/schemas/test_filter_config.py" in report["selected"]
    )


def test_shadow_compare_routes_proof_evidence_contract() -> None:
    repo_root = Path(__file__).resolve().parents[5]
    for path in (
        "docs/04-reference/contracts/proof-or-stop-evidence.md",
        "reports/quality/proof-or-stop/ai-runtime-46427947647-1/bundle.json",
        "reports/quality/proof-or-stop/ai-runtime-46427947647-1/plan.json",
        "reports/quality/proof-or-stop/ai-runtime-46427947647-1/verification.json",
        "reports/quality/proof-or-stop/rf005-13498/acceptance.json",
    ):
        report = build_shadow_compare([path], repo_root=repo_root)
        selected = report["selected"]
        assert "tests/architecture/test_proof_or_stop_contract.py" in selected, path
        assert "tests/unit/scripts/engineering/qa/test_proof_or_stop.py" in selected, (
            path
        )
        assert (
            "tests/architecture/test_documentation_cleanup_inventory.py" in selected
        ), path


def test_shadow_compare_routes_run_report_contracts_and_docs() -> None:
    """Run-report contracts, goldens, and operator docs select contract tests."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "configs/contracts/reports/run_evidence_location.v1.json",
            "tests/fixtures/reports/run_evidence_location_golden.json",
            "docs/04-reference/reports/run-reports.md",
        ],
        repo_root=repo_root,
    )
    assert report["covers_full_suite"] is False
    assert "tests/unit/domain/run_reports/test_contracts.py" in report["selected"]
    assert (
        "tests/unit/domain/control_plane/test_run_evidence_location.py"
        in report["selected"]
    )
    assert "tests/architecture/test_documentation_sync.py" in report["selected"]


def test_shadow_compare_routes_published_pipeline_schemas() -> None:
    """Published pipeline JSON schemas select the tests that read them."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "configs/_schema/composite.json",
            "configs/_schema/pipeline.json",
        ],
        repo_root=repo_root,
    )
    assert (
        "tests/architecture/test_config_schema_migration_status.py"
        in report["selected"]
    )
    assert (
        "tests/integration/config/test_validate_pipeline_configs.py"
        in report["selected"]
    )
    assert (
        "tests/unit/repo_backed/infrastructure/config/test_composite_sort_by_closure.py"
        in report["selected"]
    )


def test_shadow_compare_routes_published_dq_schema() -> None:
    """The published DQ JSON schema selects the tests that read it."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["configs/_schema/dq.json"],
        repo_root=repo_root,
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/test_config_schema_migration_status.py",
        "tests/unit/infrastructure/schemas/test_dq_config.py",
    ]


def test_shadow_compare_routes_docker_and_remote_main_report() -> None:
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            ".github/workflows/docker.yml",
            ".github/workflows/docker-publish.yml",
            "reports/quality/architecture-debt-remote-main-baseline.md",
        ],
        repo_root=repo_root,
    )
    assert "tests/architecture/test_docker_runtime_contracts.py" in report["selected"]
    assert (
        "tests/architecture/test_github_actions_runtime_policy.py" in report["selected"]
    )
    assert (
        "tests/unit/scripts/qa/test_report_architecture_debt_remote_main_baseline.py"
        in report["selected"]
    )


@pytest.mark.parametrize("workflow", ["codeql.yml", "tests.yml", "release.yml"])
def test_shadow_compare_routes_reviewed_workflow_contracts(workflow: str) -> None:
    """Reviewed workflows select the validator that scans their action refs."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [f".github/workflows/{workflow}"], repo_root=repo_root
    )
    assert report["selected"] == [
        "tests/architecture/test_github_actions_runtime_policy.py"
    ]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            [".github/workflows/unreviewed-new-workflow.yml"], repo_root=repo_root
        )


@pytest.mark.parametrize("manifest", ["package.json", "package-lock.json"])
def test_shadow_compare_routes_gemini_toolchain(manifest: str) -> None:
    """Each toolchain manifest independently selects the integrity contract."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [f"scripts/ai/gemini/npm-tooling/{manifest}"], repo_root=repo_root
    )
    assert report["selected"] == ["tests/architecture/test_gemini_cli_bootstrap.py"]


@pytest.mark.parametrize(
    "changed",
    [
        "grafana/plugins/bioetl-compactchrome-app/module.js",
        "grafana/plugins/bioetl-compactchrome-app/plugin.json",
        "grafana/provisioning/plugins/bioetl-compactchrome.yaml",
    ],
)
def test_compact_dashboard_paths_select_browser_and_provisioning_tests(
    changed: str,
) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    tests = {
        "tests/integration/test_grafana_compact_chrome.py",
        "tests/integration/test_grafana_datasource_provisioning.py",
    }
    assert tests <= set(affected_pytest_targets([changed], repo_root=repo_root))
    assert tests <= set(
        build_shadow_compare([changed], repo_root=repo_root)["selected"]
    )


def test_shadow_compare_routes_grafana_npm_projects() -> None:
    """Grafana package updates select their project governance tests."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "grafana/tooling/router-v7-bridge/package-lock.json",
            "grafana/plugins/bioetl-scenes-app/package.json",
            "grafana/plugins/bioetl-selectorshell-panel/package-lock.json",
            "grafana/plugins/eslint-shared-config.mjs",
        ],
        repo_root=repo_root,
    )

    assert set(report["selected"]) == {
        "tests/architecture/test_braces_backport.py",
        "tests/architecture/test_circleci_migration_contract.py",
        "tests/architecture/test_dashboard_scenes_contract.py",
        "tests/architecture/test_picomatch_backport.py",
        "tests/architecture/test_residual_osv_9853.py",
    }


def test_shadow_compare_routes_grafana_dashboard_configuration_guide() -> None:
    """R1-12 guide stays mapped for Class lane shadow compare."""
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/03-guides/grafana-dashboard-configuration.md"],
        repo_root=repo_root,
    )
    assert set(report["selected"]) == {
        "tests/architecture/test_documentation_sync.py",
        "tests/integration/test_grafana_selector_contract.py",
        "tests/integration/test_grafana_variable_reference.py",
    }


def test_shadow_compare_routes_grafana_prometheus_only_dashboards() -> None:
    """Prometheus-only mirrors keep shipped owners and add the provisioning test."""
    repo_root = Path(__file__).resolve().parents[5]
    shipped = build_shadow_compare(
        ["grafana/dashboards/bioetl-control-plane-v1.json"],
        repo_root=repo_root,
    )
    prometheus_only = build_shadow_compare(
        ["grafana/dashboards-prometheus-only/bioetl-control-plane-v1.json"],
        repo_root=repo_root,
    )
    provisioning = "tests/integration/test_grafana_dashboard_provisioning.py"
    assert provisioning not in shipped["selected"]
    without_provisioning = [
        item for item in prometheus_only["selected"] if item != provisioning
    ]
    assert without_provisioning == shipped["selected"]
    assert prometheus_only["selected"].count(provisioning) == 1


def test_shadow_compare_routes_monitoring_and_docker_security_docs() -> None:
    """Monitoring configuration and its security runbook select owner tests."""
    repo_root = Path(__file__).resolve().parents[5]
    for changed_file in (
        "docker-compose.monitoring.yml",
        "docs/05-operations/runbooks/docker-security-baseline.md",
    ):
        route = build_shadow_compare([changed_file], repo_root=repo_root)
        assert (
            "tests/architecture/test_docker_runtime_contracts.py" in route["selected"]
        )

    report = build_shadow_compare(
        [
            "docker-compose.monitoring.yml",
            "docs/05-operations/runbooks/docker-security-baseline.md",
        ],
        repo_root=repo_root,
    )

    assert set(report["selected"]) == {
        "tests/architecture/test_docker_runtime_contracts.py",
        "tests/integration/test_grafana_datasource_provisioning.py",
        "tests/integration/test_dashboard_operator_readability.py",
        "tests/integration/test_prometheus_rules_config_status.py",
        "tests/architecture/test_documentation_cleanup_inventory.py",
    }


def test_n1_evidence_paths_have_shadow_compare_routes() -> None:
    """Nightly, docs, and the gap archive must not fail closed as unmapped."""
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            ".github/workflows/nightly.yml",
            "CHANGELOG.md",
            "configs/quality/scripts_lifecycle_registry.json",
            "docs/04-reference/github-actions-workflows.md",
            "docs/05-operations/ci-workflow-map.md",
            "docs/05-operations/runbooks/generated-artifact-drift-workflow.md",
            "docs/reports/audit/N1_SHADOW_STATUS.md",
            "reports/governance/n1-shadow-window/ledger.json",
            "reports/governance/n1-shadow-window-status.md",
            "reports/quality/flaky-test-burndown-review.json",
            "reports/quality/test-governance-current.json",
        ],
        repo_root=root,
    )
    assert report["activation"] == "not_applied"
    assert report["selected_count"] >= 1
    assert NIGHTLY_SHADOW_ARCHIVE_TEST in report["selected"]


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/type-checking.yml",
        ".github/workflows/type-checking-cold.yml",
        "scripts/engineering/dev/run_mypy.sh",
        "scripts/engineering/dev/run_mypy.ps1",
        "scripts/engineering/dev/zed_mypy.py",
        "configs/quality/github_required_checks.yaml",
    ],
)
def test_shadow_compare_routes_strict_mypy_scope_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    expected = ["tests/architecture/test_mypy_target_contract.py"]
    if path in {
        ".github/workflows/type-checking.yml",
        ".github/workflows/type-checking-cold.yml",
    }:
        expected.insert(0, "tests/architecture/test_github_actions_runtime_policy.py")
    if path == "scripts/engineering/dev/zed_mypy.py":
        expected.extend(["tests/unit/scripts", "tests/unit/repo_backed/scripts"])
    assert report["selected"] == expected


@pytest.mark.parametrize(
    "name", ["SUMMARY.md", "chembl_data.json", "uniprot_headers.txt"]
)
def test_shadow_compare_routes_provider_parity_evidence(name: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([f"reports/evidence/12461/{name}"], repo_root=root)
    assert report["selected"] == [
        "tests/architecture/test_provider_contract_interoperability_governance.py",
        "tests/contract/test_provider_contract_snapshot_registry.py",
    ]


def test_shadow_compare_routes_qm07_report_to_isolation_contracts() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/engineering/qm_07_report.md"], repo_root=root
    )
    assert set(report["selected"]) == {
        "tests/architecture/qm_07/test_qm07_cold_imports_isolated.py",
        "tests/architecture/qm_07/test_gate_evaluators.py",
        "tests/architecture/qm_07/test_distribution_isolation.py",
        "tests/architecture/qm_07/test_qm07_cold_imports.py",
    }


@pytest.mark.parametrize(
    "path",
    (
        "docs/00-project/RULES.md",
        "docs/05-operations/runbooks/stale-lock.md",
    ),
)
def test_shadow_compare_routes_incident_operator_docs(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    expected = {"tests/unit/grafana/test_incident_runbook_alert_semantics.py"}
    if path == "docs/00-project/RULES.md":
        expected.add("tests/integration/test_prometheus_rules_config_status.py")
    assert set(report["selected"]) == expected


def test_shadow_compare_routes_run_manifest_inspection_runbook() -> None:
    """RF-008 runbook edits must map to verify_report_bind + deployed replay tests."""
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/05-operations/runbooks/run-manifest-inspection.md"],
        repo_root=root,
    )
    assert report["selected"] == [
        "tests/unit/scripts/ops/docker/test_verify_report_bind.py",
        "tests/integration/test_deployed_replay_readiness.py",
    ]


@pytest.mark.parametrize(
    "path",
    (
        "reports/audit-runs/20261026-p17-003-external-callers.md",
        "reports/audit-runs/20261026-p17-003-external-callers/evidence.json",
    ),
)
def test_shadow_compare_routes_p17_003_external_caller_report(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/unit/scripts/ci/test_check_reusable_workflow_pins.py",
        "tests/architecture/test_github_actions_runtime_policy.py",
    ]


def test_shadow_compare_routes_issue_12485_evidence_paths() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "reports/evidence/12485/criterion_to_evidence.md",
            "reports/ledger12457_handoff.json",
        ],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/test_config_topology_docs_drift.py",
        "tests/unit/application/composite/checkpoint/test_checkpoint_runtime.py",
        "tests/unit/domain/control_plane/test_run_ledger_replay.py",
    ]
    with pytest.raises(
        ValueError,
        match=r"unmapped paths: reports/evidence/12485/unmapped-evidence.md",
    ):
        build_shadow_compare(
            ["reports/evidence/12485/unmapped-evidence.md"], repo_root=root
        )


def test_shadow_compare_routes_low_coverage_revalidation_junit() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/quality/low-coverage-6045-revalidation.xml"],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/unit/scripts/qa/test_refresh_governance_artifacts.py"
    ]


def test_shadow_compare_routes_test_health_summary_to_freshness_owners() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/reports/evidence/project-test-health/SUMMARY.md"], repo_root=root
    )
    assert report["covers_full_suite"] is False
    assert set(report["selected"]) == {
        "tests/architecture/test_governance_freshness_protocol.py",
        "tests/architecture/test_runtime_agent_docs_drift.py",
        "tests/unit/scripts/docs/test_check_drift_evidence_age.py",
    }
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["docs/reports/evidence/project-test-health/unowned.md"], repo_root=root
        )


def test_shadow_compare_routes_security_suppression_registry() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["configs/quality/security_suppression_registry.yaml"],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/test_security_suppression_registry.py",
    ]


def test_shadow_compare_routes_app002_port_map_to_port_contracts() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/engineering/app-002-port-map/report.md"], repo_root=root
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/test_port_contracts.py",
        "tests/architecture/test_application_services_cross_subdomain_imports.py",
        "tests/unit/application/ports/test_application_ports_no_factory_aliases.py",
    ]


@pytest.mark.parametrize(
    "path",
    (
        "reports/app-001-audit.md",
        "reports/audit/AUDIT-20261022-APP-001-Cancellation.md",
    ),
)
def test_shadow_compare_routes_app001_audit_to_cancellation_contracts(
    path: str,
) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["covers_full_suite"] is False
    assert set(report["selected"]) == {
        "tests/unit/application/core/test_batch_execution_lifecycle.py",
        "tests/unit/application/core/test_derived_scan_budget.py",
        "tests/unit/application/core/test_pipeline_services.py",
        "tests/unit/application/core/test_health_aggregator.py",
        "tests/unit/application/core/test_heartbeat.py",
        "tests/unit/application/core/test_lock_release_callback_contract.py",
        "tests/unit/application/core/test_runner.py",
        "tests/unit/application/services/test_pipeline_runner_service.py",
        "tests/unit/application/services/run_reports/test_composite_report.py",
    }


def test_shadow_compare_routes_silver_filter_inventory_baseline() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "docs/filters/inventory-baseline.csv",
            "docs/filters/inventory-baseline.json",
            "docs/filters/inventory-baseline.md",
        ],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/test_silver_filter_boundary_inventory.py"
    ]


def test_shadow_compare_routes_root_vulture_whitelist_and_allowlist() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [".github/root-allowlist.txt", ".vulture_whitelist.py"],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert set(report["selected"]) == {
        "tests/architecture/test_layer_dependencies.py",
        "tests/architecture/test_root_hygiene_review_registry.py",
        "tests/architecture/test_tech_debt_issues_5847_5852_closeout.py",
    }


def test_shadow_compare_routes_5847_closeout_artifacts_and_guide() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [
            "docs/00-project/governance/root-local-clutter-cleanup.md",
            "reports/quality/tech-debt-issues-5847-5852-closeout.json",
        ],
        repo_root=root,
    )
    assert report["covers_full_suite"] is False
    assert set(report["selected"]) == {
        "tests/architecture/test_documentation_cleanup_inventory.py",
        "tests/architecture/test_tech_debt_issues_5847_5852_closeout.py",
    }


def test_shadow_compare_routes_sec003_audit_to_metadata_parser() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["reports/engineering/SEC-003_audit_report.md"], repo_root=root
    )
    assert report["selected"] == [
        "tests/unit/domain/services/test_composite_metadata_helpers.py"
    ]


def test_shadow_compare_routes_quality_and_runtime_documentation() -> None:
    """Debt and runtime documentation changes retain governing tests."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "configs/quality/debt_scorecard.yaml",
            "docs/02-architecture/current-state-inventory.md",
            "docs/04-reference/environment-variables.md",
        ],
        repo_root=repo_root,
    )

    assert "tests/architecture/test_quality_debt_scorecard.py" in report["selected"]
    assert "tests/architecture/test_docker_runtime_contracts.py" in report["selected"]


def test_shadow_compare_routes_current_policy_and_test_health_evidence() -> None:
    repo_root = Path(__file__).resolve().parents[5]
    changed_paths = [
        "configs/quality/layered_suffix_policy.yaml",
        "configs/quality/source_test_owner_inventory.yaml",
        "docs/reports/evidence/project-test-health/SUMMARY.md",
        "docs/reports/evidence/project-test-health/metadata.yaml",
        "docs/reports/evidence/project-test-health/shard_registry.yaml",
    ]

    for path in changed_paths:
        report = build_shadow_compare([path], repo_root=repo_root)
        assert report["selected_count"] > 0


def test_shadow_compare_routes_lineage_crash_evidence() -> None:
    """Lineage crash reports select the test that produced the evidence."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["reports/audit-runs/12106-s6/evidence/evidence.md"],
        repo_root=repo_root,
    )

    assert report["selected"] == [
        "tests/integration/infrastructure/durability/test_crash_lineage.py"
    ]


def test_shadow_compare_routes_quality_module_move() -> None:
    """Both sides of the quality-module move keep governing test coverage."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        [
            "src/bioetl/infrastructure/quality/scoring.py",
            "scripts/engineering/quality/scoring.py",
        ],
        repo_root=repo_root,
    )

    assert (
        "tests/architecture/test_architecture_quality_scorecard.py"
        in report["selected"]
    )


def test_shadow_compare_keeps_package_discovery_contract_narrow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty dependency diff keeps discovery narrow without host package I/O."""
    repo_root = Path(__file__).resolve().parents[5]

    def unexpected_dependency_scan(*args, **kwargs):
        pytest.fail("Empty dependency changes must not inspect installed distributions")

    monkeypatch.setattr(
        "scripts.engineering.ci.pr_lane_results.dependency_consumers",
        unexpected_dependency_scan,
    )

    report = build_shadow_compare(
        ["pyproject.toml"],
        repo_root=repo_root,
        changed_python_dependencies=set(),
    )

    assert report["covers_full_suite"] is False
    assert report["selected"] == [
        "tests/architecture/qm_07/test_distribution_isolation.py"
    ]


@pytest.mark.parametrize(
    "path",
    [
        "docs/04-reference/pipelines/chembl/03-molecule-spec.md",
        "tests/snapshots/pipeline_configs.json",
    ],
)
def test_shadow_compare_routes_molecule_eligibility_contract(path: str) -> None:
    """Config eligibility documentation and snapshots retain their drift gate."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert "tests/architecture/test_config_golden_master.py" in selection["selected"]
    if path.endswith("03-molecule-spec.md"):
        assert (
            "tests/unit/infrastructure/config/test_filter_config_loader.py"
            in selection["selected"]
        )
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        (
            "docs/04-reference/contracts/gold/chembl_target_v3.6.json",
            "tests/contract/test_target_effective_enzyme_subclass.py",
        ),
        (
            "docs/04-reference/contracts/gold/composite_target_v1.6.json",
            "tests/contract/test_target_effective_enzyme_subclass.py",
        ),
        (
            "src/bioetl/infrastructure/adapters/iuphar/reviewed_enzyme_sources.py",
            "tests/unit/iuphar_target_class/test_reviewed_enzyme_evidence.py",
        ),
        (
            "src/iuphar_target_class/reviewed_enzyme_evidence.py",
            "tests/unit/iuphar_target_class/test_reviewed_enzyme_evidence.py",
        ),
    ],
)
def test_shadow_compare_routes_effective_enzyme_subclasses(
    path: str, owner: str
) -> None:
    """Route each versioned export and reviewed evidence to focused tests."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert owner in selection["selected"]
    assert (
        "tests/integration/composite/test_target_ec_axis_readback.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "data/iuphar_target_class/rf001/baseline_manifest.json",
        "data/iuphar_target_class/rf001/baseline_manifest.sha256.json",
        "docs/04-reference/pipelines/chembl/04-target-spec.md",
        "docs/04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md",
        "src/iuphar_target_class/semantics.py",
    ],
)
def test_shadow_compare_routes_rf001_semantics_contract(path: str) -> None:
    """RF-001 semantics surfaces keep an explicit Class-lane shadow route."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert (
        "tests/unit/iuphar_target_class/test_semantics_rf001.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "data/iuphar_target_class/rf002/matching_policy.json",
        "data/iuphar_target_class/rf002/matching_policy.sha256.json",
        "docs/04-reference/pipelines/chembl/17-iuphar-uniprot-identifier-roles.md",
        "src/iuphar_target_class/identifier_roles.py",
    ],
)
def test_shadow_compare_routes_rf002_identifier_roles_contract(path: str) -> None:
    """RF-002 UniProt role surfaces keep an explicit Class-lane shadow route."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert (
        "tests/unit/iuphar_target_class/test_identifier_roles_rf002.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "data/iuphar_target_class/rf005/coverage_matrix.json",
        "data/iuphar_target_class/rf005/coverage_matrix.sha256.json",
    ],
)
def test_shadow_compare_routes_rf005_coverage_matrix(path: str) -> None:
    """RF-005 coverage matrix pins keep an explicit Class-lane shadow route."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert "tests/unit/iuphar_target_class/test_hierarchy.py" in selection["selected"]
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/target-gold-v13/rf005a-control-set.json",
        "reports/evidence/target-gold-v13/rf005a-proposals-22.csv",
        "reports/evidence/target-gold-v13/rf005a-review.csv",
        "reports/evidence/target-gold-v13/rf005a-review.json",
        "reports/evidence/target-gold-v13/rf005a-subclass-losses.csv",
    ],
)
def test_shadow_compare_routes_rf005a_gold_v13_evidence(path: str) -> None:
    """RF-005a Gold v13 evidence packs keep an explicit Class-lane shadow route."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert (
        "tests/unit/iuphar_target_class/test_rf005a_subclass_losses.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/rf115_reference_inventory.py",
        "docs/05-operations/runbooks/iuphar-rf115-reference-inventory.md",
        "reports/evidence/target-gold-v13/rf115-reference-inventory.json",
        "reports/evidence/target-gold-v13/rf115-named-controls.csv",
    ],
)
def test_shadow_compare_routes_rf115_inventory(path: str) -> None:
    """RF-115 inventory paths keep an explicit Class-lane shadow route."""
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare([path], repo_root=repo_root)
    assert (
        "tests/unit/iuphar_target_class/test_rf115_reference_inventory.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


def test_shadow_compare_routes_uv_resolver_to_wrapper_contracts() -> None:
    repo_root = Path(__file__).resolve().parents[5]
    selection = build_shadow_compare(
        ["scripts/ai/mcp/support/uv_resolver.ps1"], repo_root=repo_root
    )
    assert (
        "tests/unit/repo_backed/scripts/ai/mcp/test_mcp_wrapper_contracts.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


def test_shadow_compare_routes_quality_move_governance_inputs() -> None:
    """Quality-move configs and documentation retain explicit governing tests."""
    repo_root = Path(__file__).resolve().parents[5]

    catalog_and_requalify_tests = {
        "tests/architecture/test_external_resource_inventory_catalog.py",
        "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
    }
    new_inputs = {
        "configs/quality/external_resource_inventory_pr13944_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr13937_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory/part-06.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_external_resource_inventory.py",
        },
        "configs/quality/external_resource_inventory_qm08_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_qm09_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_issue13547_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12688_rf002_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12728_main_merge_12737_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12728_mypy_types_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12748_status_cache_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12751_main_merge_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12755_main_merge_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/external_resource_inventory_pr12730_rf001_004_review.json": (
            catalog_and_requalify_tests
        ),
        "configs/quality/quality_move_qm09_reference_decisions.json": {
            "tests/unit/scripts/engineering/qa/test_verify_quality_move.py",
        },
        "reports/quality/quality-move-qm08/publication-provenance.json": {
            "tests/unit/scripts/ci/test_test_telemetry_provenance.py",
            "tests/architecture/test_external_resource_inventory_catalog.py",
        },
        "docker-compose.monitoring.yml": {
            "tests/architecture/test_docker_runtime_contracts.py",
            "tests/integration/test_grafana_datasource_provisioning.py",
        },
        "docs/05-operations/monitoring-architecture.md": {
            "tests/integration/test_prometheus_rules_config_status.py",
        },
        "grafana/README.md": {
            "tests/integration/test_prometheus_rules_config_status.py"
        },
    }
    for path, owning_tests in new_inputs.items():
        selection = build_shadow_compare([path], repo_root=repo_root)
        assert owning_tests <= set(selection["selected"]), path
        assert selection["covers_full_suite"] is False

    report = build_shadow_compare(
        [
            ".github/workflows/duplication-complexity.yml",
            "configs/quality/package_cohesion_budget.yaml",
            "configs/quality/scripts_lifecycle_registry.json",
            "configs/quality/technical_debt_audit_registry.yaml",
            "docs/02-architecture/current-state-inventory.md",
            "docs/04-reference/api/infrastructure.md",
            "reports/quality/total-tech-debt-audit-main-current.md",
            ".dockerignore",
            "mkdocs.yml",
            "docs/05-operations/runbooks/quality-tooling-artifact-refresh.md",
            "reports/quality/pytest-nodeid-inventory.json",
            "reports/quality/quality-move-qm08/reference_decisions.json",
            "scripts/engineering/README.md",
        ],
        repo_root=repo_root,
    )

    assert (
        "tests/architecture/test_github_actions_runtime_policy.py" in report["selected"]
    )
    assert "tests/unit/scripts/qa/test_topology_source_binding.py" in report["selected"]
    assert "tests/architecture/test_scripts_lifecycle_registry.py" in report["selected"]
    assert "tests/architecture/test_docker_runtime_contracts.py" in report["selected"]
    assert "tests/architecture/test_documentation_sync.py" in report["selected"]
    assert (
        "tests/unit/scripts/qa/test_refresh_governance_artifacts.py"
        in report["selected"]
    )
    assert (
        "tests/unit/scripts/qa/test_build_pytest_nodeid_inventory.py"
        in report["selected"]
    )
    assert (
        "tests/unit/scripts/engineering/qa/test_verify_quality_move.py"
        in report["selected"]
    )
    assert (
        "tests/architecture/test_scripts_inventory_discovery.py" in report["selected"]
    )
    assert (
        "tests/architecture/test_api_reference_public_facades.py" in report["selected"]
    )
    assert (
        "tests/unit/scripts/engineering/qa/test_technical_debt_audit_registry.py"
        in report["selected"]
    )


def test_shadow_compare_routes_issue_12475_physical_parity_evidence() -> None:
    """Physical parity evidence selects its storage and docs regressions."""
    repo_root = Path(__file__).resolve().parents[5]

    report = build_shadow_compare(
        ["reports/quality/issue-12475-physical-parity-evidence.md"],
        repo_root=repo_root,
    )

    assert (
        "tests/integration/infrastructure/storage/test_issue_12475_physical_parity.py"
        in report["selected"]
    )
    assert (
        "tests/architecture/test_documentation_cleanup_inventory.py"
        in report["selected"]
    )


def test_shadow_compare_rejects_mixed_diff_with_unmapped_path(
    tmp_path: Path,
) -> None:
    """One unmapped path fails the report even when another path selects tests."""
    unit_domain = tmp_path / "tests" / "unit" / "domain"
    unit_domain.mkdir(parents=True)
    (unit_domain / "test_sample.py").write_text(
        "def test_sample():\n    assert True\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unmapped paths: docs/readme.md"):
        build_shadow_compare(
            ["tests/unit/domain/test_sample.py", "docs/readme.md"],
            repo_root=tmp_path,
        )


def test_shadow_compare_marks_full_suite_for_empty_diff(tmp_path: Path) -> None:
    """An empty diff is recorded as the full suite and still stays observational."""
    (tmp_path / "tests").mkdir()

    report = build_shadow_compare([], repo_root=tmp_path)

    assert report["activation"] == "not_applied"
    assert report["covers_full_suite"] is True
    assert report["selected"] == ["tests"]


def test_shadow_compare_cli_fails_closed_on_unmapped_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unmapped path must not produce a successful shadow report."""
    repo_root = Path(__file__).resolve().parents[5]
    assert (
        lane_main(
            [
                "shadow-compare",
                "--repo-root",
                str(repo_root),
                "--changed-file",
                "docs/readme.md",
            ]
        )
        == 1
    )
    assert "unmapped paths: docs/readme.md" in capsys.readouterr().err


def test_shadow_compare_cli_writes_canonical_json(tmp_path: Path) -> None:
    """The report file is canonical JSON and replaces the path atomically."""
    (tmp_path / "tests").mkdir()
    output = tmp_path / "reports" / "impact-shadow-compare.json"

    assert (
        lane_main(
            [
                "shadow-compare",
                "--repo-root",
                str(tmp_path),
                "--changed-file",
                " ",
                "--output",
                str(output),
            ]
        )
        == 0
    )

    payload = output.read_text(encoding="utf-8")
    assert payload.endswith("\n")
    assert json.loads(payload)["activation"] == "not_applied"
    assert list(json.loads(payload)) == [
        "activation",
        "covers_full_suite",
        "full_suite_root",
        "mode",
        "selected",
        "selected_count",
    ]
    assert not output.with_suffix(".json.tmp").exists()


@pytest.mark.parametrize(
    "path",
    [
        ".codex/agents/py-test-bot.toml",
        ".devin/agents/py-test-bot/AGENT.md",
        "docs/00-project/ai/agents/agents/py-test-bot.md",
    ],
)
def test_shadow_compare_routes_runtime_profiles_to_governing_tests(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/architecture/test_codex_native_runtime.py" in report["selected"]
    assert "tests/architecture/test_runtime_agent_docs_drift.py" in report["selected"]
    assert not report["covers_full_suite"]


@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        "docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md",
        "docs/05-operations/runbooks/ai-rules-loading.md",
    ],
)
def test_shadow_compare_routes_root_and_delegated_validation_policy(path: str) -> None:
    """Root/policy edits select governing tests without waiving unknown policies."""
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/architecture/test_runtime_agent_docs_drift.py" in report["selected"]
    assert "tests/architecture/test_junie_runtime_ci_contract.py" in report["selected"]
    assert not report["covers_full_suite"]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["docs/00-project/ai/agents/policy/UNMAPPED.md"], repo_root=root
        )


@pytest.mark.parametrize(
    "path",
    (
        "docs/01-requirements/REQUIREMENTS.md",
        "docs/01-requirements/traceability/requirements-traceability-crosswalk.md",
        "docs/00-project/ai/prompts/fragments/project-requirements-audit.md",
    ),
)
def test_shadow_compare_routes_requirements_catalog_docs(path: str) -> None:
    """Catalog index/docs edits must have an explicit impact route (#14209)."""
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert REQUIREMENTS_TRACEABILITY_CATALOG_TEST in report["selected"]
    assert not report["covers_full_suite"]


def test_shadow_compare_routes_normative_index_without_accepting_other_docs() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/00-project/NORMATIVE_SOURCES.md"], repo_root=root
    )
    assert (
        "tests/architecture/test_tech_debt_issue_6038_governance_taxonomy.py"
        in report["selected"]
    )
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["docs/00-project/unmapped-runtime-note.md"], repo_root=root
        )


def test_script_fallback_honors_reviewed_owner_and_keeps_unknown_scope_broad(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.engineering.ci import pr_lane_results as lane

    unit = tmp_path / "tests/unit/scripts"
    unit.mkdir(parents=True)
    owner = "tests/architecture/test_owner.py"
    file = tmp_path / owner
    file.parent.mkdir(parents=True)
    file.write_text("def test_owner(): pass", encoding="utf-8")
    path = "scripts/tools/owned.py"
    monkeypatch.setitem(lane.AFFECTED_TESTS_BY_PATH, path, (owner,))
    monkeypatch.setattr(lane, "EXPLICIT_SCRIPT_FALLBACK_PATHS", frozenset({path}))
    assert lane.affected_pytest_targets([path], repo_root=tmp_path) == [owner]
    existing = "scripts/tools/existing.py"
    monkeypatch.setitem(lane.AFFECTED_TESTS_BY_PATH, existing, (owner,))
    assert lane.affected_pytest_targets([existing], repo_root=tmp_path) == [
        owner,
        "tests/unit/scripts",
    ]
    assert lane.affected_pytest_targets(
        ["scripts/tools/unknown.py"], repo_root=tmp_path
    ) == ["tests/unit/scripts"]
    file.unlink()
    with pytest.raises(ValueError, match="Missing mandatory mapped test targets"):
        lane.affected_pytest_targets([path], repo_root=tmp_path)


def test_native_runtime_checker_uses_architecture_owners() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["scripts/ai/codex/native_runtime_contract.py"], repo_root=root
    )
    assert "tests/architecture/test_codex_native_runtime.py" in report["selected"]
    assert (
        "tests/architecture/test_grok_subagent_least_privilege.py" in report["selected"]
    )
    assert "tests/unit/scripts" not in report["selected"]
    assert "tests/unit/repo_backed/scripts" not in report["selected"]


def test_shadow_compare_routes_observability_mcp_retirement_diff() -> None:
    root = Path(__file__).resolve().parents[5]
    grok_test = "tests/architecture/test_grok_subagent_least_privilege.py"
    dashboard_test = "tests/integration/test_grafana_dashboard_provisioning.py"
    wrapper_test = "tests/unit/repo_backed/scripts/ai/mcp/test_wrappers.py"
    owners = {
        "docs/00-project/ai/grok/README.md": grok_test,
        "docs/00-project/ai/grok/agents/obs-dashboard.md": grok_test,
        "docs/00-project/ai/mcp-token-configuration.md": (
            "tests/architecture/test_mcp_token_configuration.py"
        ),
        "docs/00-project/ai/prompts/library/audit/grafana-data.md": dashboard_test,
        "docs/00-project/ai/prompts/library/audit/grafana-master.md": dashboard_test,
        "scripts/ai/mcp/mcp_grafana_wrapper.ps1": wrapper_test,
        "scripts/ai/mcp/mcp_grafana_wrapper.sh": wrapper_test,
        "scripts/ai/mcp/mcp_prometheus_wrapper.ps1": wrapper_test,
        "scripts/ai/mcp/mcp_prometheus_wrapper.sh": wrapper_test,
    }
    for path, owner in owners.items():
        assert owner in build_shadow_compare([path], repo_root=root)["selected"], path

    report = build_shadow_compare(list(owners), repo_root=root)
    assert set(owners.values()) <= set(report["selected"])
    assert "tests/unit/scripts/test_setup_copilot_codex_mcp.py" in report["selected"]
    assert not report["covers_full_suite"]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            [*owners, "docs/00-project/ai/grok/unknown-retirement-policy.md"],
            repo_root=root,
        )


@pytest.mark.parametrize(
    "path,owner",
    [
        ("AGENTS.md", "tests/architecture/test_codex_task_routing.py"),
        (
            "scripts/memory/run_workflow.sh",
            "tests/architecture/test_ai_memory_program_contracts.py",
        ),
    ],
)
def test_root_and_memory_entrypoints_have_reviewed_owners(
    path: str, owner: str
) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert owner in report["selected"]


def test_shadow_compare_routes_devin_permission_configuration() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([".devin/config.json"], repo_root=root)
    assert (
        "tests/architecture/test_dev_setup_copilot_codex_mcp_consolidation.py"
        in report["selected"]
    )
    assert (
        "tests/architecture/test_runtime_orchestration_surfaces.py"
        in report["selected"]
    )
    assert "tests/architecture/test_codex_native_runtime.py" in report["selected"]
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([".devin/unmapped-settings.json"], repo_root=root)


@pytest.mark.parametrize(
    "path",
    [
        "docs/00-project/ai/agents/guides/grok-operator-runbook.md",
        "docs/00-project/ai/prompts/library/session/bootstrap.md",
        "docs/03-guides/development/pycharm-setup.md",
        "docs/03-guides/github-workflow-diagrams.md",
    ],
)
def test_worktree_guidance_routes_to_guardrail_contracts(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/architecture/test_runtime_agent_docs_drift.py" in report["selected"]
    assert (
        "tests/architecture/test_documentation_cleanup_inventory.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "docs/00-project/ai/agents/guides/SKILL_EFFICIENCY_PROTOCOL.md",
        "docs/reports/generated/skill-efficiency-source-comparison.json",
    ],
)
def test_skill_measurement_docs_route_to_offline_evidence_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/unit/scripts/test_codex_efficiency_baseline.py" in report["selected"]
    assert (
        "tests/architecture/test_documentation_cleanup_inventory.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        (
            "configs/quality/external_resource_inventory_pr13061_review.json",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        ),
        (
            "docs/reports/dashboard-ux-checks/2026-11-11.md",
            "tests/integration/test_dashboard_first_window_noscroll.py",
        ),
    ],
)
def test_nightly_repair_evidence_paths_have_real_owners(path: str, owner: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert owner in report["selected"]
    assert all((root / target).is_file() for target in report["selected"])


@pytest.mark.parametrize(
    "path",
    [
        "docs/00-project/ai/agents/policy/AI_RUNTIME_MIRROR_OWNERSHIP.md",
    ],
)
def test_shadow_compare_routes_guardrail_checker_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/architecture/test_junie_runtime_ci_contract.py" in report["selected"]


@pytest.mark.parametrize(
    "path",
    [
        ".agents/setup",
        ".agents/resume",
        ".amp/settings.json",
        "docs/05-operations/runbooks/amp-orbs.md",
    ],
)
def test_shadow_compare_routes_amp_orb_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/unit/repo_backed/scripts/ai/mcp/test_amp_orb_setup.py"
        in report["selected"]
    )


def test_shadow_compare_routes_amp_memory_wrapper() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["scripts/ai/mcp/amp_memory_wrapper.sh"], repo_root=root
    )
    assert (
        "tests/unit/repo_backed/scripts/ai/mcp/test_memory_persistence_mode.py"
        in report["selected"]
    )
    assert "tests/unit/memory/test_mcp_scope.py" in report["selected"]


def test_shadow_compare_routes_root_review_registry_to_its_owner() -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["configs/quality/root_hygiene_review_registry.yaml"], repo_root=root
    )
    assert (
        "tests/architecture/test_root_hygiene_review_registry.py" in report["selected"]
    )
    assert (
        "tests/unit/scripts/repo/test_check_root_hygiene_review_registry.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "scripts/ai/mcp/public_fetch_wrapper.sh",
        "scripts/ai/mcp/setup_public_fetch.sh",
        "scripts/ai/mcp/support/public_fetch_stdio.py",
        "scripts/ai/mcp/support/public_fetch_transport.py",
        "scripts/ai/mcp/support/public_fetch_runtime.py",
        "scripts/ai/mcp/support/public-fetch-runtime-profiles.json",
        "scripts/ai/mcp/support/public-fetch-requirements.in",
        "scripts/ai/mcp/support/public-fetch-requirements.txt",
        "tests/fixtures/mcp/public-fetch-catalogue.json",
        ".github/workflows/skills-consistency.yml",
    ],
)
def test_shadow_compare_routes_public_fetch_boundary(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/unit/repo_backed/scripts/ai/mcp/test_public_fetch.py"
        in report["selected"]
    )


@pytest.mark.parametrize("status", [None, "skipped", "cancelled", "failure"])
def test_split_class_cannot_omit_a_required_owned_step(status: str | None) -> None:
    decisions = {
        "tests": {"decision": "required"},
        "security": {"decision": "required"},
    }
    outcomes = {"impact-shadow-compare": "success"}
    if status is not None:
        outcomes["affected-pytest"] = status
    failures = assert_step_outcomes(
        decisions, outcomes, owner="class-lane", class_shard="core"
    )
    assert failures == [f"tests:affected-pytest={status or 'missing'}"]


def test_split_class_rejects_running_the_other_shard() -> None:
    failures = assert_step_outcomes(
        {}, {"gitleaks": "success"}, owner="class-lane", class_shard="core"
    )
    assert failures == ["unexpected:gitleaks=success"]


def test_split_security_requires_all_required_security_steps() -> None:
    decisions = {
        "security": {"decision": "required"},
        "tests": {"decision": "required"},
    }
    outcomes = dict.fromkeys(
        ["detect-secrets", "pip-audit", "bandit", "gitleaks", "osv-gate"], "success"
    )
    assert not assert_step_outcomes(
        decisions, outcomes, owner="class-lane", class_shard="security-duplication"
    )
    del outcomes["osv-gate"]
    assert assert_step_outcomes(
        decisions, outcomes, owner="class-lane", class_shard="security-duplication"
    ) == ["security:osv-gate=missing"]


def test_split_class_mode_cannot_be_used_for_another_owner() -> None:
    with pytest.raises(ValueError, match="invalid Class shard"):
        assert_step_outcomes({}, {}, owner="docs-lane", class_shard="core")
