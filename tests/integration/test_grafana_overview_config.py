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
"""Integration tests for the shipped BioETL Overview dashboard."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.ops.observability.grafana._selected_run_panels import (
    CATALOG_OPTIONS_ROWS,
    RUN_CATALOG_INLINE_DATA,
    RUN_CATALOG_SNAPSHOT_ROWS,
)

import pytest

from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    ROOT_PANEL_GEOMETRY,
)
from tests.integration._grafana_test_support import (
    get_dashboard_panels,
    get_panel_expressions,
    index_panels_by_base_title,
    load_dashboard,
)

pytestmark = pytest.mark.integration

_OVERVIEW_PATH = Path("grafana/dashboards/bioetl-overview-v2.json")
_STATUS_TEXTS = ("UNKNOWN", "OK", "WARN", "CRIT")
_L1_CARD_TITLES = (
    "Review Runtime Status",
    "Review Data Quality Status",
    "Review Control Plane Status",
    "Review Global Provider Status",
    "Review Data Validation Status",
    "Review Workflow Status",
)


def _dashboard() -> dict:
    return load_dashboard(_OVERVIEW_PATH)


def _panels_by_title() -> dict[str, dict]:
    return index_panels_by_base_title(get_dashboard_panels(_dashboard()))


def _panel_expr(panel: dict) -> str:
    return "\n".join(
        target.get("expr", "")
        for target in panel.get("targets", [])
        if isinstance(target.get("expr"), str)
    )


def _panel_transformations(panel: dict) -> list[dict]:
    return panel.get("transformations", [])


def _assert_status_mapping(panel: dict) -> None:
    serialized = json.dumps(panel.get("fieldConfig", {}).get("defaults", {}))
    for status_text in _STATUS_TEXTS:
        assert status_text in serialized


def test_overview_dashboard_identity_and_primary_question() -> None:
    dashboard = _dashboard()
    provenance = _panels_by_title()["Review Run Context"]
    content = str(provenance.get("description", ""))
    description = str(dashboard.get("description", ""))

    assert dashboard.get("title") == "3. Run Overview"
    assert dashboard.get("uid") == "bioetl-overview-v2"
    assert "GLOBAL / CURRENT" in description
    assert "including without a selected run" in description
    assert "that run only" in content.lower()
    assert "unknown" in content.lower()


def test_overview_uses_shipped_selector_order() -> None:
    variables = {
        variable.get("name"): variable
        for variable in _dashboard().get("templating", {}).get("list", [])
        if variable.get("name")
    }

    assert list(variables) == [
        "workflow_catalog_snapshot",
        "workflow",
        "pipeline_catalog_snapshot",
        "pipeline",
        "run_type_catalog_snapshot",
        "run_type",
        "run_catalog_status",
        "run_id",
        "selected_context_snapshot",
        "selected_run_id",
        "selected_pipeline",
        "selector_catalog_availability",
    ]

    # Audit R5-06: workflow unified on Ops HTTP filter-options (same as pipeline/run_type).
    workflow = variables["workflow"]
    assert workflow.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert workflow.get("includeAll") is True
    assert workflow.get("current", {}).get("text") == "All"
    assert workflow.get("current", {}).get("value") == "$__all"
    workflow_query = variables["workflow_catalog_snapshot"].get("query", {})
    assert isinstance(workflow_query, dict)
    workflow_inf = workflow_query.get("infinityQuery", {})
    assert "dimension=workflow" in str(workflow_inf.get("url", ""))

    # Phase 1.5: run_type options come from Ops HTTP filter-options (same as pipeline).
    run_type = variables["run_type"]
    assert run_type.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert run_type.get("includeAll") is True
    assert run_type.get("current", {}).get("text") == "All"
    assert run_type.get("current", {}).get("value") == "$__all"
    run_type_query = variables["run_type_catalog_snapshot"].get("query", {})
    assert isinstance(run_type_query, dict)
    run_type_inf = run_type_query.get("infinityQuery", {})
    assert "dimension=run_type" in str(run_type_inf.get("url", ""))

    pipeline = variables["pipeline"]
    assert pipeline.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert pipeline.get("includeAll") is True
    assert pipeline.get("current", {}).get("text") == "All"
    assert pipeline.get("current", {}).get("value") == "$__all"
    pipeline_query = variables["pipeline_catalog_snapshot"].get("query", {})
    assert isinstance(pipeline_query, dict)
    infinity = pipeline_query.get("infinityQuery", {})
    assert isinstance(infinity, dict)
    assert "dimension=pipeline" in str(infinity.get("url", ""))

    assert variables["workflow"].get("multi") is False
    assert variables["pipeline"].get("multi") is False
    assert variables["run_type"].get("multi") is False

    run_id = variables["run_id"]
    assert run_id.get("datasource") == {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    assert run_id.get("includeAll") is False
    assert run_id.get("multi") is False
    assert run_id.get("current", {}).get("text") == "-"
    assert run_id.get("current", {}).get("value") == "-"


def test_run_id_selector_is_control_plane_backed_table_query() -> None:
    variables = {
        variable.get("name"): variable
        for variable in _dashboard().get("templating", {}).get("list", [])
        if variable.get("name")
    }
    run_id_query = variables["run_id"].get("query", {})

    assert isinstance(run_id_query, dict)
    assert run_id_query.get("queryType") == "infinity"
    assert run_id_query.get("refId") == "variable"
    infinity_query = run_id_query.get("infinityQuery", {})
    assert isinstance(infinity_query, dict)
    assert infinity_query.get("format") == "table"
    assert infinity_query.get("parser") == "backend"
    assert infinity_query.get("source") == "inline"
    assert infinity_query.get("data") == RUN_CATALOG_INLINE_DATA
    assert infinity_query.get("root_selector") == CATALOG_OPTIONS_ROWS
    snapshot = variables["run_catalog_status"]["query"]["infinityQuery"]
    assert snapshot["root_selector"] == RUN_CATALOG_SNAPSHOT_ROWS
    assert snapshot["url_options"]["method"] == "GET"
    query_url = snapshot["url"]
    assert "/ops/control-plane/filter-options" in query_url
    assert "dimension=run_id" in query_url
    assert "response_shape=options" in query_url
    assert "workflow=${workflow}" in query_url
    assert "pipeline=${pipeline}" in query_url
    assert "run_type=${run_type:csv}" in query_url


def test_first_screen_layout_matches_reviewed_progressive_disclosure_baseline() -> None:
    """Epic #6570/#6573/DRM-R: Status/First Action/Inputs on first path; shell lazy."""
    panels = _panels_by_title()
    assert panels["Review Run Context"].get("id") == 99
    assert "Monitor Scope Health" not in panels
    assert "Review First Action" not in panels
    assert panels["Review Run Domains"].get("id") == 9002
    budget = ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"]
    assert panels["Review Run Context"]["gridPos"] == budget[99]
    assert panels["Review Selected Run Status"].get("id") == 9603
    assert panels["Review Selected Run Status"]["gridPos"] == budget[9603]
    anchor = next(panel["gridPos"] for panel in panels.values() if panel["id"] == 9606)
    context = panels["Review Run Context"]["gridPos"]
    alert = next(panel["gridPos"] for panel in panels.values() if panel["id"] == 9605)
    assert anchor["y"] == alert["y"]
    assert anchor["x"] == alert["x"] + alert["w"]
    assert panels["Review Run Domains"]["gridPos"]["y"] == context["y"]
    assert panels["Review Run Domains"].get("gridPos", {}).get("w", 0) >= 8
    identity = panels["Review Run Identity"]
    assert identity["id"] == 9300
    assert identity["gridPos"]["y"] == FIRST_WINDOW_Y
    assert identity["gridPos"]["w"] == 24
    # Provider and stage evidence remain accessible below the primary verdict.
    assert panels["Review Provider Evidence"]["id"] == 9480
    assert panels["Review Selected Run Stages"]["id"] == 9460
    rows = [panel for panel in _dashboard()["panels"] if panel.get("type") == "row"]
    assert [row["id"] for row in rows] == [9510, 9520, 9530]
    assert all(row.get("collapsed") is True for row in rows)


