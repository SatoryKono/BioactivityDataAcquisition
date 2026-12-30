"""Keep durable gateway storage and tested dashboard coverage in sync."""

import json
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def test_gateway_persistence_file_is_on_a_named_volume() -> None:
    config = yaml.safe_load((ROOT / "docker-compose.monitoring.yml").read_text())
    gateway = config["services"]["pushgateway"]
    persistence = next(
        flag.split("=", 1)[1]
        for flag in gateway["command"]
        if flag.startswith("--persistence.file=")
    )
    assert any(
        source in config["volumes"] and persistence.startswith(target + "/")
        for source, target in (mount.split(":") for mount in gateway["volumes"])
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_promtool_scenarios_cover_the_shipped_panel_queries(profile: str) -> None:
    dashboard = json.loads(
        (ROOT / "grafana" / profile / "bioetl-incident-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panels = {
        panel["id"]: panel
        for row in dashboard["panels"]
        for panel in row.get("panels", [])
    }
    expressions: set[str] = set()
    for panel_id, count in ((9491, 5), (907, 1)):
        panel = panels[panel_id]
        targets = (
            panel["options"]["currentView"]["queries"]
            if profile == "dashboards-adaptive"
            else panel["targets"]
        )
        assert len(targets) == count
        for target in targets:
            expr = target["expr"]
            assert 'pipeline=~"$trb_pipe"' in expr
            expressions.add(
                expr.replace("$trb_pipe", "uniprot_protein").replace(
                    "$run_type", "incremental"
                )
            )
    assert len(expressions) == 6
    # Panel 907 caps the aggregate at CRIT. Keep testing the uncapped
    # recording rule separately, so missing-family counts cannot regress.
    recording_rule = (
        "max(bioetl_control_plane_telemetry_missing_5m"
        '{pipeline=~"uniprot_protein",run_type=~"incremental"})'
    )
    expected_queries = expressions | {recording_rule}
    fixture = yaml.safe_load(
        (
            ROOT / "grafana/prometheus-rules/tests/telemetry_coverage_panel.test.yml"
        ).read_text(encoding="utf-8")
    )
    for scenario in fixture["tests"]:
        tested = {item["expr"] for item in scenario["promql_expr_test"]}
        if scenario["name"].startswith("invalid_timestamp"):
            assert tested == {
                expr for expr in expressions if 'family="publication"' in expr
            }
        else:
            assert tested == expected_queries
