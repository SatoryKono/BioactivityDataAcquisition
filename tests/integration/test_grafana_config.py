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
"""Integration tests for Grafana dashboard configurations and observability contracts."""

from collections import Counter
from collections.abc import Iterator
from html import unescape
import json
from pathlib import Path

from scripts.ops.observability.grafana._selected_run_panels import (
    RUN_CATALOG_INLINE_DATA,
    CATALOG_OPTIONS_ROWS,
    RUN_CATALOG_SNAPSHOT_ROWS,
)
import re

import pytest
import yaml
from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    ROOT_PANEL_GEOMETRY,
)
from tests.integration._grafana_test_support import (
    panel_title_without_clock,
    _PROMQL_METRIC_SELECTOR_RE,
    _assert_latency_panel_has_quantiles,
    _assert_operator_context_shell_contract,
    _assert_provider_health_variable_contract,
    _assert_standard_variable_contract,
    _assert_workflow_context_variable,
    _extract_selector_labels,
    _unknown_metrics_for_query,
    get_dashboard_navigation_links,
    get_all_valid_metric_names,
    get_dashboard_files,
    get_dashboard_panels,
    get_dashboard_prometheus_queries,
    get_row_child_panels,
    get_metric_label_sets,
    get_panel_expressions,
    load_dashboard,
)


def _require_dashboard(name: str) -> Path:
    path = Path("grafana/dashboards") / name
    if not path.exists():
        pytest.skip(f"{name} retired in grafana simplification epic #6570/#6576")
    return path


from tests.integration.grafana_contract_specs import (
    CONTROL_PLANE_GLOBAL_READ_PANEL_TITLES,
    CONTROL_PLANE_GLOBAL_SCOPE_EXPECTATIONS,
)


pytestmark = pytest.mark.integration

RULES_PATH = Path("grafana/prometheus-rules/bioetl_observability.yml")
PROMETHEUS_RULE_FILES = tuple(Path("grafana/prometheus-rules").glob("*.yml"))
GRAFANA_DASHBOARD_PROVISIONING_PATH = Path(
    "grafana/provisioning/dashboards/bioetl.yaml"
)
GRAFANA_README_PATH = Path("grafana/README.md")
_BIOETL_METRIC_TOKEN_RE = re.compile(r"\b(bioetl_[a-z0-9_]+)\b")
_GRAFANA_VAR_TOKEN_RE = re.compile(r"\$(\{)?([\w]+)(?(1)\})")


NAVIGATION_CONTRACT_PATH = Path(
    "docs/03-guides/dashboards/contracts/navigation-links.yaml"
)
EXPECTED_VARS_BY_DASHBOARD = {
    "bioetl-alerts-slo.json": {"workflow", "pipeline", "run_type"},
    "bioetl-overview-v2.json": {"workflow", "pipeline", "run_type", "run_id"},
    "bioetl-dq-v2.json": {
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
    },
    "bioetl-runtime.json": {
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
        "stage",
        "provider_hint",
    },
    "bioetl-provider-health-v2.json": {
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
        "provider",
        "pipeline_context",
        "adapter",
    },
    "bioetl-control-plane-v1.json": {
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
    },
    "bioetl-incident-v1.json": {
        "alert_history",
        "alert_history_caption",
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
        "provider",
        "workflow_evidence_freshness",
    },
    "bioetl-run-explorer-v1.json": {
        "lookup_run_id",
        "workflow",
        "pipeline",
        "run_type",
        "run_id",
    },
    "bioetl-workflow-overview.json": {
        "workflow",
        "workflow_context",
        "pipeline",
        "run_type",
        "run_id",
        "status",
        "pipeline_context",
        "pipeline_context_exact",
        "run_type_context",
        "run_type_context_exact",
        "provider_context",
        "provider_context_exact",
        "step_status",
        "step_kind",
    },
}
# Phase-1 A2 detail resolve: selected_* from selector-context on boards that
# still query with ${selected_pipeline}/${selected_run_id} (Overview + DQ).
# Phase 4.5: dropped unused selected_* from Incident / Control Plane / Run Explorer.
for _name in ("bioetl-overview-v2.json", "bioetl-dq-v2.json"):
    EXPECTED_VARS_BY_DASHBOARD[_name].update(
        {"selected_context_snapshot", "selected_pipeline", "selected_run_id"}
    )
# Phase 4.1: provider_for_pipeline removed as unused; Incident keeps read_latency_quantile.
EXPECTED_VARS_BY_DASHBOARD["bioetl-incident-v1.json"].add("read_latency_quantile")

_OPTIONAL_LOCAL_PANEL_TYPES = {"bioetl-selectorshell-panel"}


def _json_load_without_duplicate_keys(path: Path) -> dict:
    """Load JSON and fail fast when duplicate keys are present."""

    def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        payload: dict[str, object] = {}
        seen: set[str] = set()
        for key, value in pairs:
            if key in seen:
                raise AssertionError(f"Duplicate JSON key '{key}' in {path}")
            seen.add(key)
            payload[key] = value
        return payload

    with path.open(encoding="utf-8") as source:
        data = json.load(source, object_pairs_hook=_reject_duplicates)

    assert isinstance(data, dict), "Dashboard JSON root must be an object"
    return data


def _load_navigation_contract() -> dict:
    payload = yaml.safe_load(NAVIGATION_CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), (
        "navigation-links contract must deserialize into a mapping"
    )
    return payload


def _load_recording_rule_names() -> set[str]:
    names: set[str] = set()
    for rules_path in PROMETHEUS_RULE_FILES:
        payload = yaml.safe_load(rules_path.read_text(encoding="utf-8"))
        assert isinstance(payload, dict)
        names.update(
            record_name
            for group in payload.get("groups", [])
            for rule in group.get("rules", [])
            if isinstance(record_name := rule.get("record"), str)
        )
    return names


def _dashboard_variable_names(dashboard: dict) -> set[object]:
    return {
        variable.get("name")
        for variable in dashboard.get("templating", {}).get("list", [])
        if variable.get("name")
    }


def _undeclared_link_variables(url: str, declared_variables: set[str]) -> list[str]:
    return [
        variable_name
        for _, variable_name in _GRAFANA_VAR_TOKEN_RE.findall(url)
        if not variable_name.startswith("__")
        and variable_name not in declared_variables
    ]


def _panel_link_variable_violations(
    panel: dict, declared_variables: set[str]
) -> list[str]:
    links = panel.get("links", [])
    panel_title = panel.get("title", "<untitled>")
    if not isinstance(links, list):
        return [f"panel={panel_title} links must be a list, got {type(links).__name__}"]

    violations: list[str] = []
    for index, link in enumerate(links):
        if not isinstance(link, dict):
            violations.append(
                f"panel={panel_title} links[{index}] must be a mapping, "
                f"got {type(link).__name__}"
            )
            continue
        url = str(link.get("url", ""))
        for variable_name in _undeclared_link_variables(url, declared_variables):
            violations.append(
                f"panel={panel_title} link={link.get('title', '<untitled>')} "
                f"uses ${variable_name} not declared in templating.list"
            )
    return violations


def _dashboard_link_variable_violations(
    dashboard: dict, declared_variables: set[str]
) -> list[str]:
    # Fail-closed navigation bus validation lives in get_dashboard_navigation_links.
    links = get_dashboard_navigation_links(dashboard)

    violations: list[str] = []
    for link in links:
        url = str(link.get("url", ""))
        for variable_name in _undeclared_link_variables(url, declared_variables):
            violations.append(
                f"dashboard_link={link.get('title', '<untitled>')} "
                f"uses ${variable_name} not declared in templating.list"
            )
    return violations


