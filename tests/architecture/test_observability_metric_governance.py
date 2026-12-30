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
"""Architecture tests for observability metric governance policy."""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from scripts.engineering.qa import check_prometheus_rules
from scripts.engineering.qa import report_observability_metric_inventory as inventory
import yaml


ROOT = Path(__file__).resolve().parents[2]
GOVERNANCE_PATH = ROOT / "configs" / "quality" / "observability_metric_governance.yaml"
DECLARATIONS_PATH = (
    ROOT / "configs" / "quality" / "observability_metric_declarations.yaml"
)
CONTROL_PLANE_RULES_PATH = (
    ROOT / "grafana" / "prometheus-rules" / "bioetl_control_plane_current_status.yml"
)
OBSERVABILITY_RULES_PATH = (
    ROOT / "grafana" / "prometheus-rules" / "bioetl_observability.yml"
)
REQUIREMENTS_PATH = ROOT / "docs" / "01-requirements" / "REQUIREMENTS.md"
RULES_PATH = ROOT / "docs" / "00-project" / "RULES.md"
METRICS_DEFS_CORE_PATH = (
    ROOT
    / "src"
    / "bioetl"
    / "infrastructure"
    / "observability"
    / "_metrics_defs_core.py"
)
POLICY_REVIEW_DATE = date(2026, 5, 15)
ALLOWLIST_PATH = (
    ROOT / "configs" / "quality" / "observability_metric_inventory_allowlist.yaml"
)
EVIDENCE_PATH = (
    ROOT / "reports" / "observability" / "runtime_cardinality_inventory.json"
)
LIVE_REVIEW_PATH = (
    ROOT / "reports" / "observability" / "runtime_cardinality_review.json"
)
REGENERATION_COMMAND = (
    "python -m scripts.engineering.qa.report_observability_metric_inventory "
    "--repo-root . "
    "--write-evidence reports/observability/runtime_cardinality_inventory.json"
)
FRESH_INVENTORY_TIMEOUT_SECONDS = int(
    os.environ.get("BIOETL_OBSERVABILITY_INVENTORY_TIMEOUT_SECONDS", "90")
)
FORCE_FRESH_INVENTORY_SUBPROCESS = (
    os.environ.get("BIOETL_FORCE_FRESH_OBSERVABILITY_INVENTORY_SUBPROCESS") == "1"
)


def _collect_inprocess_metric_inventory() -> dict[str, object]:
    """Collect static inventory without a subprocess for Windows/GDrive runs."""
    inventory._METRIC_INVENTORY_CACHE.clear()
    try:
        loaded = inventory.collect_metric_inventory(ROOT)
    finally:
        inventory._METRIC_INVENTORY_CACHE.clear()
    assert isinstance(loaded, dict)
    normalized: dict[str, object] = {}
    normalized.update(loaded)
    return normalized


def _collect_fresh_metric_inventory() -> dict[str, object]:
    """Collect current inventory without hanging Windows/PyCharm subprocess runs."""
    if os.name == "nt" and not FORCE_FRESH_INVENTORY_SUBPROCESS:
        return _collect_inprocess_metric_inventory()

    command = [
        sys.executable,
        "-m",
        "scripts.engineering.qa.report_observability_metric_inventory",
        "--repo-root",
        str(ROOT),
        "--json",
    ]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            cwd=ROOT,
            env=env,
            timeout=FRESH_INVENTORY_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        if os.name == "nt":
            return _collect_inprocess_metric_inventory()
        raise AssertionError(
            "Fresh observability metric inventory subprocess timed out after "
            f"{FRESH_INVENTORY_TIMEOUT_SECONDS}s. Command: {' '.join(command)}"
        ) from exc
    assert result.returncode == 0, result.stderr
    loaded = json.loads(result.stdout)
    assert isinstance(loaded, dict)
    return loaded


def _collect_recording_rule_names(path: Path) -> set[str]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            record_name = rule.get("record")
            if record_name:
                names.add(str(record_name))
    return names


def _collect_recording_rule_exprs(path: Path) -> dict[str, str]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    exprs: dict[str, str] = {}
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            record_name = rule.get("record")
            expr = rule.get("expr")
            if record_name and expr:
                exprs[str(record_name)] = str(expr)
    return exprs