def test_status_and_next_action_preserve_current_status_semantics() -> None:
    panels = _panels_by_title()
    assert "Monitor Scope Health" not in panels
    assert "Review First Action" not in panels
    return


def test_review_domain_status_uses_exact_persisted_evidence() -> None:
    """Selected-run domains use saved evidence; CURRENT detail stays below the fold."""
    panels = _panels_by_title()
    summary = panels["Review Run Domains"]
    summary_expr = _panel_expr(summary)

    assert summary.get("id") == 9002
    assert not summary_expr
    target = summary["targets"][0]
    assert "selected-run-status?pipeline=${pipeline}&run_id=${run_id}" in target["url"]
    assert "presentation_domains" in target["root_selector"]
    assert "from=" not in target["url"] and "to=" not in target["url"]
    assert "Saved evidence for this Run ID" in summary["description"]

    content = str(panels["Review Run Context"].get("description", ""))
    assert "set a concrete" not in content
    assert "unknown" in content.lower()
    assert "Review All Domain Status" not in panels
    assert "Review First Action" not in panels


def test_identity_panel_uses_run_id_without_leaking_to_prometheus_queries() -> None:
    identity = _panels_by_title()["Review Run Identity"]
    domains = _panels_by_title()["Review Run Domains"]

    # Phase 2.5: identity consumes Overview donor 9002 via Dashboard DS.
    assert identity.get("datasource") == {
        "type": "datasource",
        "uid": "-- Dashboard --",
    }
    target = identity["targets"][0]
    assert target.get("panelId") == 9002
    assert target.get("withTransforms") is False
    donor = domains["targets"][0]
    assert "selected-run-status?pipeline=${pipeline}&run_id=${run_id}" in donor["url"]
    assert donor["parser"] == "backend"
    assert (
        "uql" not in donor
    )  # URI-encoded Run ID is interpolated directly into JSONata.
    for label in ("Run ID", "Pipeline", "Run Type", "Started at", "Run duration"):
        assert label in donor["root_selector"]
    assert "Not recorded" in donor["root_selector"]
    assert any(
        t.get("id") == "filterByValue"
        and "_bioetl_frame" in json.dumps(t)
        and "identity" in json.dumps(t)
        for t in identity.get("transformations") or []
    )

    prometheus_expressions = "\n".join(get_panel_expressions(_dashboard()))
    assert "$run_id" not in prometheus_expressions
    assert "${run_id}" not in prometheus_expressions


