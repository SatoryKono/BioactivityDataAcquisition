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
"""Architecture tests for lightweight docs-only governance workflow coverage."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from scripts.diagrams.render.generate_package_family_class_diagrams import (
    _preserve_existing_generation_date,
)


pytestmark = pytest.mark.architecture


def test_package_diagram_dates_change_only_with_diagram_content() -> None:
    previous = "%% @date    2026-09-02\nclassDiagram\n    class Stable\n"
    new_date = previous.replace("2026-09-02", "2026-09-03")
    changed = new_date.replace("class Stable", "class Changed")

    assert _preserve_existing_generation_date(previous, new_date) == previous, (
        "An unchanged diagram must retain its previously reviewed date"
    )
    assert _preserve_existing_generation_date(previous, changed) == changed, (
        "A changed diagram body must use the newly generated date"
    )

    malformed_format = previous.replace("2026-09-02", "not-a-date")
    malformed_calendar = previous.replace("2026-09-02", "2026-02-30")
    missing = "classDiagram\n    class Stable\n"
    future = previous.replace("2026-09-02", "2026-09-04")

    assert _preserve_existing_generation_date(malformed_format, new_date) == new_date, (
        "A malformed date must use the newly generated output"
    )
    assert (
        _preserve_existing_generation_date(malformed_calendar, new_date) == new_date
    ), "An invalid calendar date must use the newly generated output"
    assert _preserve_existing_generation_date(missing, new_date) == new_date, (
        "A missing date must use the newly generated output"
    )
    assert _preserve_existing_generation_date(future, new_date) == new_date, (
        "A future review date must not be preserved"
    )


def test_tests_workflow_keeps_docs_only_changes_out_of_heavy_matrix() -> None:
    workflow = Path(".github/workflows/tests.yml").read_text(encoding="utf-8")
    catalog = Path("configs/quality/github_required_checks.yaml").read_text(
        encoding="utf-8"
    )
    nightly = Path(".github/workflows/nightly.yml").read_text(encoding="utf-8")
    trigger = workflow.split("jobs:", maxsplit=1)[0]

    assert "workflow_call:" in trigger
    assert "pull_request:" not in trigger
    assert "push:" not in trigger
    tests_gate = catalog.rsplit("- id: tests\n", maxsplit=1)[1].split(
        "\n  - id:", maxsplit=1
    )[0]
    assert "decision: path_scoped" in tests_gate
    assert "docs/**" not in tests_gate
    assert "./.github/workflows/tests.yml" in nightly


def test_docs_workflow_runs_lightweight_docs_governance_profile() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "docs-governance:" in workflow
    assert "fetch-depth: 0" in workflow
    diagram_change_job = workflow.split("  detect-diagram-changes:", maxsplit=1)[
        1
    ].split("\n  render-generated-pipeline-dataflows:", maxsplit=1)[0]
    mermaid_job = workflow.split("  validate-mermaid:", maxsplit=1)[1].split(
        "\n  render-diagrams:", maxsplit=1
    )[0]
    assert "fetch-depth: ${{ github.event_name == 'pull_request' && 1 || 2 }}" in (
        diagram_change_job
    )
    assert "BASE_SHA: ${{ github.event.pull_request.base.sha }}" in diagram_change_job
    assert (
        'git diff --no-renames --name-only "$base" "$tested" --' in diagram_change_job
    )
    assert 'git fetch --no-tags --depth=1 origin "${BASE_SHA}"' in diagram_change_job
    assert 'if [[ -z "$scope" ]]; then' in diagram_change_job
    assert "python3 -m scripts.diagrams mermaid-scope scope" in diagram_change_job
    assert 'case "$scope" in' in diagram_change_job
    assert "none|affected|full" in diagram_change_job
    assert 'echo "Invalid Mermaid syntax scope" >&2; exit 1' in diagram_change_job
    assert diagram_change_job.index('case "$scope" in') < diagram_change_job.index(
        "printf 'syntax_scope="
    )
    assert "fetch-depth: 1" in mermaid_job
    assert (
        "BASE_SHA: ${{ needs.detect-diagram-changes.outputs.base_sha }}" in mermaid_job
    )
    assert (
        "TESTED_SHA: ${{ needs.detect-diagram-changes.outputs.tested_sha }}"
        in mermaid_job
    )
    assert 'git fetch --no-tags --depth=1 origin "$BASE_SHA"' in mermaid_job
    assert '--change-range "$BASE_SHA" "$TESTED_SHA"' in mermaid_job
    assert "--include-embedded --jobs 4" in mermaid_job
    assert '"${BASE_SHA}" "${TESTED_SHA}" --' in mermaid_job
    assert "outputs.syntax_scope != 'none'" in mermaid_job
    assert "generate_package_family_class_diagrams.py --check" not in workflow
    assert "Run docs-governance architecture tests" in workflow
    catalog = Path("configs/quality/github_required_checks.yaml").read_text(
        encoding="utf-8"
    )
    docs_gate = catalog.rsplit("- id: docs-governance", maxsplit=1)[1]
    assert "grafana/README.md" in docs_gate
    assert ".codex/**" in docs_gate
    assert ".junie/**" not in docs_gate


def test_docs_governance_and_mkdocs_are_independent_required_jobs() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(workflow)["jobs"]
    for name in ("docs-governance", "validate-mkdocs"):
        job = jobs[name]
        assert not {"needs", "if", "continue-on-error"} & job.keys()


def test_docs_workflow_path_filters_include_github_workflows_glob() -> None:
    """The leaf is reusable; the catalog owns PR path decisions (#9975)."""
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")
    trigger_block = workflow.split("jobs:", maxsplit=1)[0]

    assert "workflow_call:" in trigger_block
    assert "pull_request:" not in trigger_block
    assert "push:" not in trigger_block
    # Caller inherits github.workflow; docs- prefix avoids coordinator cancel.
    assert (
        "group: docs-${{ github.event.pull_request.number || github.sha }}"
        in trigger_block
    )

    catalog = Path("configs/quality/github_required_checks.yaml").read_text(
        encoding="utf-8"
    )
    docs_gate = catalog.rsplit("- id: docs-governance", maxsplit=1)[1]
    former_trigger_paths = (
        ".github/actions/setup-python-uv/**",
        "scripts/engineering/qa/check_xwalk_missing_backlog.py",
        "src/bioetl/application/pipelines/chembl/activity_transformer.py",
        "src/bioetl/composition/factories/pipeline/_registry_manifest_chembl.py",
        "tests/architecture/test_ai_runtime_governance_links.py",
        "tests/architecture/test_check_doc_links_guardrails.py",
        "tests/unit/scripts/qa/test_check_xwalk_missing_backlog.py",
        "tests/unit/repo_backed/scripts/diagrams/test_generate_pipeline_dataflows.py",
    )
    assert ".github/workflows/**" in docs_gate
    for path in former_trigger_paths:
        assert path in docs_gate


def test_docs_workflow_scopes_pr_diagram_lint_to_changed_sources() -> None:
    """Unchanged full-corpus freshness remains owned by diagram-nightly."""
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "EVENT_NAME: ${{ github.event_name }}" in workflow
    assert '"${BASE_REF}" != "main" && "${BASE_REF}" != "develop"' in workflow
    assert "git diff --no-renames --diff-filter=ACMRTUXB --name-only" in workflow
    assert "\"${BASE_SHA}\" \"${TESTED_SHA}\" -- '*.mmd' '*.mermaid'" in workflow
    assert 'mapfile -t lint_targets < "${changed_targets}"' in workflow
    assert "scripts/diagrams .github/actions/setup-mermaid" in workflow
    assert "'*.mmd' '*.mermaid'" in workflow
    assert '"${lint_targets[@]}" --json' in workflow


def test_docs_governance_profile_covers_doc_sync_architecture_tests() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    expected_targets = (
        "tests/architecture/test_architecture_dependency_docs_drift.py::test_dependency_map_drift_check_passes_current_repo",
        "tests/architecture/test_config_topology_docs_drift.py",
        "tests/architecture/test_control_plane_runtime_docs_alignment.py",
        "tests/architecture/test_diagram_narrative_docs_sync.py",
        "tests/architecture/test_documentation_audit_remediation.py",
        "tests/architecture/test_api_reference_public_facades.py",
        "tests/architecture/test_docs_governance_workflow.py",
        "tests/architecture/test_observability_docs_drift.py",
        "tests/architecture/test_observability_docs_sync.py",
        "tests/architecture/test_reproducibility_docs_contract_drift.py",
        "tests/architecture/test_docs_version_sync.py::TestDocsVersionSync::test_required_docs_synced",
        "tests/architecture/test_documentation_sync.py::test_mkdocs_nav_references_existing_markdown_files",
        "tests/architecture/test_internal_orchestration_docs.py",
        "tests/architecture/test_runtime_agent_docs_drift.py",
        "tests/architecture/test_workflow_cli_running_boundaries.py",
        "tests/architecture/test_required_checks_prose_consistency.py",
    )

    for target in expected_targets:
        assert target in workflow, f"Missing docs-governance target: {target}"