@pytest.mark.architecture
def test_control_plane_rules_are_in_default_prometheus_rule_check() -> None:
    """The shipped control-plane rule file must stay in default promtool coverage."""
    assert (
        check_prometheus_rules.CONTROL_PLANE_RULES_FILE
        in check_prometheus_rules.DEFAULT_RULES_FILES
    )


@pytest.mark.architecture
def test_control_plane_recording_rules_are_declared() -> None:
    """Control-plane recording rules must be under declaration governance."""
    declarations = yaml.safe_load(DECLARATIONS_PATH.read_text(encoding="utf-8"))
    declared = set(declarations["recording_rule_metrics"])
    recording_rules = _collect_recording_rule_names(CONTROL_PLANE_RULES_PATH)

    assert recording_rules
    assert sorted(recording_rules - declared) == []


@pytest.mark.architecture
@pytest.mark.parametrize(
    ("failure_copy", "documents_failure"),
    [
        ("Backend failure renders as QUERY ERROR.", True),
        ("Request failure is QUERY ERROR.", True),
        ("QUERY ERROR is a failed request.", True),
        ("Run the query to inspect saved rows.", False),
        ("No values are available.", False),
    ],
)
def test_http_panel_contract_recognizes_explicit_backend_failure_copy(
    failure_copy: str, documents_failure: bool
) -> None:
    """QUERY ERROR copy must satisfy the backend-failure documentation contract."""
    contract = inventory._panel_contract(
        dashboard_uid="example-dashboard",
        panel={
            "id": 1,
            "title": "Example HTTP panel",
            "description": "Valid empty means no matching rows.",
            "fieldConfig": {"defaults": {"noValue": failure_copy}},
        },
        target={
            "refId": "A",
            "source": "url",
            "url": "/ops/example",
        },
        datasource_type="BioETL Ops HTTP",
    )

    assert contract["documents_valid_empty"] is True
    assert contract["documents_backend_down"] is documents_failure


@pytest.mark.architecture
@pytest.mark.parametrize(
    ("description", "violations"),
    [
        ("Empty is a coverage gap. Request failure is QUERY ERROR.", []),
        ("Empty is a coverage gap.", ["example::panel=1"]),
        ("Request failure is QUERY ERROR.", ["example::panel=1"]),
    ],
)
def test_required_http_evidence_never_becomes_valid_empty(
    description: str, violations: list[str]
) -> None:
    from scripts.engineering.qa.observability_metric_inventory_report import (
        _http_semantics_violations,
    )

    contract = inventory._panel_contract(
        dashboard_uid="example",
        panel={"id": 1, "description": description},
        target={"refId": "A", "source": "url", "url": "/ops/example"},
        datasource_type="BioETL Ops HTTP",
    )
    assert contract["documents_valid_empty"] is False
    assert _http_semantics_violations([contract]) == violations


@pytest.mark.architecture
def test_publication_exceptions_are_sparse_but_workflow_evidence_is_required() -> None:
    policy = ROOT / "configs/quality/observability_coverage_classes.yaml"
    classes = yaml.safe_load(policy.read_text(encoding="utf-8"))[
        "metric_coverage_classes"
    ]
    assert classes["bioetl_scope_publication_status"] == "event_optional"
    assert classes["bioetl_workflow_publication_scope_status"] == "event_optional"
    assert classes["bioetl_workflow_scope_input_status"] == "required_current"
    assert classes["bioetl_workflow_scope_published_seconds"] == "required_current"
    assert classes["bioetl_data_freshness_seconds"] == "required_current"