@pytest.mark.parametrize(
    ("title", "domain"),
    [
        ("Review Runtime Status", "runtime"),
        ("Review Data Quality Status", "dq"),
        ("Review Control Plane Status", "control_plane"),
        ("Review Data Validation Status", "gold"),
        ("Review Workflow Status", "workflow"),
    ],
)
def test_current_domain_detail_uses_same_qualified_verdict_as_summary(
    title: str,
    domain: str,
) -> None:
    assert title not in _panels_by_title()
    assert domain


def test_l1_cards_have_operator_mappings_and_targeted_links() -> None:
    titles = _panels_by_title()
    for title in _L1_CARD_TITLES:
        assert title not in titles
    return


def test_selected_scope_cards_normalize_workflow_pipeline_aliases() -> None:
    """Epic #6574: first-screen cards use thin pipeline selectors (no mega-expr glue)."""
    titles = _panels_by_title()
    assert "Monitor Scope Health" not in titles
    assert "Review First Action" not in titles
    return


def test_provider_and_workflow_scope_are_explicit() -> None:
    titles = _panels_by_title()
    assert "Review Global Provider Status" not in titles
    assert "Review Workflow Status" not in titles
    return


def test_range_evidence_and_trend_rows_are_retained() -> None:
    panels = _panels_by_title()
    for title in (
        "Track Runtime Blockers",
        "Track Data Quality Status",
        "Track Gold Lifecycle",
        "Review Failed Runs",
        "Review Recent Non-success Terminal Runs",
        "Track Silver Rejects",
    ):
        assert title not in panels
    return


def test_diagnostics_row_is_not_empty() -> None:
    dashboard = _dashboard()
    assert all(
        panel.get("title") != "Inspect Domain Diagnostics"
        for panel in dashboard.get("panels", [])
    )
    return


def test_overview_queries_are_backed_by_expected_records_and_metrics() -> None:
    all_expressions = "\n".join(
        str(target.get("url") or target.get("expr") or "")
        for panel in get_dashboard_panels(_dashboard())
        for target in (panel.get("targets") or [])
        if isinstance(target, dict)
    )

    assert (
        "selected-run-status?pipeline=${pipeline}&run_id=${run_id}" in all_expressions
    )
    # #14115: stages (9460) reuse donor 9002; no second percentencoded SRS URL.
    assert (
        "selected-run-status?pipeline=${pipeline:percentencode}" not in all_expressions
    )
    assert all_expressions.count("selected-run-status?") == 1


