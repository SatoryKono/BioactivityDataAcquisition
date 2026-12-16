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
    for pid in (9406, 9408):
        panel = _panel(dashboard, pid)
        assert panel["fieldConfig"]["defaults"]["custom"]["inspect"] is True
        assert panel["options"]["footer"]["enablePagination"] is True


def test_identity_values_and_gaps_use_short_values_and_compact_height() -> None:
    dashboard = load_dashboard(_CONTROL)
    panel = _panel(dashboard, 9408)
    assert _organize(panel)["renameByName"]["value_full"] == "Value"
    value = next(
        o
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"].get("options") == "Value"
    )
    props = {p["id"]: p["value"] for p in value["properties"]}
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
    assert "reads / $__interval" in str(axis)


def test_incident_timeseries_have_explicit_axis_labels() -> None:
    """#14385 UX-17: every Incident time series names its quantity on the axis."""
    expected = {
        207: "Phase duration p50",
        239: "Pipeline duration p50",
        240: "Records / $__interval",
        238: "Backlog records",
        131: "Manifest writes / $__rate_interval",
        112: "Fragments / $__rate_interval",
        134: "Drift events / $__rate_interval",
        8805: "Checkpoint events / $__rate_interval",
        135: "Replay lag",
        8807: "Ledger appends / $__rate_interval",
        105: "Checkpoint save p50",
        106: "Checkpoint admin p50",
        209: "Shutdown starts / $__rate_interval",
        210: "Shutdown completions / $__rate_interval",
        111: "Read latency",
        107: "Audit writes / $__rate_interval",
        108: "Audit queries / $__rate_interval",
        109: "Audit write p50",
        110: "Audit query p50",
    }
    for profile in ("dashboards", "dashboards-adaptive"):
        dashboard = load_dashboard(
            Path(f"grafana/{profile}/bioetl-incident-v1.json")
        )
        for panel_id, label in expected.items():
            panel = _panel(dashboard, panel_id)
            assert panel["type"] == "timeseries"
            assert (
                panel["fieldConfig"]["defaults"]["custom"]["axisLabel"]
                == label
            )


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
        assert "gap:4px" in catalog.attrib["style"]
        assert "gap:4px" in bus.attrib["style"]
        assert "padding:0 2px" in bus.attrib["style"]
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
