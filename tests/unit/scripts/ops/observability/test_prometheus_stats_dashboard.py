"""Contract checks for the plugin-owned Prometheus 2.0 Stats model."""

from copy import deepcopy

import pytest

from scripts.ops.observability.grafana.repair_prometheus_stats_dashboard import (
    configure_provisioned_scrapes,
    repair_dashboard,
)

pytestmark = pytest.mark.unit


def _dashboard():
    def panel(panel_id, title, kind, x, y, height):
        return {
            "id": panel_id,
            "title": title,
            "type": kind,
            "gridPos": {"x": x, "y": y, "w": 10, "h": height},
            "targets": [{"refId": "A", "expr": "original"}],
            "fieldConfig": {"defaults": {}, "overrides": []},
            "options": {},
            "transformations": [],
        }

    table = panel(40, "Scrape targets", "table", 0, 0, 6)
    table["targets"] = [{"refId": ref, "expr": "original"} for ref in "ABCD"]
    table["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byName", "options": "State"},
            "properties": [{"id": "mappings", "value": []}],
        }
    ]
    return {
        "apiVersion": "dashboard.grafana.app/v1",
        "metadata": {
            "name": "UDdpyzz7z",
            "resourceVersion": "1",
            "annotations": {
                "grafana.app/managedBy": "plugin",
                "grafana.app/managerId": "prometheus",
            },
        },
        "spec": {
            "panels": [
                table,
                panel(14, "Scrape limits", "timeseries", 14, 0, 6),
                panel(37, "WAL corruptions", "stat", 18, 6, 6),
            ]
        },
    }


def test_repair_is_idempotent_and_preserves_wal_signal():
    source = _dashboard()
    original = deepcopy(source)
    candidate = repair_dashboard(
        source, verified_timeouts={"prometheus": 10}, reload_time=123
    )
    table, graph, wal = candidate["spec"]["panels"]

    assert source == original
    assert candidate["metadata"] == original["metadata"]
    assert table["gridPos"]["h"] == graph["gridPos"]["h"] == 8
    assert wal["gridPos"]["y"] == 8
    assert wal["targets"] == source["spec"]["panels"][-1]["targets"]
    assert wal["fieldConfig"] == source["spec"]["panels"][-1]["fieldConfig"]
    assert table["options"]["sortBy"] == [{"displayName": "State", "desc": True}]
    assert [query["legendFormat"] for query in graph["targets"]] == [
        "{{job}} p95",
        "Common timeout",
        "{{job}} % of timeout",
        "Slow at 80%",
    ]
    assert (
        repair_dashboard(
            candidate, verified_timeouts={"prometheus": 10}, reload_time=123
        )
        == candidate
    )


def test_timeout_fallback_requires_a_successful_config_revision():
    source = _dashboard()
    table = repair_dashboard(source, verified_timeouts={}, reload_time=0)["spec"][
        "panels"
    ][0]
    assert table["targets"][-1]["expr"] == "max by (job) (scrape_timeout_seconds > 0)"
    table = repair_dashboard(
        source, verified_timeouts={"a.b": 10, "c": 20}, reload_time=123
    )["spec"]["panels"][0]
    query = table["targets"][-1]["expr"]
    assert "max by (job) (scrape_timeout_seconds > 0)" in query
    assert "prometheus_config_last_reload_success_timestamp_seconds" in query
    assert "prometheus_config_last_reload_successful" in query
    assert "== 123" in query

    with pytest.raises(ValueError, match="reload timestamp"):
        repair_dashboard(source, verified_timeouts={"prometheus": 10}, reload_time=0)
    with pytest.raises(ValueError, match="positive verified timeout"):
        repair_dashboard(source, verified_timeouts={"prometheus": -1}, reload_time=123)


def test_history_keeps_absolute_p95_without_unless_on_gate():
    """#14595: absolute p95 must not be dropped when known limits differ."""
    graph = repair_dashboard(
        _dashboard(), verified_timeouts={"prometheus": 10}, reload_time=123
    )["spec"]["panels"][1]
    absolute, common, percent, slow = graph["targets"]
    assert absolute["expr"] == (
        "max by (job) (quantile_over_time(0.95, scrape_duration_seconds[5m]))"
    )
    assert "unless on()" not in absolute["expr"]
    assert "and on()" in percent["expr"]
    assert "100 *" in percent["expr"]
    assert common["legendFormat"] == "Common timeout"
    assert f"or {absolute['expr']}" in common["expr"]
    assert slow["legendFormat"] == "Slow at 80%"
    assert graph["fieldConfig"]["defaults"]["unit"] == "suffix: s"
    assert graph["fieldConfig"]["defaults"]["custom"]["axisLabel"] == "Time (s)"
    percent_override = graph["fieldConfig"]["overrides"][0]
    assert percent_override["matcher"]["options"] == "/(% of timeout|Slow at 80%)/"
    assert {"id": "unit", "value": "percent"} in percent_override["properties"]
    assert {
        "id": "custom.axisLabel",
        "value": "Timeout used (%)",
    } in percent_override["properties"]
    assert "always kept" in graph["description"]
    assert "absolute seconds only" in graph["description"]


def test_provisioning_needs_a_known_dashboard():
    with pytest.raises(ValueError, match="provisioned"):
        configure_provisioned_scrapes({"uid": "another-dashboard"})