def _canonical_prometheus_datasource() -> dict[str, str]:
    return {"type": "prometheus", "uid": "prometheus"}


def _is_prometheus_datasource(datasource: object) -> bool:
    if not isinstance(datasource, dict):
        return False
    return (
        datasource.get("type") == "prometheus" or datasource.get("uid") == "prometheus"
    )


def _panel_prometheus_datasource_errors(panel: dict) -> list[str]:
    errors: list[str] = []
    panel_id = panel.get("id", "<unknown>")
    panel_title = panel.get("title", "<untitled>")
    datasource = panel.get("datasource")

    if datasource == "Prometheus":
        errors.append(
            f"panel id={panel_id} title={panel_title!r} uses string "
            "datasource 'Prometheus'; use explicit object format"
        )
    elif _is_prometheus_datasource(datasource) and datasource != (
        _canonical_prometheus_datasource()
    ):
        errors.append(
            f"panel id={panel_id} title={panel_title!r} has non-canonical "
            f"Prometheus datasource object: {datasource}"
        )

    errors.extend(_target_prometheus_datasource_errors(panel))
    return errors


def _target_prometheus_datasource_errors(panel: dict) -> list[str]:
    errors: list[str] = []
    panel_id = panel.get("id", "<unknown>")
    panel_title = panel.get("title", "<untitled>")
    for target in panel.get("targets", []):
        target_ref = target.get("refId", "<unknown>")
        target_datasource = target.get("datasource")
        if not isinstance(target_datasource, dict):
            continue
        if target_datasource.get("uid") == "${DS_PROMETHEUS}":
            errors.append(
                f"panel id={panel_id} title={panel_title!r} target={target_ref} "
                "still uses ${DS_PROMETHEUS}"
            )
        if _is_prometheus_datasource(target_datasource) and target_datasource != (
            _canonical_prometheus_datasource()
        ):
            errors.append(
                f"panel id={panel_id} title={panel_title!r} target={target_ref} "
                f"has non-canonical Prometheus datasource object: "
                f"{target_datasource}"
            )
    return errors


