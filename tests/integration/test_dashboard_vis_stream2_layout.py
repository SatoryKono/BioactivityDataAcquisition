# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUnknownArgumentType=false
# pyright: reportUnknownMemberType=false
# pyright: reportUnknownParameterType=false
# pyright: reportUnknownVariableType=false
# pyright: reportAny=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""VIS-20260908 stream-2 layout contracts (#10247, #10248, #10252, #10257)."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.integration._grafana_test_support import (
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration

_CONTROL = Path("grafana/dashboards/bioetl-control-plane-v1.json")
_PROVIDER = Path("grafana/dashboards/bioetl-provider-health-v2.json")


def _panel(dashboard: dict, panel_id: int) -> dict:
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == panel_id
    )
    assert isinstance(panel, dict)
    return panel


def _organize(panel: dict) -> dict:
    transform = next(
        item
        for item in panel.get("transformations") or []
        if item.get("id") == "organize"
    )
    options = transform.get("options") or {}
    assert isinstance(options, dict)
    return options


def test_replay_anchor_tables_hide_internal_columns_and_rename_operator_fields() -> (
    None
):
    dashboard = load_dashboard(_CONTROL)
    compare = _panel(dashboard, 9406)
    excluded = _organize(compare)["excludeByName"]
    assert excluded["copy_mode"] is True
    assert excluded["copy_value"] is True
    assert excluded["Time"] is True
    assert _organize(compare)["renameByName"]["current_value_full"] == "Current"
    assert _organize(compare)["renameByName"]["checkpoint_value_full"] == "Checkpoint"
    assert _organize(compare)["excludeByName"]["current_value_short"] is True
    assert _organize(compare)["excludeByName"]["checkpoint_value_short"] is True
    assert _organize(compare)["excludeByName"].get("current_value_full") is not True
    assert _organize(compare)["excludeByName"].get("checkpoint_value_full") is not True
    tooltips = {
        override["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in override["properties"]
        }
        for override in compare["fieldConfig"]["overrides"]
        if override["matcher"].get("options") in {"Current", "Checkpoint"}
    }
    # Cell inspect returns the raw field. Current/Checkpoint therefore bind the
    # full hash; the short prefix is display-only so inspect can open the hash.
    assert tooltips["Current"]["custom.inspect"] is True
    assert tooltips["Checkpoint"]["custom.inspect"] is True
    for column in ("Current", "Checkpoint"):
        assert tooltips[column]["noValue"] == "UNKNOWN"
        mappings = tooltips[column]["mappings"]
        assert mappings[0]["type"] == "regex"
        assert mappings[0]["options"]["pattern"] == r"/^(\S{12})\S+$/"
        assert mappings[0]["options"]["result"]["text"] == "$1"
    compare = _panel(dashboard, 9406)
    assert compare["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    assert compare["options"]["footer"]["enablePagination"] is False
    evidence = _panel(dashboard, 9408)
    assert evidence["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    assert evidence["options"]["footer"]["enablePagination"] is True


def test_identity_values_and_gaps_use_short_values_and_compact_height() -> None:
    dashboard = load_dashboard(_CONTROL)
    panel = _panel(dashboard, 9408)
    assert _organize(panel)["renameByName"]["value_full"] == "Value"
    props = {
        prop["id"]: prop["value"]
        for override in panel["fieldConfig"]["overrides"]
        if override["matcher"].get("options") == "Value"
        for prop in override["properties"]
    }
    assert (
        props.get(
            "custom.inspect", panel["fieldConfig"]["defaults"]["custom"]["inspect"]
        )
        is True
    )
    assert panel["gridPos"]["w"] == 24
    assert panel["options"]["footer"]["enablePagination"] is True
    assert "Presence is not verification" in panel["description"]


def test_read_latency_defaults_to_p95_table_legend() -> None:
    """#10248 T4: p95 default, quantile selector, last/max legend table."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = _panel(dashboard, 111)
    assert len(panel.get("targets") or []) == 1
    expr = str((panel.get("targets") or [{}])[0].get("expr") or "")
    assert "$read_latency_quantile" in expr
    legend = (panel.get("options") or {}).get("legend") or {}
    assert legend.get("displayMode") == "table"
    assert "lastNotNull" in (legend.get("calcs") or [])
    assert "max" in (legend.get("calcs") or [])
    quantile = next(
        item
        for item in dashboard.get("templating", {}).get("list", [])
        if item.get("name") == "read_latency_quantile"
    )
    assert quantile.get("current", {}).get("value") == "0.95"
    assert str(quantile.get("description") or "").strip()
    reads = _panel(dashboard, 8806)
    axis = (
        (reads.get("fieldConfig") or {})
        .get("defaults", {})
        .get("custom", {})
        .get("axisLabel")
    )
    assert axis == "Reads per rate window"
    assert "Prometheus rate interval" in reads["description"]
    assert "$__rate_interval" in reads["targets"][0]["expr"]


def test_provider_severity_column_has_min_width_and_narrower_provider() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panel = _panel(dashboard, 9480)
    assert panel["options"]["cellHeight"] == "sm"
    assert panel["options"]["footer"]["enablePagination"] is True
    assert panel["fieldConfig"]["defaults"]["custom"]["minWidth"] >= 50
    names = _organize(panel)["renameByName"]
    assert names["provider"] == "Provider"
    assert names["check_result_display"] == "Result"
    assert "check_result" not in names
    result_fields = next(
        item["options"]["include"]["names"]
        for item in panel["transformations"]
        if item["id"] == "filterFieldsByName"
    )
    assert "check_result_display" in result_fields
    assert names["check_performed"] == "Performed"
    assert panel["gridPos"]["y"] >= 18
    assert not _PROVIDER.exists()


def test_nav_and_catalog_gaps_and_status_stats_stay_compact() -> None:
    for path in sorted(Path("grafana/dashboards").glob("*.json")):
        dashboard = load_dashboard(path)
        nav = _panel(dashboard, 1000)
        bus = ElementTree.fromstring(nav["options"]["content"])
        (catalog,) = bus.findall("./*[@class='bioetl-run-catalog']")
        assert "gap:6px" in catalog.attrib["style"]
        assert "margin-left:auto" in catalog.attrib["style"]
        assert "gap:3px 8px" in bus.attrib["style"]
        assert "padding:0 100px 0 2px" in bus.attrib["style"]
        rows = bus.findall("./div[@class='bioetl-nav-row']")
        assert len(rows) == 1
        assert "gap:4px" in rows[0].attrib["style"]
        assert "font-size:16px" in bus.attrib["style"]
    readiness = _panel(load_dashboard(_CONTROL), 9422)
    # F-03: value_and_name shows status_display plus explanation title.
    assert readiness["options"]["textMode"] == "value_and_name"
    assert readiness["options"]["reduceOptions"]["fields"] == "/.*/"
    projection = readiness["transformations"][-1]
    assert projection["id"] == "rowsToFields"
    assert projection["options"]["mappings"] == [
        {"fieldName": "explanation", "handlerKey": "field.name"},
        {"fieldName": "status_display", "handlerKey": "field.value"},
    ]
    assert readiness["fieldConfig"]["defaults"]["noValue"] == (
        "SELECT RUN if no Run ID is selected. "
        "SOURCE TIMEOUT / SOURCE QUEUE / SOURCE ERROR if the source failed."
    )
    assert readiness["options"]["text"]["valueSize"] >= 20