@pytest.mark.architecture
def test_typed_observability_inventory_is_bidirectional_and_source_specific() -> None:
    """Recording outputs, aliases, consumers, and HTTP targets stay distinct."""
    report = inventory.collect_typed_observability_inventory(ROOT)

    # Includes bioetl_l0_next_action_no_route (#6574 First Action diet fallback)
    # and the 2026-08-25 promql-diet additions (fail-severity, first-window,
    # runtime alert counts, trust replay blockers). The four
    # bioetl_workflow_scope_* publication metrics stay policy aliases only;
    # they are runtime-emitted, not recording-rule outputs.
    # +3 INC-05 aliases: bioetl_cpr / bioetl_cpl / bioetl_cpt (#14580).
    assert "bioetl_fleet_alerts" in report["recording_rule_outputs"]
    # R2 Stream 1 adds 15 distinct recording outputs for scoped observations,
    # coverage, completion time and compact replay-blocker range queries.
    # Audit 15127 adds two separately scoped alert counts and the histogram observation count.
    # Panel 130 tracks seconds of coverage since the counter alias cutover.
    assert "bioetl_trb_s" in report["recording_rule_outputs"]
    assert "bioetl_runtime_pipeline_selector" in report["recording_rule_outputs"]
    assert len(report["recording_rule_outputs"]) == 163
    assert len(report["policy_alias_metrics"]) == 19
    assert report["recording_outputs_without_declaration"] == []
    assert report["recording_declarations_without_output"] == []
    assert report["policy_aliases_overlapping_outputs"] == []
    assert report["policy_aliases_overlapping_runtime_metrics"] == []
    assert report["policy_aliases_without_catalog"] == []
    assert report["catalog_aliases_without_declaration"] == []
    assert report["prometheus_run_id_selector_violations"] == []
    assert report["http_semantics_violations"] == []
    assert report["coverage_class_violations"] == []
    assert report["panel_contract_drift"] == []
    assert report["documented_metrics"]
    assert report["direct_dashboard_targets"]
    assert report["recording_rule_inputs"]
    assert report["direct_alert_inputs"]

    http_targets = report["http_targets"]
    assert (
        len(http_targets) == 12
    )  # Five dashboards; Phase 2.5 / #14115 shared-donor panels reuse Infinity frames.
    assert any(
        target["dashboard_uid"] == "bioetl-control-plane-v1"
        and target["panel_id"] == 9418
        for target in http_targets
    )
    assert any(target["uses_run_id_query_parameter"] for target in http_targets)
    assert all(
        str(target["url"]).startswith(("/ops/", "/health/")) for target in http_targets
    )
    assert report["typed_target_counts"] == {
        # The Overview age card derives its threshold and clock from one result.
        "promql": 119,
        "http": 12,
        "loki": 0,
        "tempo": 0,
        "unknown": 0,
    }
    # Keep the new evidence reads classified as PromQL, never HTTP/unknown.
    promql_targets = {
        (target["dashboard_uid"], target["panel_id"], target["ref_id"])
        for target in report["typed_targets"]
        if target["kind"] == "promql"
    }
    assert ("bioetl-overview-v2", 2005, "A") not in promql_targets
    assert ("bioetl-overview-v2", 22005, "A") not in promql_targets
    assert ("bioetl-incident-v1", 2005, "A") in promql_targets
    assert {
        ("bioetl-overview-v2", 9605, "A"),
        ("bioetl-overview-v2", 9605, "B"),
        ("bioetl-incident-v1", 22012, "A"),
    } <= promql_targets
    assert {
        ref
        for uid, panel, ref in promql_targets
        if uid == "bioetl-overview-v2" and panel == 9606
    } == {"A"}
    assert all(target["datasource_type"] for target in report["typed_targets"])
    assert all(
        target["datasource_type"] == "yesoreyeram-infinity-datasource"
        and (target["documents_valid_empty"] or target["empty_state"] == "coverage_gap")
        and target["documents_backend_down"]
        for target in http_targets
    )


@pytest.mark.architecture
def test_recording_rule_declarations_and_policy_aliases_are_disjoint() -> None:
    declarations = yaml.safe_load(DECLARATIONS_PATH.read_text(encoding="utf-8"))
    recording_outputs = declarations["recording_rule_metrics"]
    policy_aliases = declarations["policy_alias_metrics"]

    assert recording_outputs == sorted(recording_outputs)
    assert policy_aliases == sorted(policy_aliases)
    assert set(recording_outputs).isdisjoint(policy_aliases)


