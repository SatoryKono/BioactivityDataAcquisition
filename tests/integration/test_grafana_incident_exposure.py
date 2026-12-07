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

    cases = [(236, "gf01-panel-236-empty", "empty", 0)]
    cases += [(230, "gf02-volume-and-ratio-boundary-five", "five", 2)]
    for panel_id, fixture_name, pipeline, expr_index in cases:
        panel = panels[panel_id]
        expr = (
            panel["targets"][0]["expr"]
            .replace("$pipeline", pipeline)
            .replace("$run_type", "incremental")
        )
        assert by_name[fixture_name]["promql_expr_test"][expr_index]["expr"] == expr
        assert panel["fieldConfig"]["defaults"]["noValue"].startswith("UNKNOWN")

    snapshot_panel = panels[230]
    target = snapshot_panel["targets"][0]
    assert target["instant"] is True
    assert target["range"] is False
    assert snapshot_panel["options"]["reduceOptions"]["calcs"] == ["last"]
    assert "selected period end" in snapshot_panel["description"]
    transition = by_name["gf02-partial-live-stale-error"]["promql_expr_test"][-2:]
    snapshot_query = (
        target["expr"].replace("$pipeline", "p").replace("$run_type", "incremental")
    )
    assert [case["expr"] for case in transition] == [snapshot_query, snapshot_query]
    assert transition[0]["exp_samples"] == [{"labels": "{}", "value": 0}]
    assert transition[1]["exp_samples"] == []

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