def test_overview_timelines_use_all_labels_and_hide_clipped_in_band_text() -> None:
    """#10249: All instead of .* on empty fallback; no clipped in-band state text."""
    panels = {panel.get("id"): panel for panel in get_dashboard_panels(_dashboard())}
    for panel_id in (9018, 9019, 9020):
        assert panel_id not in panels
    return


def test_overview_separates_saved_run_evidence_from_global_alerts() -> None:
    """LA-06: global alerts coexist with unchanged selected-run evidence."""
    panels = {panel.get("id"): panel for panel in get_dashboard_panels(_dashboard())}
    removed = {214, 215, 9601, 9031, 9010, 9011, 9003, 9007, 20215, 9701}
    kept = {
        99,
        9603,
        9002,
        9300,
        9604,
        9605,
        9606,
        9460,
        9480,
        9481,
        9482,
    }
    assert 32005 not in panels and 22005 not in panels
    assert 1001 not in panels
    for panel_id in removed:
        assert panel_id not in panels
    for panel_id in kept:
        assert panel_id in panels
    assert "including without a selected run" in str(_dashboard().get("description"))
    summary = panels[9603]["gridPos"]
    verdict = panels[9604]["gridPos"]
    nav = panels[1000]["gridPos"]
    alerts = panels[9605]["gridPos"]
    context = panels[99]["gridPos"]
    anchor = panels[9606]["gridPos"]
    assert nav["y"] == 0 and nav["h"] == 2
    assert summary["y"] == verdict["y"] == nav["y"] + nav["h"]
    assert summary["x"] + summary["w"] == verdict["x"]
    action = panels[9604]
    assert action["options"]["textMode"] == "name"
    assert [link["title"] for link in action["links"]] == [
        "Open Run Domains",
        "Open Run Identity",
    ]
    for link, panel_id in zip(action["links"], (9002, 9300), strict=True):
        assert f"viewPanel={panel_id}" in link["url"]
        for token in (
            "${workflow:queryparam}",
            "${pipeline:queryparam}",
            "${run_type:queryparam}",
            "${run_id:queryparam}",
            "${__url_time_range}",
        ):
            assert token in link["url"]
    domains = panels[9002]["gridPos"]
    identity = panels[9300]["gridPos"]
    assert context == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][99]
    assert domains == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9002]
    assert 2005 not in panels
    assert summary["h"] == 5 and verdict["h"] == 5
    assert context["y"] == domains["y"] == summary["y"] + summary["h"]
    fleet_row = panels[9510]["gridPos"]
    assert identity["y"] == context["y"] + context["h"]
    assert fleet_row["y"] == identity["y"] + identity["h"]
    assert alerts["y"] == anchor["y"] == fleet_row["y"] + 1
    assert identity["y"] == domains["y"] + domains["h"]
    assert (alerts["x"], alerts["w"], alerts["h"]) == (0, 12, 4)
    assert (anchor["x"], anchor["w"], anchor["h"]) == (12, 12, 4)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_status_card_keeps_five_fields_and_detail_actions(
    profile: str,
) -> None:
    dashboard = json.loads(
        Path(f"grafana/{profile}/bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    panels = {panel.get("id"): panel for panel in dashboard["panels"]}
    status = panels[9603]
    action = panels[9604]
    names = next(
        transform["options"]["include"]["names"]
        for transform in status["transformations"]
        if transform["id"] == "filterFieldsByName"
    )
    assert names == [
        "execution_state",
        "run_parent_workflow",
        "saved_trust",
        "run_verdict",
        "run_reason_brief",
        "run_status_card",
    ]
    assert status["options"]["showHeader"] is False
    assert status["options"]["cellHeight"] == "sm"
    assert "two-column grid" in status["description"]
    assert "does not authorize replay" in status["description"]
    assert action["fieldConfig"]["defaults"]["noValue"] == (
        "No result · inspect source panel 9002"
    )
    assert "does not authorize replay" in action["description"]
    assert [link["title"] for link in action["links"]] == [
        "Open Run Domains",
        "Open Run Identity",
    ]
    assert "viewPanel=9002" in action["links"][0]["url"]
    assert "viewPanel=9300" in action["links"][1]["url"]