@pytest.mark.architecture
def test_workflow_planned_pipeline_universe_rules_cover_selectors() -> None:
    """Workflow-planned child pipelines must feed dashboard selector universes."""
    observability_exprs = _collect_recording_rule_exprs(OBSERVABILITY_RULES_PATH)
    control_plane_exprs = _collect_recording_rule_exprs(CONTROL_PLANE_RULES_PATH)

    assert "bioetl_workflow_universe" in observability_exprs
    assert "bioetl_workflow_expected" in observability_exprs["bioetl_workflow_universe"]
    assert (
        "bioetl_workflow_pipeline_expected"
        in observability_exprs["bioetl_overview_pipeline_universe"]
    )
    assert (
        "bioetl_workflow_pipeline_expected"
        in observability_exprs["bioetl_runtime_pipeline_run_type_universe"]
    )
    assert (
        observability_exprs["bioetl_overview_pipeline_run_type_universe"]
        == "bioetl_runtime_pipeline_run_type_universe"
    )
    assert (
        "bioetl_workflow_pipeline_expected"
        in control_plane_exprs["bioetl_control_plane_run_type_universe"]
    )
    assert (
        "bioetl_control_plane_manifest_present"
        in control_plane_exprs["bioetl_control_plane_run_type_universe"]
    )


@pytest.mark.architecture
def test_dq_validation_score_label_contract_matches_runtime() -> None:
    """REQ-DQ-002 must stay aligned with the runtime metric label contract."""
    requirements = REQUIREMENTS_PATH.read_text(encoding="utf-8")
    rules = RULES_PATH.read_text(encoding="utf-8")
    metric_defs = METRICS_DEFS_CORE_PATH.read_text(encoding="utf-8")

    assert (
        "Метрика `bioetl_dq_validation_score` с bounded labels `pipeline`, `entity`"
        in requirements
    )
    assert 'bioetl_dq_validation_score{pipeline="...", entity="..."}' in rules
    assert "bioetl_dq_validation_score{check=" not in rules
    assert '["pipeline", "entity"]' in metric_defs