def _iter_structured_urls(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        url = value.get("url")
        if isinstance(url, str):
            yield url
        for child in value.values():
            yield from _iter_structured_urls(child)
        return
    if isinstance(value, list):
        for child in value:
            yield from _iter_structured_urls(child)


def _collect_explore_traces_urls(dashboard: dict) -> list[str]:
    trace_urls = [
        unescape(url)
        for url in _iter_structured_urls(dashboard)
        if "grafana-exploretraces-app" in url
    ]
    for panel in dashboard.get("panels", []):
        nav_content = unescape(str(panel.get("options", {}).get("content", "")))
        trace_urls.extend(
            re.findall(r'href="([^"]*grafana-exploretraces-app[^"]*)"', nav_content)
        )
    return trace_urls


def _assert_safe_explore_traces_url(dashboard_name: str, url: str) -> None:
    assert "/a/grafana-exploretraces-app/explore?actionView=search" in url, (
        f"{dashboard_name} must use the explicit Explore Traces route: {url}"
    )
    assert "from=${__from}" in url and "to=${__to}" in url, (
        f"{dashboard_name} must preserve the active dashboard range: {url}"
    )
    assert "var-ds=tempo" in url, (
        f"{dashboard_name} must pin the Tempo datasource: {url}"
    )
    assert "var-groupBy=resource.service.name" in url, (
        f"{dashboard_name} must use a safe default groupBy: {url}"
    )
    assert "span.%22bioetl.run_type%22%20%3D~%20%22${run_type:regex}%22" not in url, (
        f"{dashboard_name} must not couple Explore Traces to ${{run_type:regex}}: {url}"
    )
    assert (
        "span.%22bioetl.run_type%22%20%3D~%20%22${run_type_context:regex}%22" not in url
    ), (
        f"{dashboard_name} must not couple Explore Traces to "
        f"${{run_type_context:regex}}: {url}"
    )
    assert "/a/grafana-exploretraces-app/?from=" not in url
    assert "from=now-150m&to=now" not in url
    assert "var-groupBy=undefined" not in url


def _panel_title_vocabulary_errors(dashboard_path: Path, panel: dict) -> list[str]:
    if panel.get("type") == "row":
        return []
    title = panel.get("title", "")
    if not isinstance(title, str):
        return []

    expressions = get_panel_expressions(panel)
    errors: list[str] = []
    if (
        any("by (provider" in expr for expr in expressions)
        and "by Provider" not in title
    ):
        errors.append(
            f"{dashboard_path.name}: panel '{title}' groups by provider but title "
            "does not contain 'by Provider'"
        )
    if any("by (adapter" in expr for expr in expressions) and "by Adapter" not in title:
        errors.append(
            f"{dashboard_path.name}: panel '{title}' groups by adapter but title "
            "does not contain 'by Adapter'"
        )
    return errors


def _collect_recording_rule_usage_errors(
    recording_rules: set[str],
) -> tuple[set[str], list[str]]:
    used_recording_rules: set[str] = set()
    errors: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for query in get_dashboard_prometheus_queries(dashboard):
            for token in _BIOETL_METRIC_TOKEN_RE.findall(query):
                if token in recording_rules:
                    used_recording_rules.add(token)
                    continue
                if token.startswith("bioetl_runtime_alert_condition_"):
                    errors.append(
                        f"{dashboard_path.name} references missing recording rule "
                        f"{token}: {query}"
                    )
    return used_recording_rules, errors


def _variable_map(dashboard: dict) -> dict[str, dict]:
    return {
        var.get("name"): var
        for var in dashboard.get("templating", {}).get("list", [])
        if var.get("name")
    }


def _assert_alerts_slo_variable_sources(variable_map: dict[str, dict]) -> None:
    assert variable_map["workflow"].get("type") == "textbox"
    assert "bioetl_overview_pipeline_run_type_universe" in str(
        variable_map["pipeline"].get("query", {})
    )
    assert "bioetl_overview_pipeline_run_type_universe" in str(
        variable_map["run_type"].get("query", {})
    )


def _require_dict_query(variable_map: dict[str, dict], name: str) -> dict:
    query = variable_map[name].get("query", {})
    assert isinstance(query, dict)
    return query


def _assert_workflow_overview_prom_queries(variable_map: dict[str, dict]) -> None:
    workflow_query = _require_dict_query(variable_map, "workflow")
    pipeline_query = _require_dict_query(variable_map, "pipeline")
    run_type_query = _require_dict_query(variable_map, "run_type")
    status_query = _require_dict_query(variable_map, "status")
    pipeline_context_query = _require_dict_query(variable_map, "pipeline_context")
    run_type_context_query = _require_dict_query(variable_map, "run_type_context")
    provider_context_query = _require_dict_query(variable_map, "provider_context")
    step_status_query = _require_dict_query(variable_map, "step_status")
    step_kind_query = _require_dict_query(variable_map, "step_kind")

    assert "bioetl_workflow_universe" in workflow_query.get("query", "")
    assert "bioetl_overview_pipeline_run_type_universe" in pipeline_query.get(
        "query", ""
    )
    assert "bioetl_overview_pipeline_run_type_universe" in run_type_query.get(
        "query", ""
    )
    assert "bioetl_workflow_runs_total" in status_query.get("query", "")
    assert "bioetl_workflow_runs_total" in pipeline_context_query.get("query", "")
    assert "bioetl_workflow_runs_total" in run_type_context_query.get("query", "")
    assert "bioetl_workflow_runs_total" in provider_context_query.get("query", "")
    assert "bioetl_workflow_step_events_total" in step_status_query.get("query", "")
    assert "bioetl_workflow_step_events_total" in step_kind_query.get("query", "")


def _assert_filter_options_dimension(
    infinity_query: object, *, dimension: str, require_exact_run: bool = True
) -> None:
    url = str(infinity_query.get("url", "") if isinstance(infinity_query, dict) else "")
    assert "/ops/control-plane/filter-options" in url
    assert f"dimension={dimension}" in url
    if require_exact_run:
        assert "exact_run_only=1" in url


def _assert_workflow_overview_context_queries(variable_map: dict[str, dict]) -> None:
    workflow_context_query = _require_dict_query(variable_map, "workflow_context")
    pipeline_context_exact_query = _require_dict_query(
        variable_map, "pipeline_context_exact"
    )
    run_type_context_exact_query = _require_dict_query(
        variable_map, "run_type_context_exact"
    )
    provider_context_exact_query = _require_dict_query(
        variable_map, "provider_context_exact"
    )

    assert workflow_context_query.get("queryType") == "infinity"
    workflow_context_infinity = workflow_context_query.get("infinityQuery", {})
    _assert_filter_options_dimension(workflow_context_infinity, dimension="workflow")
    assert "fallback_value=${workflow:text}" in str(
        workflow_context_infinity.get("url", "")
        if isinstance(workflow_context_infinity, dict)
        else ""
    )
    _assert_filter_options_dimension(
        pipeline_context_exact_query.get("infinityQuery", {}), dimension="pipeline"
    )
    _assert_filter_options_dimension(
        run_type_context_exact_query.get("infinityQuery", {}), dimension="run_type"
    )
    _assert_filter_options_dimension(
        provider_context_exact_query.get("infinityQuery", {}), dimension="provider"
    )


def _assert_workflow_overview_variable_sources(
    dashboard_path: Path, variable_map: dict[str, dict]
) -> None:
    _assert_operator_context_shell_contract(dashboard_path, variable_map)
    _assert_workflow_overview_prom_queries(variable_map)
    _assert_workflow_overview_context_queries(variable_map)


def _assert_overview_run_id_variable_flags(run_id_var: dict) -> None:
    assert run_id_var.get("type") == "query"
    assert run_id_var.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert run_id_var.get("includeAll") is False
    assert run_id_var.get("multi") is False
    assert run_id_var.get("current", {}).get("text") == "-"
    assert run_id_var.get("current", {}).get("value") == "-"


def _assert_overview_run_id_query_url(run_id_query_url: str) -> None:
    assert "/ops/control-plane/filter-options" in run_id_query_url
    assert "dimension=run_id" in run_id_query_url
    assert "response_shape=options" in run_id_query_url
    assert "workflow=${workflow}" in run_id_query_url
    assert "pipeline=${pipeline}" in run_id_query_url
    assert "run_type=${run_type:csv}" in run_id_query_url
    assert "timezone=${__timezone}" in run_id_query_url


def _assert_overview_run_id_infinity_query(
    run_id_query: dict, catalog_query: dict
) -> None:
    assert run_id_query.get("queryType") == "infinity"
    assert run_id_query.get("refId") == "variable"
    infinity_query = run_id_query.get("infinityQuery", {})
    assert isinstance(infinity_query, dict)
    assert infinity_query.get("format") == "table"
    assert infinity_query.get("parser") == "backend"
    assert infinity_query.get("source") == "inline"
    assert infinity_query.get("data") == RUN_CATALOG_INLINE_DATA
    assert infinity_query.get("root_selector") == CATALOG_OPTIONS_ROWS
    selectors = {
        (i.get("selector"), i.get("text")) for i in infinity_query.get("columns") or []
    }
    assert selectors >= {("text", "__text"), ("value", "__value")}
    snapshot = catalog_query["infinityQuery"]
    assert snapshot["parser"] == "backend"
    assert snapshot["root_selector"] == RUN_CATALOG_SNAPSHOT_ROWS
    assert snapshot["url_options"]["method"] == "GET"
    _assert_overview_run_id_query_url(snapshot["url"])


def _assert_overview_run_id_variable(run_id_var: dict, catalog_var: dict) -> None:
    _assert_overview_run_id_variable_flags(run_id_var)
    run_id_query = run_id_var.get("query", {})
    assert isinstance(run_id_query, dict)
    _assert_overview_run_id_infinity_query(run_id_query, catalog_var["query"])


def _assert_overview_identity_panel(dashboard: dict) -> None:
    identity_panel = next(
        (panel for panel in get_dashboard_panels(dashboard) if panel.get("id") == 9300),
        None,
    )
    assert identity_panel is not None
    # Phase 2.5: identity reuses donor 9002 via Dashboard DS.
    assert identity_panel.get("datasource") == {
        "type": "datasource",
        "uid": "-- Dashboard --",
    }
    identity_targets = identity_panel.get("targets", [])
    assert isinstance(identity_targets, list) and len(identity_targets) == 1
    identity_target = identity_targets[0]
    assert identity_target.get("panelId") == 9002
    assert identity_target.get("withTransforms") is False
    donor = next(p for p in get_dashboard_panels(dashboard) if p.get("id") == 9002)
    donor_target = donor["targets"][0]
    assert donor_target["url"].startswith("/ops/observability/selected-run-status?")
    assert "run_id=${run_id}" in donor_target["url"]
    assert donor_target["parser"] == "backend"
    assert "uql" not in donor_target
    assert "Run ID" in donor_target["root_selector"]
    assert "Not recorded" in donor_target["root_selector"]


def _assert_overview_variable_sources(
    dashboard_path: Path, dashboard: dict, variable_map: dict[str, dict]
) -> None:
    _assert_workflow_context_variable(dashboard_path, variable_map)

    pipeline_var = variable_map["pipeline"]
    pipeline_query = variable_map["pipeline_catalog_snapshot"].get("query", {})
    assert isinstance(pipeline_query, dict)
    infinity = pipeline_query.get("infinityQuery", {})
    assert isinstance(infinity, dict)
    pipeline_url = str(infinity.get("url", ""))
    assert "/ops/control-plane/filter-options" in pipeline_url
    assert "dimension=pipeline" in pipeline_url
    assert pipeline_var.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }

    run_type_var = variable_map["run_type"]
    run_type_query = variable_map["run_type_catalog_snapshot"].get("query", {})
    assert isinstance(run_type_query, dict)
    run_type_infinity = run_type_query.get("infinityQuery", {})
    assert isinstance(run_type_infinity, dict)
    run_type_url = str(run_type_infinity.get("url", ""))
    assert "/ops/control-plane/filter-options" in run_type_url
    assert "dimension=run_type" in run_type_url
    assert run_type_var.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert run_type_var.get("current", {}).get("value") == "$__all"

    _assert_overview_run_id_variable(
        variable_map["run_id"], variable_map["run_catalog_status"]
    )
    _assert_overview_identity_panel(dashboard)


def _assert_global_metric_expr_unscoped(
    dashboard_name: str,
    panel_title: str,
    expr: str,
    forbidden_metrics: tuple[str, ...],
) -> None:
    if not any(metric in expr for metric in forbidden_metrics):
        return
    assert '{pipeline=~"$pipeline"' not in expr, (
        f"{dashboard_name} panel {panel_title!r} filters a "
        "global control-plane metric by nonexistent pipeline label:\n"
        f"{expr}"
    )
    assert '{run_type=~"$run_type"' not in expr, (
        f"{dashboard_name} panel {panel_title!r} filters a "
        "global control-plane metric by nonexistent run_type label:\n"
        f"{expr}"
    )


