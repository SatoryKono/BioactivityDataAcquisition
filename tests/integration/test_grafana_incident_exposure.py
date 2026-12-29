"""Keep the two shipped Incident profiles bound to native PromQL acceptance cases."""

from pathlib import Path

import pytest
import yaml

from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("directory", ["dashboards", "dashboards-adaptive"])
def test_incident_exposure_operands_match_acceptance_vectors(directory: str) -> None:
    """Do not pass the rule fixture against a stale copy of either dashboard."""
    dashboard = load_dashboard(Path("grafana", directory, "bioetl-incident-v1.json"))
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    fixtures = yaml.safe_load(
        Path(
            "grafana/prometheus-rules/tests/grafana_runtime_acceptance.test.yml"
        ).read_text(encoding="utf-8")
    )["tests"]
    by_name = {fixture["name"]: fixture for fixture in fixtures}

    cases = [
        (236, "gf01-panel-236-empty", "empty", 0),
        (236, "gf01-panel-236-absent", "absent", 0),
        (236, "gf01-panel-236-mixed", "mixed", 0),
        (230, "gf02-volume-and-ratio-boundary-five", "five", 2),
    ]
    for panel_id, fixture_name, pipeline, expr_index in cases:
        panel = panels[panel_id]
        expr = (
            panel["targets"][0]["expr"]
            .replace("$trb_pipe", pipeline)
            .replace("$run_type", "incremental")
        )
        assert by_name[fixture_name]["promql_expr_test"][expr_index]["expr"] == expr
        assert panel["fieldConfig"]["defaults"]["noValue"].startswith("UNKNOWN")

    groups = panels[236]
    target = groups["targets"][0]
    assert target.get("instant") is True
    assert target.get("range", False) is False
    assert "sum by (pipeline, run_type)" in target["expr"]
    assert groups["title"] == "Monitor Groups Without Records"
    assert groups["fieldConfig"]["defaults"]["displayName"] == groups["title"]
    assert "Pipeline × Run Type pairs" in groups["description"]
    assert "Each pair counts once" in groups["description"]
    assert "30 minutes ending at the selected period end" in groups["description"]
    assert by_name["gf01-panel-236-empty"]["promql_expr_test"][0]["exp_samples"] == [
        {"labels": "{}", "value": 1}
    ]
    assert by_name["gf01-panel-236-mixed"]["promql_expr_test"][0]["exp_samples"] == [
        {"labels": "{}", "value": 0}
    ]
    assert by_name["gf01-panel-236-absent"]["promql_expr_test"][0]["exp_samples"] == []
    assert groups["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN · no samples"

    errors = panels[256]
    assert errors["targets"][0]["expr"] == (
        "sum by(stage, error_code) (increase("
        'bioetl_errors_total{pipeline=~"$trb_pipe",stage!~"none.*"}[$__range]))'
    )
    assert "selected Pipeline, across all run types" in errors["description"]
    assert "Stage × error_code" in errors["description"]
    assert "Run Type and Run ID selectors do not filter" in errors["description"]
    assert errors["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"

    snapshot_panel = panels[230]
    target = snapshot_panel["targets"][0]
    assert target["instant"] is True
    assert target["range"] is False
    assert snapshot_panel["options"]["reduceOptions"]["calcs"] == ["last"]
    assert "selected period end" in snapshot_panel["description"]
    transition = by_name["gf02-partial-live-stale-error"]["promql_expr_test"][-2:]
    snapshot_query = (
        target["expr"].replace("$trb_pipe", "p").replace("$run_type", "incremental")
    )
    assert [case["expr"] for case in transition] == [snapshot_query, snapshot_query]
    assert transition[0]["exp_samples"] == [{"labels": "{}", "value": 0}]
    assert transition[1]["exp_samples"] == [{"labels": "{}", "value": -1}]
    mappings = snapshot_panel["fieldConfig"]["defaults"]["mappings"]
    assert any(
        mapping["options"].get("-1", {}).get("text") == "INCOMPLETE"
        for mapping in mappings
        if mapping["type"] == "value"
    )

    status = panels[9401]
    status_queries = (
        status.get("targets") or status["options"]["currentView"]["queries"]
    )
    status_expr = status_queries[0]["expr"]
    assert 'workflow=~"$workflow"' in status_expr
    assert 'pipeline=~"$trb_pipe"' in status_expr
    assert 'run_type=~"$run_type"' in status_expr
    assert "$run_id" not in status_expr
    assert "$provider" not in status_expr

    suspects = panels[2010]
    suspect_queries = (
        suspects.get("targets") or suspects["options"]["currentView"]["queries"]
    )
    suspect_expr = suspect_queries[0]["expr"]
    for selector in (
        "$workflow",
        "$pipeline",
        "$trb_pipe",
        "$run_type",
        "$run_id",
        "$provider",
    ):
        assert selector not in suspect_expr
    assert "GLOBAL" in suspects["description"]
    assert "Pipeline and Run ID" in panels[9400]["description"]

    provider_alerts = panels[6]
    provider_queries = (
        provider_alerts.get("targets")
        or provider_alerts["options"]["currentView"]["queries"]
    )
    assert 'provider=~"$provider"' in provider_queries[0]["expr"]

    live_panel = panels[220]
    assert "bioetl_runtime_error_rate_30m" in live_panel["targets"][0]["expr"]
    defaults = live_panel["fieldConfig"]["defaults"]
    assert defaults["unit"] == "percentunit"
    assert [step["value"] for step in defaults["thresholds"]["steps"]] == [
        None,
        0.05,
        0.2,
    ]
    assert any(
        mapping["options"]["match"] == "nan"
        and mapping["options"]["result"]["text"] == "UNKNOWN"
        for mapping in defaults["mappings"]
    )


@pytest.mark.parametrize("directory", ["dashboards", "dashboards-adaptive"])
def test_legacy_pipeline_scope_reaches_blockers_and_workflow_evidence(
    directory: str,
) -> None:
    dashboard = load_dashboard(Path("grafana", directory, "bioetl-incident-v1.json"))
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    assert "trb_pipe" in variables
    for panel_id in (9401, 18940, 9701):
        panel = panels[panel_id]
        queries = panel.get("targets") or panel["options"]["currentView"]["queries"]
        assert len(queries) == (5 if panel_id == 9701 else 1)
        for query in queries:
            assert 'pipeline=~"$trb_pipe"' in query["expr"]
            assert "$pipeline" not in query["expr"]
    if directory == "dashboards":
        heading = variables["workflow_evidence_freshness"]["query"]["query"]
        assert 'pipeline=~"$trb_pipe"' in heading
        assert "$pipeline" not in heading
    for panel_id in (21, 238, 239):
        for query in panels[panel_id]["targets"]:
            assert 'pipeline=~"(${trb_pipe}|workflow_${trb_pipe})"' in query["expr"]