@pytest.mark.architecture
def test_observability_metric_governance_declares_required_views_and_evidence_path() -> (
    None
):
    payload = yaml.safe_load(GOVERNANCE_PATH.read_text(encoding="utf-8"))

    assert payload["policy_scope"] == "observability_metric_governance"
    assert payload["owner"] == "@bioetl-observability"
    assert (
        payload["report_script"]
        == "scripts/engineering/qa/report_observability_metric_inventory.py"
    )
    assert (
        payload["inventory_allowlist"]
        == "configs/quality/observability_metric_inventory_allowlist.yaml"
    )
    assert (
        payload["derived_metric_declarations"]
        == "configs/quality/observability_metric_declarations.yaml"
    )

    governance_views = payload["governance_views"]
    assert governance_views == {
        "declared_metrics_field": "declared_metrics",
        "emitted_metrics_field": "emitted_metrics",
        "dashboarded_metrics_field": "dashboarded_metrics",
        "alerted_metrics_field": "alerted_metrics",
        "unused_declared_metrics_field": "unused_declared_metrics",
        "emitted_without_declaration_field": "emitted_without_declaration",
        "dashboarded_without_declaration_field": "dashboarded_without_declaration",
        "alerted_without_declaration_field": "alerted_without_declaration",
        "dashboarded_without_emission_field": "dashboarded_without_emission",
        "alerted_without_emission_field": "alerted_without_emission",
        "runtime_cardinality_review_required_field": (
            "runtime_cardinality_review_required"
        ),
        "runtime_cardinality_threshold_violations_field": (
            "runtime_cardinality_threshold_violations"
        ),
    }

    typed_views = payload["typed_observability_views"]
    assert "--typed-observability-views --json" in typed_views["command"]
    assert typed_views["fail_closed_fields"] == [
        "recording_outputs_without_declaration",
        "recording_declarations_without_output",
        "policy_aliases_overlapping_outputs",
        "policy_aliases_overlapping_runtime_metrics",
        "policy_aliases_without_catalog",
        "catalog_aliases_without_declaration",
        "http_semantics_violations",
        "panel_contract_drift",
        "coverage_class_violations",
        "prometheus_run_id_selector_violations",
    ]
    assert set(typed_views["coverage_fields"]) == {
        "documented",
        "direct_dashboard_target",
        "recording_rule_input",
        "direct_alert_input",
        "http_target",
        "typed_target",
    }

    runtime_cardinality_review = payload["runtime_cardinality_review"]
    assert (
        runtime_cardinality_review["heuristic"]
        == "runtime_evidence_with_static_hotspot_seed"
    )
    assert runtime_cardinality_review["min_distinct_emitters"] >= 3
    assert (
        runtime_cardinality_review["exception_allowlist_field"]
        == "runtime_cardinality_review_required"
    )
    assert set(runtime_cardinality_review["exception_metadata_fields"]) >= {
        "metric",
        "owner",
        "reason",
        "review_date",
    }

    evidence_collection = runtime_cardinality_review["evidence_collection"]
    assert evidence_collection["mode"] == "replayable_inventory_evidence_workflow"
    assert (
        evidence_collection["artifact"]
        == "reports/observability/runtime_cardinality_inventory.json"
    )
    command = evidence_collection["command"]
    assert "report_observability_metric_inventory" in command
    assert "--write-evidence" in command

    live_evidence = runtime_cardinality_review["live_evidence"]
    assert (
        live_evidence["workflow"] == ".github/workflows/tests.yml::quality-metrics-gate"
    )
    assert (
        live_evidence["artifact"]
        == "reports/observability/runtime_cardinality_review.json"
    )
    assert live_evidence["summary_output"] == "$GITHUB_STEP_SUMMARY"
    assert live_evidence["status_when_unavailable"] == "degraded"
    assert live_evidence["fail_on_threshold_violation"] is True
    assert live_evidence["fail_on_degraded_release_review"] is True
    assert (
        live_evidence["prometheus_url_env_var"] == "BIOETL_OBSERVABILITY_PROMETHEUS_URL"
    )
    assert (
        live_evidence["prometheus_token_env_var"]
        == "BIOETL_OBSERVABILITY_PROMETHEUS_TOKEN"
    )
    assert "--review-json-out" in live_evidence["command"]
    assert "--summary-out" in live_evidence["command"]
    assert "--fail-on-degraded-live-review" in live_evidence["command"]
    touched_metric_change_gate = live_evidence["touched_metric_change_gate"]
    assert (
        touched_metric_change_gate["mode"]
        == "changed_paths_require_fresh_release_review"
    )
    assert touched_metric_change_gate["changed_from_ref"] == "refs/remotes/origin/main"
    assert touched_metric_change_gate["changed_path_trigger_fields"] == [
        "runtime_emitters",
        "helper_backed_emitters",
        "alias_emitters",
        "docs_mentions",
        "rules_mentions",
    ]
    assert touched_metric_change_gate["changed_path_trigger_static_paths"] == [
        "configs/quality/observability_metric_inventory_allowlist.yaml",
        "configs/quality/observability_metric_declarations.yaml",
        "configs/quality/observability_coverage_classes.yaml",
    ]
    assert touched_metric_change_gate["changed_path_trigger_prefixes"] == [
        "grafana/dashboards/",
        "grafana/prometheus-rules/",
    ]
    assert str(touched_metric_change_gate["rationale"]).strip()

    local_fallback_evidence = runtime_cardinality_review["local_fallback_evidence"]
    assert (
        local_fallback_evidence["workflow"]
        == ".github/workflows/tests.yml::governance-preflight"
    )
    assert (
        local_fallback_evidence["artifact"]
        == "reports/observability/runtime_cardinality_review_pr.json"
    )
    assert local_fallback_evidence["release_gate_allowed"] is False
    assert "--allow-local-cardinality-fallback" in local_fallback_evidence["command"]


@pytest.mark.architecture
def test_tests_workflow_keeps_local_cardinality_fallback_out_of_release_gate() -> None:
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8"
    )

    assert "--allow-local-cardinality-fallback" in workflow
    assert workflow.index("--allow-local-cardinality-fallback") < workflow.index(
        "Review observability runtime cardinality evidence"
    )
    marker = "name: Review observability runtime cardinality evidence"
    assert marker in workflow
    release_gate = workflow.split(marker, 1)[1]
    assert "--fail-on-degraded-live-review" in release_gate
    assert "--allow-local-cardinality-fallback" not in release_gate