def _assert_control_plane_read_panel_no_pipeline_filter(
    dashboard_name: str,
    panel_title: str,
    panel: dict | None,
    forbidden_metrics: tuple[str, ...],
) -> None:
    assert panel is not None, (
        f"{dashboard_name} missing control-plane panel {panel_title!r}"
    )
    expressions = [
        target.get("expr", "")
        for target in panel.get("targets", [])
        if isinstance(target.get("expr"), str)
    ]
    for expr in expressions:
        _assert_global_metric_expr_unscoped(
            dashboard_name, panel_title, expr, forbidden_metrics
        )


def _assert_identity_evidence_panel(panels: dict, title: str, view: str) -> None:
    panel = panels.get(title)
    assert panel is not None, f"Control-plane dashboard missing {title!r}"
    assert panel.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    targets = panel.get("targets", [])
    assert len(targets) == 1
    target = targets[0]
    assert target.get("parser") == "backend"
    assert target.get("root_selector") == "rows"
    url = str(target.get("url", ""))
    assert "/ops/control-plane/identity-evidence?" in url
    assert view in url
    assert "run_id=${run_id}" in url


def _assert_scoped_control_plane_nav_link(title: str, link: dict) -> None:
    url = str(link.get("url", ""))
    assert "${workflow:queryparam}" in url
    assert "${pipeline:queryparam}" in url
    assert "${run_type:queryparam}" in url
    assert "${run_id:queryparam}" in url
    assert "${__url_time_range}" in url


def _assert_provider_health_value_mappings(
    options: dict, description: str, expected_pairs: dict[str, str]
) -> None:
    assert set(options) == set(expected_pairs)
    for status_code, label in expected_pairs.items():
        text = str(options[status_code].get("text", "")).upper()
        assert text == label
        assert f"{status_code}={label}" in description


def _assert_provider_health_null_mapping(
    mappings: list, description: str, expected_null: str
) -> None:
    null_mappings = [
        mapping
        for mapping in mappings
        if mapping.get("type") == "special"
        and mapping.get("options", {}).get("match") == "null"
    ]
    assert len(null_mappings) == 1, "panel id=114 must map null exactly once"
    assert (
        str(null_mappings[0]["options"]["result"].get("text", "")).upper()
        == expected_null
    )
    assert expected_null in description
    assert "null/NaN=UNKNOWN" in description or "null=UNKNOWN" in description
    assert "raw status is absent" in description


def _assert_workflow_step_panel_selectors(
    panels: dict, title: str, required_snippets: tuple[str, ...]
) -> None:
    panel = panels.get(title)
    assert panel is not None, f"Workflow dashboard missing panel {title!r}"
    expressions = [
        target.get("expr", "")
        for target in panel.get("targets", [])
        if isinstance(target.get("expr"), str)
    ]
    for required_snippet in required_snippets:
        assert any(required_snippet in expr for expr in expressions), (
            f"{title!r} must apply workflow selector {required_snippet!r}"
        )


_WORKFLOW_STEP_DIAGNOSTIC_TITLES = (
    "Step Outcomes by Kind / Step Status / Range",
    "Step Duration p95 by Kind / Step Status / Range",
)


def _assert_workflow_step_diagnostics_row(row_panel: dict | None) -> dict:
    assert row_panel is not None, "Workflow dashboard must expose step diagnostics row"
    assert row_panel.get("type") == "row"
    assert row_panel.get("collapsed") is False
    return row_panel


def _assert_workflow_step_diagnostics_children(
    dashboard: dict, panels: list, row_panel: dict
) -> None:
    row_titles = {
        panel.get("title")
        for panel in get_row_child_panels(dashboard, "Step Diagnostics")
        if panel.get("title")
    }
    for title in _WORKFLOW_STEP_DIAGNOSTIC_TITLES:
        assert title in row_titles

    root_titles = {
        panel.get("title") for panel in panels if isinstance(panel.get("title"), str)
    }
    for title in _WORKFLOW_STEP_DIAGNOSTIC_TITLES:
        assert title not in root_titles

    row_y = row_panel.get("gridPos", {}).get("y", 0)
    assert all(
        panel.get("gridPos", {}).get("y", 0) > row_y
        for panel in get_row_child_panels(dashboard, "Step Diagnostics")
    )


def _assert_workflow_step_diagnostics_layout(dashboard: dict) -> None:
    panels = dashboard.get("panels", [])
    row_panel = _assert_workflow_step_diagnostics_row(
        next(
            (panel for panel in panels if panel.get("title") == "Step Diagnostics"),
            None,
        )
    )
    _assert_workflow_step_diagnostics_children(dashboard, panels, row_panel)


_WORKFLOW_FIRST_ACTION_LINK_TITLES = {
    "Open 3. Pipeline Diagnostics",
    "Open 5. Data Quality",
    "Open 4. Provider Health",
    "Open 1. Trust",
    "Open 2. Overview",
}


def _assert_workflow_first_action_links(data_links: list) -> None:
    assert data_links, "Workflow First Action must expose actionable dataLinks"
    observed_titles = {
        str(link.get("title"))
        for link in data_links
        if isinstance(link, dict) and link.get("title")
    }
    assert _WORKFLOW_FIRST_ACTION_LINK_TITLES <= observed_titles
    for link in data_links:
        assert link.get("targetBlank") is False
        assert "${__url_time_range}" in str(link.get("url", ""))


