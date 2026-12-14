"""Contract checks for preparing the existing Grafana metrics dashboard."""

from copy import deepcopy

import pytest

from scripts.ops.observability.grafana.repair_grafana_metrics_dashboard import (
    HANDLER_REQUESTS,
    HTTP_CLASSES,
    WEBSOCKET,
    repair_dashboard,
)

pytestmark = pytest.mark.unit


def _model():
    panels = []
    for panel_id, kind, y, height in (
        (40, "stat", 0, 4),
        (15, "timeseries", 9, 10),
        (11, "timeseries", 9, 10),
        (12, "table", 9, 10),
        (7, "timeseries", 24, 7),
    ):
        panels.append(
            {
                "id": panel_id,
                "type": kind,
                "gridPos": {"x": 0, "y": y, "w": 10, "h": height},
                "targets": [
                    {"refId": "A", "expr": "example", "legendFormat": "{{status_code}}"}
                ],
                "fieldConfig": {"defaults": {}},
            }
        )
    routing = next(panel for panel in panels if panel["id"] == 11)
    routing["targets"] = [
        {
            "refId": ref,
            "expr": f"sum(irate(grafana_{group}_response_status_total[5m]))",
            "legendFormat": legend,
        }
        for ref, group, legend in (
            ("A", "api", "api"),
            ("B", "proxy", "proxy"),
            ("C", "page", "web"),
        )
    ]
    return {
        "apiVersion": "dashboard.grafana.app/v1",
        "kind": "Dashboard",
        "metadata": {
            "name": "isFoa0z7k",
            "resourceVersion": "2",
            "annotations": {
                "grafana.app/managedBy": "plugin",
                "grafana.app/managerId": "prometheus",
            },
        },
        "spec": {"title": "Grafana metrics", "panels": panels},
    }


def test_repair_preserves_the_plugin_resource_and_http_summary():
    source = _model()
    original = deepcopy(source)
    repaired = repair_dashboard(source)
    by_id = {panel["id"]: panel for panel in repaired["spec"]["panels"]}

    assert source == original
    assert repaired["metadata"] == original["metadata"]
    assert by_id[40] == original["spec"]["panels"][0]
    assert by_id[7] == original["spec"]["panels"][-1]
    assert by_id[41]["targets"] == original["spec"]["panels"][1]["targets"]
    assert by_id[41]["gridPos"] == {"x": 0, "y": 31, "w": 24, "h": 8}
    assert [target["expr"] for target in by_id[15]["targets"]] == [
        HTTP_CLASSES,
        WEBSOCKET,
    ]
    assert "viewPanel=41" in by_id[15]["links"][0]["url"]
    assert 'status_code=~"[1-5][0-9][0-9]"' in HTTP_CLASSES
    assert 'handler="/api/live/ws",method="GET"' in WEBSOCKET
    assert "WebSocket (-1)" in WEBSOCKET
    assert '"${1}xx"' in HTTP_CLASSES
    assert repair_dashboard(repaired) == repaired


def test_routing_groups_only_count_grafana_requests():
    source = _model()
    routing = next(p for p in source["spec"]["panels"] if p["id"] == 11)
    routing["targets"].reverse()
    repaired = repair_dashboard(source)
    result = next(p for p in repaired["spec"]["panels"] if p["id"] == 11)
    assert result["targets"] == [
        {**target, "expr": target["expr"].replace("[5m]", '{job="grafana"}[5m]')}
        for target in routing["targets"]
    ]
    assert 'job="grafana"' in result["description"]
    assert "web" in result["description"]


def test_routing_does_not_overwrite_an_unexpected_query():
    source = _model()
    routing = next(p for p in source["spec"]["panels"] if p["id"] == 11)
    routing["targets"][1]["expr"] = (
        'sum(irate(grafana_proxy_response_status_total{job="other"}[5m]))'
    )
    with pytest.raises(ValueError, match="routing"):
        repair_dashboard(source)


def test_handler_ranking_is_instant_and_uses_counter_increase():
    source = _model()
    table = next(panel for panel in source["spec"]["panels"] if panel["id"] == 12)
    table.update(autoMigrateFrom="table-old", styles=[], transform="timeseries_to_rows")
    repaired = repair_dashboard(source)
    panel = next(panel for panel in repaired["spec"]["panels"] if panel["id"] == 12)
    assert {"autoMigrateFrom", "styles", "transform"}.isdisjoint(panel)
    target = panel["targets"][0]

    assert target["instant"] and not target["range"]
    assert target["expr"] == HANDLER_REQUESTS
    assert target["expr"].startswith("sort_desc(topk(8, sum by (handler) (increase(")
    assert "[$__range]" in target["expr"]
    assert 'status_code=~"[1-5][0-9][0-9]"' in target["expr"]
    assert panel["options"]["sortBy"] == [{"displayName": "Requests", "desc": True}]
    assert panel["gridPos"]["w"] == 8
    column_names = {
        override["matcher"]["options"]: prop["value"]
        for override in panel["fieldConfig"]["overrides"]
        for prop in override["properties"]
        if prop["id"] == "displayName"
    }
    assert column_names == {"handler": "Handler", "Value": "Requests"}


def test_repair_rejects_a_different_owner_or_panel_layout():
    wrong_owner = _model()
    wrong_owner["metadata"]["annotations"]["grafana.app/managerId"] = "different"
    with pytest.raises(ValueError, match="plugin/prometheus"):
        repair_dashboard(wrong_owner)

    broken_layout = _model()
    broken_layout["spec"]["panels"].pop(0)
    with pytest.raises(ValueError, match="layout has changed"):
        repair_dashboard(broken_layout)
