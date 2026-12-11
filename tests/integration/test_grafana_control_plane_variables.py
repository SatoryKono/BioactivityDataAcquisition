"""Integration contracts for Grafana control-plane variable sources."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.integration._grafana_test_support import load_dashboard

pytestmark = pytest.mark.integration


def test_control_plane_dashboard_uses_control_plane_native_variable_sources() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    variable_map = {
        var.get("name"): var
        for var in dashboard.get("templating", {}).get("list", [])
        if var.get("name")
    }

    # Visible selectors consume dashboard_snapshot catalogs; the HTTP contract
    # lives on the hidden *_catalog_snapshot / run_catalog_status variables.
    scopes = {
        "pipeline_catalog_snapshot": {
            "dimension": ["pipeline"],
            "workflow": ["${workflow}"],
        },
        "run_type_catalog_snapshot": {
            "dimension": ["run_type"],
            "workflow": ["${workflow}"],
            "pipeline": ["${pipeline}"],
        },
    }
    for snapshot_name, expected_query in scopes.items():
        variable = variable_map[snapshot_name]
        assert variable["datasource"] == {
            "type": "yesoreyeram-infinity-datasource",
            "uid": "bioetl-ops-http",
        }
        query = variable["query"]
        assert query["queryType"] == "infinity"
        infinity = query["infinityQuery"]
        assert infinity["parser"] == "backend"
        assert infinity["source"] == "url"
        assert infinity.get("url_options", {}).get("method", "GET") == "GET"
        assert "expr" not in infinity
        url = urlsplit(infinity["url"])
        assert url.path == "/ops/control-plane/filter-options"
        query_params = parse_qs(url.query)
        assert query_params["response_shape"] == ["options"]
        assert query_params["allow_stale"] == ["1"]
        assert query_params["dashboard_snapshot"] == ["1"]
        for key, value in expected_query.items():
            assert query_params[key] == value

    assert variable_map["pipeline"]["definition"] == "${pipeline_catalog_snapshot:raw}"
    assert variable_map["run_type"]["definition"] == "${run_type_catalog_snapshot:raw}"
    assert variable_map["run_type"]["allValue"] == ".*"
    assert variable_map["run_type"]["multi"] is False