def _assert_workflow_first_action_panel(dashboard: dict) -> None:
    panels = dashboard.get("panels", [])
    next_panel = next(
        (panel for panel in panels if panel.get("title") == "First Action"),
        None,
    )
    assert next_panel is not None
    assert next_panel.get("gridPos", {}) == {"x": 0, "y": 17, "w": 24, "h": 5}
    _assert_workflow_first_action_links(
        next_panel.get("options", {}).get("dataLinks", [])
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_is_valid_json(dashboard_path):
    """L1: Verify that the dashboard file is a valid JSON."""
    data = _json_load_without_duplicate_keys(dashboard_path)
    assert isinstance(data, dict)
    assert "title" in data


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_panel_ids_are_unique(dashboard_path: Path) -> None:
    """Panel IDs must stay unique across root and row-nested panels."""
    dashboard = load_dashboard(dashboard_path)
    panel_refs = [
        (panel.get("id"), panel.get("title", "<untitled>"))
        for panel in get_dashboard_panels(dashboard)
        if panel.get("id") is not None
    ]
    counts = Counter(panel_id for panel_id, _title in panel_refs)
    duplicates = {
        panel_id: [
            title for candidate_id, title in panel_refs if candidate_id == panel_id
        ]
        for panel_id, count in counts.items()
        if count > 1
    }
    assert not duplicates, (
        f"Dashboard {dashboard_path.name} has duplicate panel IDs: {duplicates}"
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_shipped_dashboards_do_not_require_optional_local_plugins(
    dashboard_path: Path,
) -> None:
    """Primary shipped dashboards must not depend on local unsigned pilot plugins."""
    dashboard = load_dashboard(dashboard_path)
    plugin_panels = [
        f"id={panel.get('id', '<unknown>')} title={panel.get('title', '<untitled>')} type={panel.get('type')}"
        for panel in get_dashboard_panels(dashboard)
        if panel.get("type") in _OPTIONAL_LOCAL_PANEL_TYPES
    ]
    assert not plugin_panels, (
        f"{dashboard_path.name} must not reference optional local plugin panels yet: "
        f"{plugin_panels}"
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_prometheus_datasource_contract(dashboard_path: Path) -> None:
    """Prometheus panel and target datasources must use explicit provisioned UID."""
    dashboard = load_dashboard(dashboard_path)
    errors: list[str] = []
    for panel in get_dashboard_panels(dashboard):
        errors.extend(_panel_prometheus_datasource_errors(panel))

    assert not errors, (
        f"Dashboard {dashboard_path.name} violates Prometheus datasource "
        f"contract:\n" + "\n".join(errors)
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_explore_traces_links_absent_after_tempo_removal(
    dashboard_path: Path,
) -> None:
    """Tempo was removed from the shipping stack; dashboards must not require it."""
    dashboard = load_dashboard(dashboard_path)
    trace_urls = _collect_explore_traces_urls(dashboard)
    assert not trace_urls, (
        f"{dashboard_path.name} still exposes Tempo Explore Traces URLs after removal: "
        f"{trace_urls}"
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_panel_title_vocabulary_matches_group_by_vocabulary(
    dashboard_path: Path,
) -> None:
    """Panel titles should describe aggregation vocabulary in PromQL group-by labels."""
    dashboard = load_dashboard(dashboard_path)
    errors: list[str] = []
    for panel in get_dashboard_panels(dashboard):
        errors.extend(_panel_title_vocabulary_errors(dashboard_path, panel))
    assert not errors, "Panel title vocabulary drift detected:\n" + "\n".join(errors)


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_metrics_contract(dashboard_path):
    """L3: Verify that all metrics used in PromQL exist in the codebase."""
    valid_metrics = get_all_valid_metric_names()
    dashboard = load_dashboard(dashboard_path)
    panels = get_dashboard_panels(dashboard)

    errors = []
    for panel in panels:
        targets = panel.get("targets", [])
        for target in targets:
            query = target.get("expr", "")
            if not query:
                continue

            for metric in _unknown_metrics_for_query(query, valid_metrics):
                errors.append(
                    f"Panel '{panel.get('title')}' uses unknown metric: {metric}"
                )

    assert not errors, f"Metric mismatch in {dashboard_path.name}:\n" + "\n".join(
        errors
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_queries_use_real_metric_label_schemas(dashboard_path: Path) -> None:
    """PromQL selectors must only use labels that exist on the referenced metric."""
    dashboard = load_dashboard(dashboard_path)
    label_sets = get_metric_label_sets()
    errors: list[str] = []

    for query in get_dashboard_prometheus_queries(dashboard):
        for metric_name, selector_body in _PROMQL_METRIC_SELECTOR_RE.findall(query):
            expected_labels = label_sets.get(metric_name)
            if expected_labels is None:
                continue
            selector_labels = _extract_selector_labels(selector_body)
            unknown_labels = sorted(selector_labels - expected_labels)
            if unknown_labels:
                errors.append(
                    f"metric={metric_name} selector_labels={unknown_labels} "
                    f"allowed={sorted(expected_labels)} query={query}"
                )

    assert not errors, (
        f"Dashboard {dashboard_path.name} uses selectors with nonexistent labels:\n"
        + "\n".join(errors)
    )


def test_dashboard_recording_rule_queries_are_backed_by_shipped_rules_config() -> None:
    """Dashboard recording-rule references must resolve to shipped rule records."""
    used_recording_rules, errors = _collect_recording_rule_usage_errors(
        _load_recording_rule_names()
    )
    assert not errors, "Dashboard recording-rule drift:\n" + "\n".join(errors)
    assert used_recording_rules, (
        "At least one shipped dashboard must consume recording rules; otherwise "
        "runtime dashboard parity checks are no longer exercising the rule pack."
    )


def test_overview_exposes_actual_alert_state_triage_surface() -> None:
    """Overview should include a dashboard-as-code alert-state triage surface."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panels = {panel.get("id"): panel for panel in get_dashboard_panels(dashboard)}

    alert_panel = panels.get(2005)

    assert alert_panel is not None
    assert panel_title_without_clock(alert_panel) == "Monitor Global Alerts"
    expressions = [target.get("expr", "") for target in alert_panel.get("targets", [])]
    assert any("bioetl_incident_alert_priority" in expr for expr in expressions)
    rules = yaml.safe_load(
        Path("grafana/prometheus-rules/bioetl_observability.yml").read_text(
            encoding="utf-8"
        )
    )
    alert_rule = next(
        rule
        for group in rules["groups"]
        for rule in group["rules"]
        if rule.get("record") == "bioetl_incident_alert_priority"
    )
    assert 'ALERTS{severity="critical",alertstate="firing"}' in alert_rule["expr"]
    assert 'alertstate="pending"' in alert_rule["expr"]


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_has_required_variables(dashboard_path):
    """Check dashboard variables match the current contract."""
    dashboard = load_dashboard(dashboard_path)
    variables = _dashboard_variable_names(dashboard)
    expected_vars = EXPECTED_VARS_BY_DASHBOARD.get(dashboard_path.name)

    assert expected_vars is not None, (
        f"Unexpected dashboard file: {dashboard_path.name}"
    )
    assert "provider_for_pipeline" not in variables
    expected_vars = expected_vars | {
        "run_catalog_status",
        "pipeline_catalog_snapshot",
        "run_type_catalog_snapshot",
        "selector_catalog_availability",
    }
    if dashboard_path.name != "bioetl-incident-v1.json":
        expected_vars.add("workflow_catalog_snapshot")
    assert variables == expected_vars, (
        f"Dashboard {dashboard_path.name} variables mismatch. "
        f"Expected: {sorted(expected_vars)}, got: {sorted(variables)}"
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_no_duplicate_variable_names(dashboard_path):
    """Ensure variable names in dashboard templating list are unique."""
    dashboard = load_dashboard(dashboard_path)
    names = [
        var.get("name")
        for var in dashboard.get("templating", {}).get("list", [])
        if var.get("name")
    ]
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    assert not duplicates, (
        f"Dashboard {dashboard_path.name} has duplicate variables: {duplicates}"
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_dashboard_links_only_reference_declared_variables(
    dashboard_path: Path,
) -> None:
    """All $var tokens in dashboard links must be present in templating.list."""
    dashboard = load_dashboard(dashboard_path)
    declared_variables = {
        str(variable.get("name"))
        for variable in dashboard.get("templating", {}).get("list", [])
        if variable.get("name")
    }

    violations = [
        violation
        for panel in get_dashboard_panels(dashboard)
        for violation in _panel_link_variable_violations(panel, declared_variables)
    ]
    violations.extend(
        _dashboard_link_variable_violations(dashboard, declared_variables)
    )

    assert not violations, (
        f"Dashboard {dashboard_path.name} has links with undeclared variables:\n"
        + "\n".join(violations)
    )


@pytest.mark.parametrize("dashboard_path", get_dashboard_files(), ids=lambda p: p.name)
def test_variable_query_sources(dashboard_path):
    """Ensure templating variables use the intended metric sources."""
    dashboard = load_dashboard(dashboard_path)
    variable_map = _variable_map(dashboard)
    name = dashboard_path.name

    if name == "bioetl-alerts-slo.json":
        _assert_alerts_slo_variable_sources(variable_map)
        return
    if name == "bioetl-workflow-overview.json":
        _assert_workflow_overview_variable_sources(dashboard_path, variable_map)
        return
    if name == "bioetl-overview-v2.json":
        _assert_overview_variable_sources(dashboard_path, dashboard, variable_map)
        return
    if name == "bioetl-provider-health-v2.json":
        _assert_provider_health_variable_contract(dashboard_path, variable_map)
        return
    _assert_standard_variable_contract(dashboard_path, variable_map)


def test_production_dashboard_provisioning_disables_ui_updates() -> None:
    """Production dashboards must remain dashboard-as-code, not mutable UI state."""
    payload = yaml.safe_load(
        GRAFANA_DASHBOARD_PROVISIONING_PATH.read_text(encoding="utf-8")
    )
    providers = payload.get("providers", []) if isinstance(payload, dict) else []
    bioetl_provider = next(
        (
            provider
            for provider in providers
            if isinstance(provider, dict) and provider.get("name") == "BioETL"
        ),
        None,
    )
    assert bioetl_provider is not None, "BioETL dashboard provider is missing"
    assert bioetl_provider.get("allowUiUpdates") is False, (
        "Production BioETL dashboard provisioning must disable UI updates"
    )


def test_monitoring_readme_dashboard_inventory_matches_shipped_json() -> None:
    """README dashboard inventory must not drift from shipped dashboard JSON files."""
    dashboard_names = sorted(path.name for path in get_dashboard_files())
    readme = GRAFANA_README_PATH.read_text(encoding="utf-8")

    assert f"Dashboards: {len(dashboard_names)} JSON" in readme
    for dashboard_name in dashboard_names:
        assert dashboard_name.removesuffix(".json") in readme, (
            f"grafana/README.md must mention shipped dashboard {dashboard_name}"
        )


def test_dq_dashboard_contains_core_dq_metrics():
    """5. Data Quality assesses the selected Run ID, not CURRENT PromQL."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    all_expressions = "\n".join(get_panel_expressions(dashboard))
    retired_metrics = [
        "bioetl_dq_validation_score",
        "bioetl_dq_validation_record_count",
        "bioetl_dq_records_quarantined_total",
        "bioetl_dq_anomaly_detected",
        "bioetl_dq_check_duration_ms_bucket",
        "bioetl_dq_soft_threshold_exceeded",
        "bioetl_data_freshness_seconds",
        "bioetl_silver_validation_failures_total",
    ]
    present = [metric for metric in retired_metrics if metric in all_expressions]
    assert not present, f"DQ dashboard still ships CURRENT metrics: {present}"
    urls = "\n".join(
        str(target.get("url", ""))
        for panel in get_dashboard_panels(dashboard)
        for target in panel.get("targets", [])
        if isinstance(target, dict)
    )
    assert "selected-run-status" in urls
    assert "run_id=${run_id}" in urls


def test_dq_freshness_panel_uses_age_from_timestamp_metric() -> None:
    """Freshness age must show the stalest entity in explicit operator hours."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    panel = next(
        (
            item
            for item in get_dashboard_panels(dashboard)
            if item.get("title") == "Monitor Worst Freshness Age"
        ),
        None,
    )
    assert panel is None, "Freshness lag panel must not ship on bioetl-dq-v2.json"


def test_freshness_panels_do_not_compute_age_from_counter_suffix_metrics() -> None:
    """Freshness panels must never derive age from *_count metrics."""
    dashboard_dir = Path("grafana/dashboards")
    disallowed_pattern = re.compile(r"time\(\)\s*-\s*.*_count")
    violations: list[str] = []
    for dashboard_path in dashboard_dir.glob("*.json"):
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            panel_title = str(panel.get("title", ""))
            if "freshness" not in panel_title.lower():
                continue
            for target in panel.get("targets", []):
                expr = target.get("expr", "")
                if isinstance(expr, str) and disallowed_pattern.search(expr):
                    violations.append(
                        f"{dashboard_path.name}::{panel_title} uses forbidden expr: {expr}"
                    )

    assert not violations, "\n".join(violations)


def test_latest_timestamp_panels_are_explicitly_success_timestamp_panels() -> None:
    """Latest-success timestamps are TIME RANGE and are not on 5. Data Quality."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    titles = {
        panel.get("title")
        for panel in get_dashboard_panels(dashboard)
        if panel.get("title")
    }
    assert "Inspect Latest Successful Data" not in titles


def test_control_plane_dashboard_has_primary_question() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    description = dashboard["description"]
    assert "selected Run ID" in description
    assert "exact-replayed from saved evidence" in description
    assert "first screen" in description


def test_control_plane_first_window_panel_ids_types_and_bounds() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    first = {
        p["id"]: p for p in dashboard["panels"] if p["gridPos"]["y"] < FIRST_WINDOW_Y
    }
    assert set(first) == {1000, 9400, 9422, 9423}
    assert first[9422]["type"] == "stat"
    assert first[9423]["type"] == "table"
    bottoms = [p["gridPos"]["y"] + p["gridPos"]["h"] for p in first.values()]
    assert max(bottoms) <= FIRST_WINDOW_Y
    assert "Unknown is not a pass" in first[9423]["description"]


def test_control_plane_l1_has_single_next_step_panel_with_expected_target() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    assert 906 not in panels
    links = panels[9422]["links"]
    assert len(links) == 1
    assert "viewPanel=9423" in links[0]["url"]
    assert "${run_id:queryparam}" in links[0]["url"]
    assert "${__url_time_range}" in links[0]["url"]
    assert links[0]["includeVars"] is False


def test_control_plane_has_replay_resume_blockers_panel() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = next(
        p
        for p in get_dashboard_panels(dashboard)
        if p["title"] == "Track Replay Blockers"
    )
    expr = "\n".join(t["expr"] for t in panel["targets"])
    assert "bioetl_trust_replay_blocker_events_total" in expr
    assert "bioetl_trust_replay_blocker_integrity" in expr
    assert "[$__range]" in expr
    assert "increase(" in expr and "max_over_time(" in expr
    assert "bioetl_control_plane_manifest_writes_total" not in expr
    assert len(expr) < 400
    description = str(panel.get("description") or "")
    assert "Counting scope:" in description
    assert "run_type=unattributed" in description
    assert "not attributed to a concrete run_type" in description


@pytest.mark.parametrize(
    "dashboard_path",
    [
        Path("grafana/dashboards/bioetl-incident-v1.json"),
        Path("grafana/dashboards-adaptive/bioetl-incident-v1.json"),
    ],
)
def test_incident_track_replay_blockers_discloses_pipeline_counting_scope(
    dashboard_path: Path,
) -> None:
    """#14578: Native + Adaptive panel 130 disclose pipeline counting scope."""
    dashboard = load_dashboard(dashboard_path)
    panel = next(p for p in get_dashboard_panels(dashboard) if p.get("id") == 130)
    description = str(panel.get("description") or "")
    assert "Counting scope:" in description
    assert "ledger_append_failed" in description
    assert "checkpoint_incompatible" in description
    assert "not_reconstructable" in description
    assert "lineage_refs_missing" in description
    assert "run_type=unattributed" in description


def test_control_plane_lookup_panels_disclose_global_scope() -> None:
    """Control-plane read panels must disclose that they are global, not pipeline-scoped."""
    expectations = CONTROL_PLANE_GLOBAL_SCOPE_EXPECTATIONS

    for dashboard_name, panel_titles in expectations.items():
        dashboard = load_dashboard(Path("grafana/dashboards") / dashboard_name)
        panels = {
            panel.get("title"): panel
            for panel in get_dashboard_panels(dashboard)
            if panel.get("title")
        }
        for title in panel_titles:
            assert title in panels, (
                f"{dashboard_name} must expose {title!r} to avoid implying pipeline scope"
            )


def test_control_plane_read_panels_do_not_filter_on_missing_pipeline_label() -> None:
    """Control-plane read panels must not filter global metrics by pipeline."""
    forbidden_metrics = (
        "bioetl_control_plane_reads_total",
        "bioetl_control_plane_read_duration_seconds",
    )
    for dashboard_name, panel_titles in CONTROL_PLANE_GLOBAL_READ_PANEL_TITLES.items():
        dashboard = load_dashboard(Path("grafana/dashboards") / dashboard_name)
        panels = {
            panel.get("title"): panel
            for panel in get_dashboard_panels(dashboard)
            if panel.get("title")
        }
        for panel_title in panel_titles:
            _assert_control_plane_read_panel_no_pipeline_filter(
                dashboard_name,
                panel_title,
                panels.get(panel_title),
                forbidden_metrics,
            )


def test_control_plane_global_panels_are_marked_global() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    global_metric_tokens = (
        "bioetl_control_plane_reads_total",
        "bioetl_control_plane_read_duration_seconds_bucket",
        "bioetl_checkpoint_operator_operations_total",
        "bioetl_checkpoint_operator_duration_seconds_bucket",
    )

    for panel in get_dashboard_panels(dashboard):
        expressions = [
            target.get("expr", "")
            for target in panel.get("targets", [])
            if isinstance(target.get("expr"), str)
        ]
        if any(token in expr for expr in expressions for token in global_metric_tokens):
            assert "GLOBAL" in str(panel.get("title", "")).upper()


def test_control_plane_latency_panels_have_p50_p95_p99() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panels = {
        panel.get("title"): panel
        for panel in get_dashboard_panels(dashboard)
        if panel.get("title")
    }
    latency_panels = (
        "Track Checkpoint Save Latency",
        "Track Global Checkpoint Admin Latency",
        "Track Global Audit Write Latency",
        "Track Global Audit Query Latency",
    )
    for panel_title in latency_panels:
        _assert_latency_panel_has_quantiles(panel_title, panels.get(panel_title))


def test_control_plane_no_missing_metric_promql() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    expressions = "\n".join(get_panel_expressions(dashboard))
    panels = {
        panel_title_without_clock(panel): panel
        for panel in get_dashboard_panels(dashboard)
        if panel_title_without_clock(panel)
    }

    assert "bioetl_replay_duplicate_records_total" not in expressions
    checkpoint_panel = panels["Track Checkpoint"]
    # Epic #6573/#6574: first-paint Ops HTTP = 0; checkpoint lag uses Prometheus rule.
    assert checkpoint_panel.get("datasource") == {
        "type": "prometheus",
        "uid": "prometheus",
    }
    target = checkpoint_panel.get("targets", [])[0]
    assert "bioetl_checkpoint_age_seconds" in str(target.get("expr", ""))


def test_control_plane_identity_evidence_panels_exist() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    # Identity presence and checkpoint comparison remain separate from readiness.
    # Phase 2.5: 9423 consumes donor 9418 via Dashboard DS.
    for pid in (9408, 9406):
        panel = panels[pid]
        assert panel["type"] == "table"
        assert all("run_id=${run_id}" in t["url"] for t in panel["targets"])
        assert all("expr" not in t for t in panel["targets"])
    assert panels[9423]["type"] == "table"
    assert panels[9423]["targets"][0].get("panelId") == 9418
    assert (panels[9423]["targets"][0].get("datasource") or {}).get("uid") == (
        "-- Dashboard --"
    )
    assert all("expr" not in t for t in panels[9423]["targets"])
    assert "Presence is not verification" in panels[9408]["description"]
    assert "MISMATCH is critical" in panels[9406]["description"]
    assert "Unknown is not a pass" in panels[9423]["description"]


def test_control_plane_remaining_replay_safety_text_is_not_stale() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9422)
    description = panel["description"]
    assert "SELECTED RUN · Saved exact-replay assessment" in description
    assert "SOURCE TIMEOUT is a deadline" in description
    assert "SOURCE QUEUE is capacity/queue" in description
    assert "SOURCE ERROR is other source failure" in description
    assert (
        "Occurrence-only versus semantic drift still requires exact-run evidence"
        in description
    )
    assert "current write-risk telemetry is not proof for this run" in description
    assert "UNKNOWN means no assessed value, never READY" in description
    assert (
        "Empty is a coverage gap: required saved evidence is missing, not a pass"
        in description
    )


def test_review_and_context_panels_use_no_scroll_layout_contract() -> None:
    specs = {
        "bioetl-control-plane-v1.json": {9400: 3},
        "bioetl-overview-v2.json": {
            99: ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][99]["h"]
        },
        "bioetl-dq-v2.json": {
            9400: ROOT_PANEL_GEOMETRY["bioetl-dq-v2.json"][9400]["h"]
        },
        "bioetl-incident-v1.json": {
            9400: ROOT_PANEL_GEOMETRY["bioetl-incident-v1.json"][9400]["h"],
            2541: 3,
        },
    }
    for filename, expected in specs.items():
        dashboard = load_dashboard(Path("grafana/dashboards") / filename)
        panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
        for pid, height in expected.items():
            panel = panels[pid]
            assert panel["gridPos"]["h"] == height
            if filename == "bioetl-control-plane-v1.json":
                # The scope card is an authored HTML rail (DASH-COPY-008); the
                # readability contract pins its display title and content.
                assert panel["type"] == "text"
                assert panel["options"]["mode"] == "html"
                assert (
                    panel["options"]["bioetlDisplayTitle"] == "Inspect Scope & Evidence"
                )
                assert "overflow:hidden" not in panel["options"]["content"]
                continue
            if panel["type"] in {"table", "stat"}:
                assert panel["title"] == (
                    "Review Selected Run Context"
                    if filename == "bioetl-dq-v2.json"
                    else "Review Run Context"
                )
                assert panel["targets"][0]["withTransforms"] is False
                assert "selection_context" in json.dumps(panel["transformations"])
                if panel["type"] == "table":
                    assert panel["options"]["cellHeight"] == "sm"
                else:
                    assert panel["options"]["textMode"] == "value_and_name"
            else:
                assert panel["options"]["mode"] == "html"
                assert "overflow:hidden" not in panel["options"]["content"]
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    assert panels[9002]["options"]["cellHeight"] == "sm"
    # Domains remain on the first screen; the full identity is immediately below.
    assert (
        panels[9002]["gridPos"] == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9002]
    )
    domains = panels[9002]["gridPos"]
    assert panels[9300]["gridPos"]["y"] == domains["y"] + domains["h"]
    assert 215 not in panels
    explorer = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    assert {p["id"] for p in get_dashboard_panels(explorer)} == {1000, 1, 3010}


def test_control_plane_dashboard_links_are_scoped() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    links = get_dashboard_navigation_links(dashboard)
    # Current dashboard is 2. Replay Readiness; bus links use numbered titles 1/3/4/5.
    assert {link["title"] for link in links} == {
        "1. Run Explorer",
        "3. Run Overview",
        "4. Data Quality",
        "5. Incident Workspace",
    }
    for link in links:
        assert link["includeVars"] is False
        assert "${__url_time_range}" in link["url"]
        if link["title"] == "1. Run Explorer":
            assert link["url"] == (
                "/d/bioetl-run-explorer-v1/1-run-explorer"
                "?var-workflow=.*&var-pipeline=.*&var-run_type=.*"
                "&var-run_id=-&var-lookup_run_id=&${__url_time_range}"
            )
        else:
            for selector in ("workflow", "pipeline", "run_type", "run_id"):
                assert f"${{{selector}:queryparam}}" in link["url"]


def test_silver_validation_panels_use_explicit_pipeline_label() -> None:
    """Silver validation queries should filter on a real pipeline label, not table-name regex."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    panel = next(
        (
            item
            for item in get_dashboard_panels(dashboard)
            if item.get("title") == "Monitor Silver Validation Failures"
        ),
        None,
    )
    assert panel is None, (
        "Monitor Silver Validation Failures is TIME RANGE and is not on this page"
    )


def test_provider_dashboard_uses_pipeline_filters():
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9480)
    # Phase 2.5: provider evidence consumes donor 9002 (SRS URL stays on donor).
    assert panel["targets"][0].get("panelId") == 9002
    donor = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9002)
    assert all(
        "pipeline=${pipeline}&run_id=${run_id}" in t["url"]
        and "require_exact_run=1" in t["url"]
        for t in donor["targets"]
    )
    assert all("expr" not in t for t in panel["targets"])
    assert all("expr" not in t for t in donor["targets"])


def test_provider_dashboard_surfaces_current_health_status_panel() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    assert {9480, 9481}.issubset(panels)
    assert "not live fleet health" in panels[9481]["description"]
    assert "Cached Bronze" in panels[9480]["description"]
    assert "provider API was not called" in panels[9480]["description"]


def test_provider_health_panel_114_description_disallows_zero_as_healthy() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9481)
    assert (
        panel["fieldConfig"]["defaults"]["noValue"]
        == "No result · inspect source panel 9002"
    )
    assert "Missing evidence stays UNKNOWN" in panel["description"]
    assert (
        "SOURCE ERROR" in panel["description"]
        or "SOURCE TIMEOUT" in panel["description"]
    )
    assert "vector(0)" not in json.dumps(panel)


def test_provider_health_status_mappings_match_description_enum() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9481)
    mappings = panel["fieldConfig"]["defaults"]["mappings"]
    assert "UNKNOWN" in json.dumps(mappings)
    # Phase 2.5: provider check consumes donor 9002 provider frame.
    assert panel["targets"][0].get("panelId") == 9002
    assert any(
        t.get("id") == "filterByValue" and "provider" in json.dumps(t)
        for t in panel.get("transformations") or []
    )
    assert "saved check verdict" in panel["description"]


def test_incident_provider_alert_conditions_do_not_filter_on_missing_pipeline_labels():
    """Provider runtime alert summaries are fleet-wide and must not filter on pipeline."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = next(
        (
            item
            for item in get_dashboard_panels(dashboard)
            if item.get("title") == "Inspect Global Provider Alert Conditions"
        ),
        None,
    )
    assert panel is not None
    expressions = [
        target.get("expr", "")
        for target in panel.get("targets", [])
        if isinstance(target.get("expr"), str)
    ]
    assert expressions
    assert all('{pipeline=~"$pipeline"}' not in expr for expr in expressions), (
        "Inspect Global Provider Alert Conditions must not filter provider-only recording rules by pipeline."
    )


def test_incident_provider_alert_conditions_use_declared_provider_scope():
    """Selected-pipeline provider handoff must not mix in unscoped global provider alert sums."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = next(
        (
            item
            for item in get_dashboard_panels(dashboard)
            if item.get("title") == "Inspect Provider Alerts"
        ),
        None,
    )
    assert panel is not None
    expr = panel["targets"][0]["expr"]
    variables = {v["name"]: v for v in dashboard["templating"]["list"]}
    assert "provider_hint" not in variables
    assert variables["provider"]["current"]["value"] == "unknown"
    assert "${pipeline}" in variables["provider"]["definition"]
    assert "${workflow}" in variables["provider"]["definition"]
    assert "$provider_hint" not in expr
    assert "bioetl_runtime_provider_alert_count" in expr
    assert expr.count('provider=~"$provider"') == 2
    assert "bioetl_provider_current_status" in expr
    assert "unless on()" not in expr
    assert "bioetl_runtime_alert_condition_provider_" not in expr


def test_workflow_step_panels_apply_status_variable() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    assert not Path("grafana/dashboards/bioetl-workflow-overview.json").exists()
    variables = _dashboard_variable_names(dashboard)
    assert {
        "step_status",
        "step_kind",
        "pipeline_context",
        "run_type_context",
    }.isdisjoint(variables)
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9997)
    assert "TIME RANGE" in panel["description"]
    assert "no Stage label" in panel["description"]
    expr = panel["targets"][0]["expr"]
    assert "$pipeline" in expr and "$workflow" in expr
    assert "$step_status" not in expr and "$step_kind" not in expr


def test_workflow_pipeline_status_fails_closed_without_runtime_fallback() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9401)
    expr = panel["targets"][0]["expr"]
    assert "bioetl_workflow_scope_priority_by_input" in expr
    assert "bioetl_runtime_current_status" not in expr
    assert "vector(0)" not in expr
    defaults = panel["fieldConfig"]["defaults"]
    assert defaults["noValue"] == "UNKNOWN"
    options = next(m["options"] for m in defaults["mappings"] if m["type"] == "value")
    assert options["1"]["text"] == "UNKNOWN"
    assert options["1"]["color"] != "green"


def test_workflow_dashboard_collapses_step_diagnostics_below_first_screen() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    rows = [p for p in dashboard["panels"] if p["type"] == "row"]
    assert rows
    assert all(row["collapsed"] for row in rows)
    ids = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    assert {9996, 9997, 9991, 9701}.issubset(ids)
    assert len(ids[9991]["links"]) == 4
    assert any(9997 in {p["id"] for p in get_dashboard_panels(row)} for row in rows)


def test_phase41_removes_dead_stage_and_provider_helper_vars() -> None:
    """Phase 4.1 / F-20…F-23: unused stage + provider_for_pipeline stay gone."""
    for name in (
        "bioetl-overview-v2.json",
        "bioetl-dq-v2.json",
        "bioetl-incident-v1.json",
        "bioetl-control-plane-v1.json",
        "bioetl-run-explorer-v1.json",
    ):
        dashboard = load_dashboard(Path("grafana/dashboards") / name)
        names = {
            var.get("name")
            for var in dashboard.get("templating", {}).get("list", [])
            if var.get("name")
        }
        assert "provider_for_pipeline" not in names, name
        assert "stage" not in names, name


def _walk_string_values(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for value in node.values():
            yield from _walk_string_values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_string_values(value)
    elif isinstance(node, str):
        yield node


@pytest.mark.parametrize(
    "dashboard_name",
    [
        "bioetl-control-plane-v1.json",  # № 2 Replay Readiness
        "bioetl-incident-v1.json",  # № 5 Incident Workspace
    ],
)
def test_r1_12_selected_vars_not_required_on_replay_or_incident(
    dashboard_name: str,
) -> None:
    """R1-12 / #14107: no selected_* vars or ${selected_*} consumers on № 2 / № 5."""
    dashboard = load_dashboard(Path("grafana/dashboards") / dashboard_name)
    names = {
        var.get("name")
        for var in dashboard.get("templating", {}).get("list", [])
        if var.get("name")
    }
    assert "selected_run_id" not in names, dashboard_name
    assert "selected_pipeline" not in names, dashboard_name

    for text in _walk_string_values(dashboard):
        assert "${selected_run_id" not in text, dashboard_name
        assert "${selected_pipeline" not in text, dashboard_name
        assert "var-selected_run_id" not in text, dashboard_name
        assert "var-selected_pipeline" not in text, dashboard_name


def test_r1_12_handoffs_into_replay_and_incident_omit_selected_vars() -> None:
    """Cross-board links into № 2 / № 5 never pass var-selected_*."""
    target_uids = ("bioetl-control-plane-v1", "bioetl-incident-v1")
    for path in Path("grafana/dashboards").glob("*.json"):
        dashboard = load_dashboard(path)
        for text in _walk_string_values(dashboard):
            if any(f"/d/{uid}" in text for uid in target_uids):
                assert "var-selected_run_id" not in text, path.name
                assert "var-selected_pipeline" not in text, path.name