@pytest.mark.architecture
def test_tests_workflow_runs_live_review_only_with_configured_prometheus() -> None:
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8"
    )

    marker = "name: Review observability runtime cardinality evidence (live)"
    assert marker in workflow
    live_step = workflow.split(marker, 1)[1].split("      - name:", 1)[0]
    assert "github.event_name != 'pull_request'" in live_step
    assert "vars.BIOETL_OBSERVABILITY_PROMETHEUS_URL != ''" in live_step
    assert "--fail-on-degraded-live-review" in live_step


@pytest.mark.architecture
def test_tests_workflow_blocks_touched_metric_changes_on_stale_or_degraded_review() -> (
    None
):
    # Source contracts stay mandatory; committed review freshness belongs to daily.
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["governance-preflight"]["steps"]
    by_name = {step["name"]: step for step in steps}
    checkout = by_name["Checkout code"]
    assert checkout["with"]["fetch-depth"] == 0
    fetch = by_name["Prepare source-governance comparison baseline"]
    assert fetch["run"] == "git fetch --no-tags origin main:refs/remotes/origin/main"
    assert "if" not in fetch
    prefix = "uv run --frozen --no-build python -m scripts.engineering.qa "
    source = by_name["Validate debt-governance fail-fast gates"]
    assert source["run"] == (
        prefix + "report-debt-governance-gates --source-only --check "
        "--changed-from-ref refs/remotes/origin/main"
    )
    assert "if" not in source
    full = by_name["Validate full debt-governance generated evidence"]
    assert full["run"] == (
        prefix + "report-debt-governance-gates --check "
        "--changed-from-ref refs/remotes/origin/main"
    )
    assert full["if"] == "inputs.generated-artifacts"
    assert steps.index(fetch) < steps.index(source) < steps.index(full)
    metric_source = by_name["Dashboard semantic release policy gate (token-free)"]
    assert "if" not in metric_source
    command = metric_source["run"].replace("\\\n", " ")
    assert "report-observability-metric-inventory" in command
    inventory_command = command.split("report-observability-metric-inventory", 1)[
        1
    ].split("uv run", 1)[0]
    assert "--check" in inventory_command.split()
    assert "--typed-observability-views" not in inventory_command


@pytest.mark.architecture
def test_runtime_cardinality_allowlist_entries_require_metadata() -> None:
    payload = yaml.safe_load(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    runtime_allowlist = payload["allowed"]["runtime_cardinality_review_required"]

    assert isinstance(runtime_allowlist, list)
    seen_metrics: set[str] = set()
    for entry in runtime_allowlist:
        assert isinstance(entry, dict), (
            "runtime_cardinality_review_required entries must be structured "
            "mappings with metric ownership metadata"
        )
        metric = str(entry["metric"])
        owner = str(entry["owner"])
        reason = str(entry["reason"])
        review_date = str(entry["review_date"])
        approved_max_series = entry.get("approved_max_series")

        assert metric
        assert owner.startswith("@")
        assert reason.strip()
        assert isinstance(approved_max_series, int) and approved_max_series > 0
        assert date.fromisoformat(review_date) >= POLICY_REVIEW_DATE, (
            "runtime_cardinality_review_required lifecycle exception has expired "
            f"review_date: metric={metric} review_date={review_date}"
        )
        assert metric not in seen_metrics, (
            "runtime_cardinality_review_required must not duplicate metric entries: "
            f"{metric}"
        )
        seen_metrics.add(metric)


@pytest.mark.generated_artifact
@pytest.mark.architecture
def test_runtime_cardinality_evidence_artifact_is_committed_and_governed() -> None:
    """Replayable cardinality evidence artifact must stay materialized."""
    assert EVIDENCE_PATH.exists(), (
        "Missing runtime cardinality evidence artifact: "
        "reports/observability/runtime_cardinality_inventory.json"
    )

    actual = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))
    assert set(actual) >= {
        "declared_metrics",
        "emitted_metrics",
        "runtime_emitters",
        "helper_backed_emitters",
        "runtime_cardinality_review_required",
        "declared_risky_label_review_required",
        "runtime_label_contract_violations",
        "runtime_label_contract_unresolved",
        "runtime_cardinality_evidence",
        "runtime_cardinality_observed_series",
        "runtime_cardinality_threshold_violations",
    }
    for key in (
        "declared_metrics",
        "emitted_metrics",
        "runtime_cardinality_review_required",
        "declared_risky_label_review_required",
        "runtime_label_contract_violations",
        "runtime_label_contract_unresolved",
        "runtime_cardinality_threshold_violations",
    ):
        assert isinstance(actual[key], list), f"{key} must be a list"
        assert actual[key] == sorted(actual[key]), f"{key} must be deterministic"

    runtime_emitters = actual["runtime_emitters"]
    helper_backed_emitters = actual["helper_backed_emitters"]
    alias_emitters = actual.get("alias_emitters", {})
    runtime_cardinality_evidence = actual.get("runtime_cardinality_evidence", {})
    runtime_cardinality_observed_series = actual.get(
        "runtime_cardinality_observed_series",
        {},
    )
    assert isinstance(runtime_emitters, dict)
    assert isinstance(helper_backed_emitters, dict)
    assert isinstance(alias_emitters, dict)
    assert isinstance(runtime_cardinality_evidence, dict)
    assert isinstance(runtime_cardinality_observed_series, dict)
    for metric_name in alias_emitters:
        assert inventory._is_metric_like_alias_name(metric_name), (
            "Alias emitter evidence must contain only Prometheus-style metric names: "
            f"{metric_name!r}"
        )

    allowlist_payload = yaml.safe_load(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    allowlisted_runtime_cardinality = sorted(
        entry["metric"]
        for entry in allowlist_payload["allowed"]["runtime_cardinality_review_required"]
    )
    assert actual["runtime_cardinality_reviewed"] == (
        allowlisted_runtime_cardinality
    ), (
        "Runtime cardinality evidence must stay aligned with the governed "
        "allowlist metadata. Regenerate it with:\n"
        f"{REGENERATION_COMMAND}"
    )
    assert actual["runtime_cardinality_review_required"] == [], (
        "Runtime cardinality review required must contain only unreviewed "
        "multi-emitter candidates. Allowlisted metrics belong in "
        "runtime_cardinality_reviewed. Regenerate it with:\n"
        f"{REGENERATION_COMMAND}"
    )

    expected = _collect_fresh_metric_inventory()
    mismatched_keys = sorted(
        key
        for key in sorted(set(actual) | set(expected))
        if actual.get(key) != expected.get(key)
    )
    assert actual == expected, (
        "Runtime cardinality evidence artifact is stale or inconsistent with the "
        "current static inventory report. Mismatched keys: "
        f"{', '.join(mismatched_keys) if mismatched_keys else '<unknown>'}. "
        "Regenerate it with:\n"
        f"{REGENERATION_COMMAND}"
    )


@pytest.mark.generated_artifact
@pytest.mark.architecture
def test_runtime_cardinality_live_review_artifact_is_release_grade() -> None:
    """Release cardinality review evidence must not rely on local fallback."""
    assert LIVE_REVIEW_PATH.exists(), (
        "Missing live runtime cardinality review artifact: "
        "reports/observability/runtime_cardinality_review.json"
    )

    payload = json.loads(LIVE_REVIEW_PATH.read_text(encoding="utf-8"))

    assert payload["mode"] == "live_review"
    assert payload["status"] == "passed"
    assert payload["local_cardinality_fallback_allowed"] is False
    assert payload["degraded_reasons"] == []
    assert payload["query_errors"] == {}
    assert payload["live_threshold_violations"] == []
    assert payload["static_threshold_violations"] == []


@pytest.mark.architecture
def test_prometheus_endpoint_and_rule_age_have_required_coverage() -> None:
    """Prometheus-owned health evidence must retain source and missing semantics."""
    report = inventory.collect_typed_observability_inventory(ROOT)
    targets = {
        target["ref_id"]: target
        for target in report["typed_targets"]
        if target["dashboard_uid"] == "bioetl-incident-v1"
        and target["panel_id"] == 9102
    }
    for ref_id, metric in (
        ("A", "up"),
        ("C", "bioetl_runtime_required_rule_age_seconds"),
    ):
        assert targets[ref_id]["query_tokens"] == [metric]
        assert targets[ref_id]["coverage_class"] == "required_current"
        assert targets[ref_id]["empty_state"] == "coverage_gap"
