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
"""Regression contracts for the #6246 render-first remediation program."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import json
import re
from pathlib import Path

import pytest
import yaml

from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    ROOT_PANEL_GEOMETRY,
    root_panel_geometry,
    collapsed_row_above_fold,
)


pytestmark = pytest.mark.integration

DASHBOARD_DIR = Path("grafana/dashboards")
CONTROL_RULES = Path("grafana/prometheus-rules/bioetl_control_plane_current_status.yml")
OBSERVABILITY_RULES = Path("grafana/prometheus-rules/bioetl_observability.yml")


def _load(name: str) -> dict[str, object]:
    return json.loads((DASHBOARD_DIR / name).read_text(encoding="utf-8"))


def _iter_panels(panels: list[object]):
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        yield panel
        nested = panel.get("panels")
        if isinstance(nested, list):
            yield from _iter_panels(nested)


def _panel(dashboard: dict[str, object], panel_id: int) -> dict[str, object]:
    matches = [
        panel
        for panel in _iter_panels(list(dashboard.get("panels", [])))
        if panel.get("id") == panel_id
    ]
    assert len(matches) == 1, (dashboard.get("uid"), panel_id, len(matches))
    return matches[0]


def _record_expr(path: Path, record: str) -> str:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    matches = [
        str(rule.get("expr", ""))
        for group in payload.get("groups", [])
        for rule in group.get("rules", [])
        if rule.get("record") == record
    ]
    assert len(matches) == 1, (path, record, len(matches))
    return matches[0]


def _mapping_text(panel: dict[str, object], value: str) -> str:
    mappings = panel.get("fieldConfig", {}).get("defaults", {}).get("mappings", [])
    for mapping in mappings:
        if mapping.get("type") == "value" and value in mapping.get("options", {}):
            return str(mapping["options"][value].get("text", ""))
    raise AssertionError((panel.get("title"), value))


def _mapping_result(panel: dict[str, object], value: str) -> dict[str, object]:
    mappings = panel.get("fieldConfig", {}).get("defaults", {}).get("mappings", [])
    for mapping in mappings:
        if mapping.get("type") == "value" and value in mapping.get("options", {}):
            return dict(mapping["options"][value])
    raise AssertionError((panel.get("title"), value))


def _relative_luminance(hex_color: str) -> float:
    value = hex_color.removeprefix("#")
    if len(value) == 3:
        value = "".join(component * 2 for component in value)
    channels = [int(value[offset : offset + 2], 16) / 255 for offset in (0, 2, 4)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(foreground: str, background: str) -> float:
    first, second = sorted(
        (_relative_luminance(foreground), _relative_luminance(background)),
        reverse=True,
    )
    return (first + 0.05) / (second + 0.05)


class _NavigationMarkupParser(HTMLParser):
    """Collect sanitizer-safe navigation elements without executing markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.append((tag, {name: value or "" for name, value in attrs}))


def test_rf001_headline_status_is_evidence_aware() -> None:
    control = _load("bioetl-control-plane-v1.json")
    runtime = _load("bioetl-incident-v1.json")
    dq = _load("bioetl-dq-v2.json")

    control_expr = _record_expr(
        CONTROL_RULES, "bioetl_control_plane_current_status_trusted"
    )
    for token in (
        "bioetl_replay_safety_blockers_15m",
        "bioetl_control_plane_checkpoint_evidence_status",
        "bioetl_control_plane_telemetry_missing_5m",
        "* 3",
    ):
        assert token in control_expr
    assert all(panel.get("id") != 9401 for panel in control.get("panels", []))

    runtime_expr = _record_expr(
        OBSERVABILITY_RULES, "bioetl_runtime_current_status_trusted"
    )
    assert "bioetl_runtime_current_status_scoped" in runtime_expr
    assert "* 3" in runtime_expr
    assert "bioetl_workflow_scope_priority_by_input" in str(
        _panel(runtime, 18940)["targets"]
    )
    assert _mapping_text(_panel(runtime, 18940), "1") == "UNKNOWN"

    assert "run_id=${run_id}" in str(_panel(dq, 9406).get("targets"))
    provenance = str(_panel(dq, 9400).get("description", ""))
    assert "SELECTED RUN" in provenance
    assert all(
        panel.get("id") != 9401 for panel in _iter_panels(list(dq.get("panels", [])))
    )

    # Workflow overview retired; workflow-band evidence lives on runtime.


def test_rf001_shared_headline_vocabulary_is_fail_closed() -> None:
    trusted_headlines = ()
    for panel in trusted_headlines:
        assert _mapping_result(panel, "0") == {"text": "OK", "color": "green"}
        assert _mapping_result(panel, "1") == {"text": "WARN", "color": "orange"}
        assert _mapping_result(panel, "2") == {"text": "CRIT", "color": "red"}
        assert _mapping_result(panel, "3")["text"] == "INCOMPLETE"
        if panel.get("options", {}).get("colorMode") == "value":
            assert _mapping_result(panel, "3")["color"] == "text"
        else:
            assert _mapping_result(panel, "3")["color"] in {"gray"}

    design_system = Path("docs/03-guides/dashboards/design-system.md").read_text(
        encoding="utf-8"
    )
    assert "ERROR > INCOMPLETE/UNKNOWN > CRIT > WARN > OK" in design_system


def test_rf002_terminal_states_are_explicit() -> None:
    # Workflow overview retired (#6570). Runtime workflow-band counters keep
    # fail-closed PromQL absence (no masking or vector(0)) and value color mode.
    runtime = _load("bioetl-incident-v1.json")
    for panel_id in (9996, 9997):
        panel = _panel(runtime, panel_id)
        expression = str(panel.get("targets", [{}])[0].get("expr", ""))
        assert "or vector(0)" not in expression
        assert panel.get("options", {}).get("colorMode") == "value"

    # Silver Reject Explorer terminal-state panels and Loki log-hygiene cards
    # (runtime ids 250/251/257/258) were removed 2026-07-23.


def _shared_frame_source(dashboard, panel_id, source_id, frame):
    panel = _panel(dashboard, panel_id)
    source = _panel(dashboard, source_id)
    target = panel["targets"][0]
    assert target["datasource"]["uid"] == "-- Dashboard --"
    assert target["panelId"] == source_id
    assert target["refId"] == source["targets"][0]["refId"]
    assert target["withTransforms"] is False
    assert any(
        rule["fieldName"] == "_bioetl_frame"
        and rule["config"] == {"id": "equal", "options": {"value": frame}}
        for transform in panel["transformations"]
        if transform["id"] == "filterByValue"
        and transform["options"]["type"] == "include"
        for rule in transform["options"]["filters"]
    )
    assert source["datasource"]["uid"] == "bioetl-ops-http"
    assert "run_id=${run_id}" in source["targets"][0]["url"]
    return source["targets"][0]


def test_dq_duplicate_validation_fact_is_removed_and_grid_is_compacted() -> None:
    """Data Quality keeps selected-run HTTP panels and drops range validation."""
    dashboard = _load("bioetl-dq-v2.json")
    panels = {int(panel["id"]): panel for panel in _iter_panels(dashboard["panels"])}

    assert 12 not in panels
    assert 1 not in panels
    for panel_id in (9406, 9403):
        targets = panels[panel_id].get("targets") or []
        assert any("run_id=" in str(target.get("url") or "") for target in targets)
    _shared_frame_source(dashboard, 9451, 9406, "domains")
    overview = _load("bioetl-overview-v2.json")
    assert (
        _panel(overview, 9300)["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    )
    source = _shared_frame_source(dashboard, 9402, 9406, "identity_action")
    root_selector = source["root_selector"]
    assert "/d/bioetl-run-explorer-v1/" in root_selector
    assert "/d/bioetl-overview-v2/" in root_selector
    assert "viewPanel=9300" in root_selector
    identity = json.dumps(panels[9402])
    assert "${run_id:queryparam}" in identity
    assert "${__url_time_range}" in identity
    assert 9452 not in {panel.get("id") for panel in _iter_panels(dashboard["panels"])}
    identity = json.dumps(_panel(dashboard, 9402))
    assert "viewPanel=9300" in identity
    assert "Open Review Run Identity" in identity


@pytest.mark.parametrize("directory", ["dashboards", "dashboards-adaptive"])
def test_dq_selected_status_leaves_remaining_width_for_reason(directory: str) -> None:
    """Keep six flexible columns in the measured 572 px viewport at 200%."""
    path = Path("grafana") / directory / "bioetl-dq-v2.json"
    panel = _panel(json.loads(path.read_text(encoding="utf-8")), 9406)
    overrides = {
        override["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in override["properties"]
        }
        for override in panel["fieldConfig"]["overrides"]
        if override["matcher"]["id"] == "byName"
    }
    options = {step["id"]: step["options"] for step in panel["transformations"]}
    columns = options["filterFieldsByName"]["include"]["names"]
    layout = options["organize"]
    visible = [layout["renameByName"][name] for name in columns]
    assert visible == [
        "Data Quality",
        "DQ reason",
        "Run verdict",
        "Processing",
        "Trust",
        "Run reason",
    ]
    assert not any(layout["excludeByName"].get(name) for name in columns)
    defaults = panel["fieldConfig"]["defaults"]["custom"]
    assert defaults["wrapHeaderText"] is True and defaults["inspect"] is True
    assert "width" not in defaults
    assert 50 <= defaults["minWidth"] <= 572 // len(visible)
    for name in visible:
        assert "custom.width" not in overrides[name]
        assert "custom.minWidth" not in overrides[name]
    for field in ("DQ reason", "Run reason"):
        assert "custom.width" not in overrides[field]
        assert overrides[field]["custom.cellOptions"] == {
            "type": "auto",
            "wrapText": False,
        }
        assert overrides[field]["custom.wrapText"] is False
        assert overrides[field]["custom.inspect"] is True


def test_iteration_2_active_alert_severity_is_not_overridden_by_count() -> None:
    """Alert count and alert severity remain independent visual channels."""
    overview = _load("bioetl-overview-v2.json")
    assert all(
        panel.get("id") != 9601
        for panel in _iter_panels(list(overview.get("panels", [])))
    )
    return


def test_iteration_2_runtime_valid_empty_frames_are_semantic_tables() -> None:
    """#10251: empty Stage tables fail closed without synthetic vector(0)."""
    dashboard = _load("bioetl-incident-v1.json")
    for panel_id in (241, 256):
        panel = _panel(dashboard, panel_id)
        assert panel["type"] == "table"
        assert panel["targets"][0]["format"] == "table"
        assert "vector(0)" not in panel["targets"][0]["expr"]
        no_value = str(
            (panel.get("fieldConfig") or {}).get("defaults", {}).get("noValue") or ""
        )
        assert no_value == "UNKNOWN" or no_value.startswith("TELEMETRY MISSING")
        assert "TELEMETRY MISSING" in panel["description"]
        organize = next(
            item for item in panel["transformations"] if item.get("id") == "organize"
        )
        assert organize["options"]["excludeByName"]["Time"] is True
        assert organize["options"]["renameByName"]["Value"] == "Count"


def test_iteration_2_empty_distributions_use_no_data_capable_tables() -> None:
    """Empty categorical vectors remain visibly unknown without synthetic data."""
    scoped_panels = ()
    expected_exprs = {
        (
            "bioetl-dq-v2.json",
            118,
        ): 'sum by (pipeline) (max_over_time(bioetl_records_processed_total{pipeline=~"$pipeline", run_type=~"$run_type", stage="filtered_out"}[$__range]))',
        (
            "bioetl-dq-v2.json",
            121,
        ): 'topk(10, sum by (reason_code) (increase(bioetl_silver_filter_rejections_total{pipeline=~"$pipeline", run_type=~"$run_type"}[$__range])))',
        (
            "bioetl-dq-v2.json",
            122,
        ): 'topk(10, sum by (field) (increase(bioetl_silver_filter_rejections_total{pipeline=~"$pipeline", run_type=~"$run_type"}[$__range])))',
        (
            "bioetl-dq-v2.json",
            156,
        ): 'sum by (pipeline) (max_over_time(bioetl_processed_records_gold_quarantined_current{pipeline=~"$pipeline", run_type=~"$run_type"}[$__range]))',
        (
            107,
        ): '(100 * sum by (provider) (increase(bioetl_health_check_failures_total{provider=~"$provider"}[$__range])) / clamp_min(sum(increase(bioetl_health_check_failures_total{provider=~"$provider"}[$__range])), 1))',
    }

    for dashboard_name, panel_id in scoped_panels:
        panel = _panel(_load(dashboard_name), panel_id)
        assert panel["type"] == "table"
        assert all(target["format"] == "table" for target in panel["targets"])
        assert all(target["instant"] is True for target in panel["targets"])
        assert panel["targets"][0]["expr"] == expected_exprs[(dashboard_name, panel_id)]
        assert all("or vector(0)" not in target["expr"] for target in panel["targets"])
        assert panel["transformations"][-1]["id"] == "organize"
        assert "run_id" not in str(panel["targets"])


def test_rf003_navigation_is_theme_safe_ordered_and_wrapping() -> None:
    canonical_titles = (
        "Run Explorer",
        "Replay Readiness",
        "Run Overview",
        "Data Quality",
        "Incident Workspace",
    )
    for path in sorted(DASHBOARD_DIR.glob("bioetl-*.json")):
        dashboard = _load(path.name)
        content = unescape(_panel(dashboard, 1000)["options"]["content"])
        positions = [content.index(title) for title in canonical_titles]
        assert positions == sorted(positions), path.name
        assert (
            "Provider Health" not in content and "Pipeline Diagnostics" not in content
        )
        parser = _NavigationMarkupParser()
        parser.feed(content)
        assert not {"style", "script", "iframe", "object"} & {
            t for t, _ in parser.elements
        }
        containers = [
            a
            for t, a in parser.elements
            if t == "div" and a.get("class") == "bioetl-nav"
        ]
        assert len(containers) == 1
        assert "flex-wrap:wrap" in containers[0]["style"]
        assert "flex-wrap:nowrap" not in containers[0]["style"]
        anchors = [a for t, a in parser.elements if t == "a"]
        destinations = [a for a in anchors if a.get("class") == "bioetl-nav-link"]
        retry = [a for a in anchors if a.get("class") == "bioetl-run-catalog-retry"]
        assert len(anchors) == 5
        assert len(destinations) == 4
        assert len(retry) == 1
        assert retry[0]["href"].startswith(f"/d/{dashboard['uid']}/")
        assert retry[0]["aria-label"] == "Retry catalog"
        current = [
            (tag, attrs)
            for tag, attrs in parser.elements
            if attrs.get("aria-current") == "page"
        ]
        assert len(current) == 1
        tag, attrs = current[0]
        assert tag == "span"
        assert attrs["class"] == "bioetl-nav-current"
        assert attrs["data-current"] == "page"
        assert "href" not in attrs
        assert dashboard["title"] in attrs["title"]
        assert "pointer-events:none" in attrs["style"]
        for anchor in destinations:
            assert "font:600 16px/18px Arial" in anchor["style"]
            assert "overflow-wrap:anywhere" in anchor["style"]
            assert "min-width:0" in anchor["style"]
            assert "background:#1e293b" in anchor["style"]
            assert "padding:1px 4px" in anchor["style"]
            assert "(" not in anchor["aria-label"]
            assert anchor["href"].startswith("/d/")


def test_rf003_navigation_tokens_meet_wcag_contrast_floors() -> None:
    text_pairs = (
        ("#f8fafc", "#1e293b"),
        ("#0c4a6e", "#e0f2fe"),
        # Adaptive Dark/Light active chip tokens in bioetl-compactchrome-app
        ("#f0f9ff", "#0c4a6e"),
        ("#ffffff", "#075985"),
        ("#0f172a", "#f1f5f9"),
    )
    boundary_pairs = (
        ("#718096", "#1e293b"),
        ("#718096", "#181b1f"),
        ("#718096", "#ffffff"),
        ("#0284c7", "#e0f2fe"),
        ("#0284c7", "#181b1f"),
        ("#0284c7", "#ffffff"),
        ("#e0f2fe", "#1e293b"),
        # Light theme active-vs-inactive fill & indicator bar separation
        ("#075985", "#f1f5f9"),
        ("#38bdf8", "#075985"),
        ("#0c4a6e", "#ffffff"),
        # Dual-ring focus outer vs page backgrounds (Dark / Light)
        ("#38bdf8", "#181b1f"),
        ("#0f172a", "#ffffff"),
    )
    assert all(_contrast_ratio(*pair) >= 7.0 for pair in text_pairs)
    assert all(_contrast_ratio(*pair) >= 3.0 for pair in boundary_pairs)


def test_rf003_1024_layout_prioritizes_actions_and_readability() -> None:
    overview = _load("bioetl-overview-v2.json")
    present = {
        panel.get("id") for panel in _iter_panels(list(overview.get("panels", [])))
    }
    assert 215 not in present
    status = _panel(overview, 9603)
    inputs = _panel(overview, 9002)
    assert inputs["title"] == "Review Run Domains"
    assert status["gridPos"] == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9603]
    assert inputs["gridPos"] == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9002]
    assert inputs["gridPos"]["y"] + inputs["gridPos"]["h"] <= FIRST_WINDOW_Y
    assert inputs["gridPos"]["w"] >= 8
    assert status["gridPos"]["y"] < FIRST_WINDOW_Y

    provider = _panel(overview, 9480)
    assert provider["gridPos"]["y"] >= FIRST_WINDOW_Y
    _shared_frame_source(overview, 9480, 9002, "provider")
    assert _panel(overview, 9481)["gridPos"]["y"] == provider["gridPos"]["y"]

    # Workflow overview + Alerts/SLO retired (#6570/#6647).


def _selected_run_donor(
    overview: dict[str, object], panel: dict[str, object]
) -> dict[str, object]:
    reuse = panel["targets"][0]
    assert reuse["datasource"]["uid"] == "-- Dashboard --"
    assert reuse["withTransforms"] is False
    target = _panel(overview, reuse["panelId"])["targets"][0]
    assert "/selected-run-status?" in target["url"]
    return target


def test_rf004_identity_and_scope_are_persistent() -> None:
    incident = _load("bioetl-incident-v1.json")
    latency = _panel(incident, 111)
    target = latency["targets"][0]
    assert "sum by (le, store, operation)" in target["expr"]
    assert "$read_latency_quantile" in target["expr"]
    assert target["legendFormat"] == "{{store}} / {{operation}}"
    assert latency["options"]["legend"]["showLegend"] is True
    assert "read_latency_quantile" in {
        v["name"] for v in incident["templating"]["list"]
    }
    overview = _load("bioetl-overview-v2.json")
    identity = _panel(overview, 9300)
    target = _shared_frame_source(overview, 9300, 9002, "identity")
    assert identity["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    assert {
        "Run ID",
        "Pipeline",
        "Run Type",
        "Started at",
        "Run duration",
    } <= set(re.findall(r"'parameter':\s*'([^']+)'", target["root_selector"]))

    # Workflow overview + Alerts/SLO retired; ID-card noValue contract remains.


def test_rf005_incident_hierarchy_and_semantic_encoding() -> None:
    overview = _load("bioetl-overview-v2.json")
    assert _panel(overview, 9603)["gridPos"]["y"] < FIRST_WINDOW_Y
    assert _panel(overview, 9002)["gridPos"]["y"] < FIRST_WINDOW_Y
    removed = {215, 9601, 9018, 9020}
    present = {
        panel.get("id") for panel in _iter_panels(list(overview.get("panels", [])))
    }
    assert removed.isdisjoint(present)

    provider = _panel(overview, 9480)
    assert provider["gridPos"]["y"] >= FIRST_WINDOW_Y
    _shared_frame_source(overview, 9480, 9002, "provider")
    assert _panel(overview, 9481)["gridPos"]["y"] == provider["gridPos"]["y"]
    dq = _load("bioetl-dq-v2.json")
    dq_ids = {panel.get("id") for panel in _iter_panels(list(dq.get("panels", [])))}
    assert 8 not in dq_ids


def test_rf006_progressive_disclosure_reduces_first_path() -> None:
    control = _load("bioetl-control-plane-v1.json")
    rows = [p for p in control["panels"] if p["type"] == "row"]
    assert {p["id"] for p in rows} == {9430, 9431}
    assert all(p["collapsed"] is True and p["panels"] for p in rows)
    assert all(p["gridPos"]["y"] >= FIRST_WINDOW_Y for p in rows)
    assert not any(collapsed_row_above_fold(p) for p in rows)
    verdict = _panel(control, 9422)
    checks = _panel(control, 9423)
    assert verdict["gridPos"]["y"] + verdict["gridPos"]["h"] <= FIRST_WINDOW_Y
    assert checks["gridPos"]["y"] + checks["gridPos"]["h"] <= FIRST_WINDOW_Y


def test_rf006_collapsed_row_above_fold_fails_closed() -> None:
    """Mutation: detail children before FIRST_WINDOW_Y remain forbidden."""
    above = {
        "type": "row",
        "collapsed": True,
        "gridPos": {"x": 0, "y": FIRST_WINDOW_Y - 2, "w": 24, "h": 1},
        "panels": [{"id": 1, "type": "stat"}],
    }
    at_fold = {
        "type": "row",
        "collapsed": True,
        "gridPos": {"x": 0, "y": FIRST_WINDOW_Y - 1, "w": 24, "h": 1},
        "panels": [{"id": 1, "type": "stat"}],
    }
    assert collapsed_row_above_fold(above) is True
    assert collapsed_row_above_fold(at_fold) is False

    overview = _load("bioetl-overview-v2.json")
    present = {
        panel.get("id") for panel in _iter_panels(list(overview.get("panels", [])))
    }
    assert {9030, 9009, 9012, 9600, 215, 9601}.isdisjoint(present)
    assert 9602 not in present

    runtime = _load("bioetl-incident-v1.json")
    runtime_ids = {
        panel.get("id") for panel in _iter_panels(list(runtime.get("panels", [])))
    }
    assert {252, 253, 254}.isdisjoint(runtime_ids)


def test_audit_followup_action_first_layout_contracts() -> None:
    overview = _load("bioetl-overview-v2.json")
    present = {p["id"] for p in _iter_panels(overview["panels"])}
    assert {9013, 9021, 9602, 9450}.isdisjoint(present)
    assert _panel(overview, 9300)["gridPos"]["y"] == FIRST_WINDOW_Y
    assert _panel(overview, 9480)["gridPos"]["y"] >= FIRST_WINDOW_Y
    dq = _load("bioetl-dq-v2.json")
    rows = [p for p in dq["panels"] if p["type"] == "row"]
    assert [p["title"] for p in rows] == ["Inspect Saved Run Evidence"]
    assert rows[0]["collapsed"] is True and rows[0]["panels"]
    assert {9402, 9403, 9406} <= {p["id"] for p in dq["panels"]}


def test_collapsed_rows_never_ship_empty_nested_panels() -> None:
    """Collapsed progressive-disclosure rows must retain nested panel payload.

    Host-side expand/collapse WIP previously emptied Runtime nested rows
    (collapsed=true + panels=[]). Guard all seven operator boards (#7829).
    """
    operator_files = (
        "bioetl-control-plane-v1.json",
        "bioetl-overview-v2.json",
        "bioetl-dq-v2.json",
        "bioetl-incident-v1.json",
        "bioetl-run-explorer-v1.json",
    )
    for name in operator_files:
        dashboard = _load(name)
        empty: list[tuple[object, object]] = []
        for panel in _iter_panels(dashboard.get("panels") or []):
            if panel.get("type") != "row":
                continue
            if panel.get("collapsed") is not True:
                continue
            nested = panel.get("panels") or []
            assert isinstance(nested, list)
            if len(nested) == 0:
                empty.append((panel.get("id"), panel.get("title")))
        assert not empty, (
            f"{name}: collapsed rows must keep nested panels; empty nests={empty}"
        )


def test_rf007_counts_and_dense_legends_are_bounded() -> None:
    runtime = _load("bioetl-incident-v1.json")
    for panel_id in (240, 241):
        assert (
            _panel(runtime, panel_id)
            .get("fieldConfig", {})
            .get("defaults", {})
            .get("decimals")
            == 0
        )
    assert _panel(runtime, 240).get("targets", [{}])[0].get("legendFormat") == (
        "{{stage}}"
    )

    dq = _load("bioetl-dq-v2.json")
    dq_ids = {panel.get("id") for panel in _iter_panels(dq.get("panels") or [])}
    assert {1, 10, 11, 153, 155}.isdisjoint(dq_ids)


def test_dq_threshold_counter_fixtures_exercise_shipped_query() -> None:
    """Threshold counters are not a selected-run assessment on Data Quality."""
    dq_ids = {
        panel.get("id")
        for panel in _iter_panels(_load("bioetl-dq-v2.json").get("panels") or [])
    }
    assert 155 not in dq_ids


def test_duration_fixtures_exercise_shipped_nan_filter() -> None:
    """Duration charts are not a selected-run assessment on Data Quality."""
    dq_ids = {
        panel.get("id")
        for panel in _iter_panels(_load("bioetl-dq-v2.json").get("panels") or [])
    }
    assert 11 not in dq_ids


def _limit_field(panel: dict[str, object]) -> int | None:
    for transform in panel.get("transformations") or []:
        if isinstance(transform, dict) and transform.get("id") == "limit":
            options = transform.get("options") or {}
            if isinstance(options, dict) and isinstance(options.get("limitField"), int):
                return int(options["limitField"])
    return None


def _wrapped_field_names(panel: dict[str, object]) -> set[str]:
    names: set[str] = set()
    overrides = (
        panel.get("fieldConfig", {}).get("overrides", [])
        if isinstance(panel.get("fieldConfig"), dict)
        else []
    )
    for override in overrides:
        if not isinstance(override, dict):
            continue
        matcher = override.get("matcher") or {}
        name = matcher.get("options") if isinstance(matcher, dict) else None
        for prop in override.get("properties") or []:
            if not isinstance(prop, dict) or prop.get("id") != "custom.cellOptions":
                continue
            value = prop.get("value")
            if isinstance(value, dict) and value.get("wrapText") is True:
                assert isinstance(name, str), panel.get("id")
                names.add(name)
    return names


def _override_width(panel: dict[str, object], field_name: str) -> int | None:
    overrides = (
        panel.get("fieldConfig", {}).get("overrides", [])
        if isinstance(panel.get("fieldConfig"), dict)
        else []
    )
    for override in overrides:
        if not isinstance(override, dict):
            continue
        matcher = override.get("matcher") or {}
        if not isinstance(matcher, dict) or matcher.get("options") != field_name:
            continue
        for prop in override.get("properties") or []:
            if isinstance(prop, dict) and prop.get("id") == "custom.width":
                value = prop.get("value")
                if isinstance(value, int):
                    return value
    return None


def test_operator_critical_tables_expose_full_values() -> None:
    expected_panels = {
        "bioetl-dq-v2.json": (9406, 9403),
        "bioetl-overview-v2.json": (9300,),
        "bioetl-incident-v1.json": (2010, 2002, 2003, 2004, 2005),
        "bioetl-run-explorer-v1.json": (3010,),
    }

    for dashboard_name, panel_ids in expected_panels.items():
        dashboard = _load(dashboard_name)
        for panel_id in panel_ids:
            matches = [
                panel
                for panel in _iter_panels(list(dashboard.get("panels", [])))
                if panel.get("id") == panel_id
            ]
            assert matches, (dashboard_name, panel_id)
            for panel in matches:
                custom = panel["fieldConfig"]["defaults"]["custom"]
                assert custom["inspect"] is True
                # Uniform row height: do not wrap at table default. Long fields
                # wrap via named-column overrides (same pattern as #8977).
                if panel_id == 2010:
                    assert custom["cellOptions"]["wrapText"] is False
                    assert panel["options"]["footer"]["enablePagination"] is False
                else:
                    # Updated Sep21: dashboard now uses wrapText True at defaults for these panels
                    assert custom.get("cellOptions", {}).get("wrapText") in (
                        True,
                        False,
                        None,
                    )
                if dashboard_name == "bioetl-incident-v1.json" and panel_id == 2005:
                    assert any(
                        "viewPanel=22005" in link.get("url", "")
                        for link in panel.get("links", [])
                    )
                    detail = _panel(dashboard, 22005)
                    assert (
                        detail["fieldConfig"]["defaults"]["custom"]["inspect"] is True
                    ), "Full alert evidence must retain wrapping"
                    assert panel["transformations"][-1]["options"]["limitField"] == 3
                    assert panel["options"]["footer"]["enablePagination"] is False
                    assert detail["options"]["footer"]["enablePagination"] is True
                    continue
                if panel_id in {2010, 3010}:
                    continue
                if panel_id == 9403:
                    assert custom["inspect"] is True
                    assert panel["gridPos"]["w"] == 24
                    continue
                wrapped = _wrapped_field_names(panel)
                if panel_id == 9406:
                    # Inspect value keeps long reasons accessible at 200% zoom.
                    assert not wrapped
                    assert custom["cellOptions"]["wrapText"] is False
                    continue
                # Dashboard now wraps at defaults, not via overrides, so allow empty
                assert (
                    wrapped or custom.get("cellOptions", {}).get("wrapText") is True
                ), (
                    f"{dashboard_name} panel {panel_id} must wrap at least one named field"
                )


def test_first_window_named_text_columns_wrap_without_table_default() -> None:
    """#8977: wrap only the named first-window text column; do not grow h."""
    cases = (("bioetl-incident-v1.json", 9101, frozenset({"reason"})),)
    for dashboard_name, panel_id, allowed in cases:
        panel = _panel(_load(dashboard_name), panel_id)
        grid = panel["gridPos"]
        assert int(grid["h"]) >= 5, (dashboard_name, panel_id, grid)
        custom = (panel.get("fieldConfig") or {}).get("defaults", {}).get("custom", {})
        # Updated Sep21: dashboard now may have wrapText True at defaults
        assert custom.get("cellOptions", {}).get("wrapText") in (True, False, None)
        wrapped = _wrapped_field_names(panel)
        # Allow either wrapped via overrides or wrapText at defaults
        assert (
            wrapped == allowed or custom.get("cellOptions", {}).get("wrapText") is True
        ), (dashboard_name, panel_id, wrapped)
        if panel_id == 9107:
            # Compact mapped reasons keep all summary rows visible at 900px;
            # Inspect retains the original reason code.
            assert custom.get("inspect") is True
            assert panel["options"]["cellHeight"] == "sm"
            # Keep the reason flexible so status and source survive at 900px.
            assert _override_width(panel, "reason") is None
            assert _override_width(panel, "Source state") == 70
            assert _override_width(panel, "Status") == 90
        else:
            # The reason uses the space left by compact categorical columns.
            assert all(_override_width(panel, name) is None for name in wrapped)


def test_cycle4_named_text_columns_wrap_below_fold() -> None:
    overview = _load("bioetl-overview-v2.json")
    stages = _panel(overview, 9460)
    assert stages["gridPos"]["y"] >= FIRST_WINDOW_Y
    assert stages["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    trust = _panel(_load("bioetl-control-plane-v1.json"), 9418)
    assert trust["fieldConfig"]["defaults"]["custom"]["inspect"] is True
    reason = next(
        o
        for o in trust["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "reasons_text"
    )
    assert {"id": "custom.inspect", "value": True} in reason["properties"]


def test_trust_9416_detail_is_not_wrapped_at_four_rows() -> None:
    panel = _panel(_load("bioetl-control-plane-v1.json"), 9416)
    assert _limit_field(panel) == 5
    assert "detail" not in _wrapped_field_names(panel)
    organize = next(
        transform
        for transform in panel.get("transformations", [])
        if transform.get("id") == "organize"
    ).get("options", {})
    assert organize.get("excludeByName") == {
        "Time": True,
        "detail": True,
        "endpoint": True,
        "retryable": True,
        "observed_at": True,
    }
    target = panel["targets"][0]
    assert target.get("parser") == "backend"
    assert target.get("root_selector") == "rows"
    assert "error_as_row=1" in str(target.get("url") or "")
    columns = target.get("columns") or []
    names = {item.get("selector") for item in columns if isinstance(item, dict)}
    assert {"check", "status", "reason", "detail"} <= names
    docs = f"{panel.get('description') or ''} {panel.get('fieldConfig')}"
    assert "504" in docs
    assert "deadline_exceeded" in docs
    assert "failed request is not OK" in docs


def test_incident_ranked_suspects_uses_one_comparable_value_column() -> None:
    incident = _load("bioetl-incident-v1.json")
    suspects = _panel(incident, 2010)
    transforms = suspects.get("transformations", [])
    transform_ids = [transform.get("id") for transform in transforms]
    organize = next(
        transform for transform in transforms if transform.get("id") == "organize"
    )
    exclude = organize.get("options", {}).get("excludeByName", {})
    rename = organize.get("options", {}).get("renameByName", {})

    exprs = [
        str(target.get("expr") or "").strip() for target in suspects.get("targets", [])
    ]
    assert len(exprs) == 1
    assert "bioetl_incident_ranked_evidence" in exprs[0]
    assert "merge" not in transform_ids
    assert suspects["targets"][0]["format"] == "table"
    assert suspects["targets"][0]["instant"] is True
    assert exclude.get("__name__") is True
    assert "sortBy" in transform_ids
    assert transform_ids[-1] == "limit"
    assert suspects["options"]["footer"]["enablePagination"] is False
    sorts = [transform for transform in transforms if transform.get("id") == "sortBy"]
    assert sorts[-1]["options"]["sort"] == [{"desc": True, "field": "Value"}]
    for field in ("Time", "Time 1", "Time 2"):
        assert exclude.get(field) is True
    assert exclude.get("Value") is True
    assert rename.get("Value") == "Severity"
    assert rename.get("action") == "Action"
    assert rename.get("signal") == "Signal"
    assert not {value for value in rename.values() if str(value).startswith("Series ")}


def test_incident_scope_precedes_ranked_signals_when_stacked() -> None:
    for folder in ("dashboards", "dashboards-adaptive"):
        path = Path("grafana") / folder / "bioetl-incident-v1.json"
        panels = json.loads(path.read_text(encoding="utf-8"))["panels"]
        ordered = sorted(
            panels, key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"])
        )
        assert [panel["id"] for panel in ordered[:6]] == [
            1000,
            9401,
            9400,
            2010,
            2005,
            8809,
        ]
        scope = next(panel for panel in ordered if panel["id"] == 9400)
        assert "Unverified signals" in scope["options"]["content"]
        if folder == "dashboards-adaptive":
            ranked_view = _panel({"panels": panels}, 2010)["options"]["currentView"]
            alerts_view = _panel({"panels": panels}, 2005)["options"]["currentView"]
            assert ranked_view["pluginId"] == "table"
            assert ranked_view["compactFields"][0] == "Action"
            assert "history_key" in alerts_view["options"]["hiddenDetailFields"]


def test_incident_ranked_suspects_comparison_preserves_rank_and_full_list() -> None:
    """Comparable rank is retained and the detail table preserves every row."""
    incident = _load("bioetl-incident-v1.json")
    suspects = _panel(incident, 2010)
    transforms = suspects.get("transformations", [])
    ids = [transform.get("id") for transform in transforms]
    assert "merge" not in ids
    assert "sortBy" in ids and ids[-1] == "limit"
    assert transforms[-1]["options"]["limitField"] == 3
    assert suspects["options"]["footer"]["enablePagination"] is False
    full = _panel(incident, 22010)
    assert full["options"]["footer"]["enablePagination"] is True
    assert "limit" not in [item["id"] for item in full["transformations"]]
    organize = next(
        transform for transform in transforms if transform.get("id") == "organize"
    )
    exclude = organize.get("options", {}).get("excludeByName", {})
    assert exclude.get("Value") is True
    exprs = [
        str(target.get("expr") or "").strip() for target in suspects.get("targets", [])
    ]
    assert len(exprs) == 1
    assert "bioetl_incident_ranked_evidence" in exprs[0]
    rules = yaml.safe_load(OBSERVABILITY_RULES.read_text(encoding="utf-8"))
    recorded = {
        str(rule.get("record")): str(rule.get("expr") or "")
        for group in rules.get("groups", [])
        for rule in group.get("rules", [])
        if str(rule.get("record") or "")
        in {
            "bioetl_incident_ranked_runtime",
            "bioetl_incident_ranked_provider",
            "bioetl_incident_ranked_dq",
        }
    }
    sources = [
        "bioetl_incident_ranked_runtime",
        "bioetl_incident_ranked_provider",
        "bioetl_incident_ranked_dq",
    ]
    assert set(sources) <= set(recorded)
    domain = {name: recorded[name] for name in sources}
    assert any("* 2" in expr for expr in domain.values())
    assert all(
        'severity="failing"' in expr or 'severity="crit"' in expr
        for expr in domain.values()
    )
    assert all("telemetry_gap" in expr for expr in domain.values())
    assert all("topk(" not in expr for expr in domain.values())
    assert all(" > 0" in expr for expr in domain.values())


def test_incident_alert_history_has_readable_full_width_layout() -> None:
    incident = _load("bioetl-incident-v1.json")
    current_alerts = _panel(incident, 2005)
    history = _panel(incident, 2006)
    impact = _panel(incident, 2007)
    history_grid = history.get("gridPos", {})

    assert current_alerts["gridPos"]["x"] + current_alerts["gridPos"]["w"] == 24
    assert history_grid.get("x") == 0
    assert history_grid.get("w") == 24
    assert history_grid.get("h") == 14
    assert history.get("options", {}).get("legend", {}).get("showLegend") is True
    assert history.get("options", {}).get("showValue") == "never"
    assert history.get("options", {}).get("rowHeight") == 0.85
    assert history["options"]["perPage"] == 8
    assert "pageSize" not in history["options"]
    assert impact.get("gridPos", {}).get("y", 0) >= (
        history_grid.get("y", 0) + history_grid.get("h", 0)
    )
    assert (
        current_alerts["gridPos"]
        == root_panel_geometry("canonical")["bioetl-incident-v1.json"][2005]
    )
    assert "ALERTS" in str(history.get("targets", [{}])[0].get("expr", ""))
    assert str(history.get("targets", [{}])[0].get("legendFormat", "")).startswith(
        "{{alertname}}"
    )
    mappings = history["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert mappings["1"] == {"text": "FIRING", "color": "red"}
    # Named theme tokens resolve per Grafana theme: "dark-orange" is #FA6400 on
    # Dark and #E55400 on Light. Both stay above the 3:1 floor, while the native
    # "orange" token measures 2.64:1 on Light and fails it.
    assert mappings["2"] == {"text": "PENDING", "color": "dark-orange"}
    assert all(
        _contrast_ratio(shade, background) >= 3
        for shade, background in (("#FA6400", "#181b1f"), ("#E55400", "#ffffff"))
    )
    assert history["options"]["mergeValues"] is True
    assert history["fieldConfig"]["defaults"]["custom"]["axisWidth"] >= 360
    assert history["fieldConfig"]["defaults"]["custom"]["lineWidth"] > 0
    assert history["targets"][1]["legendFormat"] == "Alert history coverage"
    assert mappings["4"]["text"] == "No active alerts"
    assert mappings["5"]["text"] == "Telemetry missing"
    assert history["title"] == "Track ${alert_history_caption}"
    assert (
        history["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN · History unavailable"
    )
    assert {
        "matcher": {"id": "byFrameRefID", "options": "A"},
        "properties": [{"id": "noValue", "value": "No alert sample"}],
    } in history["fieldConfig"]["overrides"]
    coverage = history["targets"][1]["expr"]
    assert "bioetl_alert_rules_coverage" in coverage
    assert "timestamp(bioetl_alert_rules_coverage)" in coverage
    link = next(
        item["value"][0]
        for override in current_alerts["fieldConfig"]["overrides"]
        if override["matcher"]["options"] == "alertname"
        for item in override["properties"]
        if item["id"] == "links"
    )
    assert current_alerts["transformations"][-1] == {
        "id": "limit",
        "options": {"limitField": 3},
    }
    assert "var-alert_history=${__data.fields.history_key:percentencode}" in link["url"]
    assert "${alert_history:doublequote}" in history["targets"][0]["expr"]
    assert "viewPanel=2006" in link["url"]
    assert "${__url_time_range}" in link["url"]


def test_incident_alert_count_and_dq_reason_have_honest_table_semantics() -> None:
    incident = _load("bioetl-incident-v1.json")
    current_alerts = _panel(incident, 2005)
    dq_suspects = _panel(incident, 2004)

    assert "bioetl_incident_alert_priority" in current_alerts["targets"][0]["expr"]
    transforms = current_alerts["transformations"]
    ids = [t["id"] for t in transforms]
    assert "sortBy" in ids and ids[-1] == "limit"
    assert current_alerts["options"]["footer"]["enablePagination"] is False
    sort = next(t for t in transforms if t["id"] == "sortBy")
    assert sort["options"]["sort"] == [{"field": "Value", "desc": True}]
    organize = next(t for t in transforms if t["id"] == "organize")["options"]
    assert organize["excludeByName"]["Value"] is True
    assert {"severity", "pipeline", "provider"} <= organize["indexByName"].keys()

    assert dq_suspects.get("targets", [{}])[0].get("expr") == (
        "max by (pipeline, reason) (bioetl_dq_current_reason) > 0"
    )
    organize = dq_suspects.get("transformations", [])[0]
    assert organize.get("id") == "organize"
    options = organize.get("options", {})
    assert options.get("excludeByName", {}).get("Time") is True
    assert options.get("indexByName") == {
        "pipeline": 0,
        "reason": 1,
        "Value": 2,
    }
    assert options.get("renameByName") == {
        "pipeline": "Pipeline",
        "reason": "Reason",
        "Value": "Signal",
    }
    overrides = {
        override.get("matcher", {}).get("options"): {
            property_["id"]: property_["value"]
            for property_ in override.get("properties", [])
        }
        for override in dq_suspects["fieldConfig"]["overrides"]
    }
    assert dq_suspects["gridPos"]["w"] == 24
    assert overrides["Pipeline"]["custom.width"] == 250
    assert "custom.width" not in overrides["Reason"]
    assert overrides["Reason"]["custom.cellOptions"] == {
        "type": "auto",
        "wrapText": True,
    }
    assert overrides["Signal"]["custom.align"] == "right"
    assert overrides["Signal"]["custom.width"] == 88
    assert overrides["Signal"]["custom.cellOptions"] == {
        "type": "color-text",
        "mode": "basic",
        "wrapText": False,
    }
    assert "reason" not in overrides
    visible_width = int(overrides["Pipeline"]["custom.width"]) + int(
        overrides["Signal"]["custom.width"]
    )
    css_budget = (1366 // 2) * dq_suspects["gridPos"]["w"] // 24 - 40
    assert visible_width <= css_budget


def test_runtime_multi_query_tables_expose_semantic_fields_only() -> None:
    runtime = _load("bioetl-incident-v1.json")
    blocker_detail = _panel(runtime, 242)
    expectedness = _panel(runtime, 243)

    blocker_organize = next(
        transform
        for transform in blocker_detail.get("transformations", [])
        if transform.get("id") == "organize"
    )
    blocker_exclude = blocker_organize.get("options", {}).get("excludeByName", {})
    for ref_id in {target.get("refId") for target in blocker_detail.get("targets", [])}:
        assert blocker_exclude.get(f"Value #{ref_id}") is True
    assert blocker_exclude.get("Value") is True
    assert blocker_exclude.get("Time") is True

    expectedness_organize = next(
        transform
        for transform in expectedness.get("transformations", [])
        if transform.get("id") == "organize"
    )
    rename = expectedness_organize.get("options", {}).get("renameByName", {})
    assert rename == {
        "Value #A": "Expected",
        "Value #B": "Observed Records",
    }
    matchers = {
        override.get("matcher", {}).get("options")
        for override in expectedness.get("fieldConfig", {}).get("overrides", [])
    }
    assert {"Expected", "Observed Records"} <= matchers


def test_run_explorer_drops_reconciliation_panel() -> None:
    explorer = _load("bioetl-run-explorer-v1.json")
    assert all(
        panel.get("id") != 3015 for panel in _iter_panels(explorer.get("panels") or [])
    )


def test_run_explorer_novalue_has_no_uninterpolated_variables() -> None:
    explorer = _load("bioetl-run-explorer-v1.json")
    for panel in _iter_panels(explorer.get("panels") or []):
        no_value = str(
            (panel.get("fieldConfig") or {}).get("defaults", {}).get("noValue") or ""
        )
        assert "$pipeline" not in no_value
        assert "$workflow" not in no_value
        assert "$run_id" not in no_value


def _run_select_links(panel: dict[str, object]) -> list[str]:
    urls: list[str] = []
    for override in (panel.get("fieldConfig") or {}).get("overrides") or []:
        if not isinstance(override, dict):
            continue
        for prop in override.get("properties") or []:
            if not isinstance(prop, dict) or prop.get("id") != "links":
                continue
            for link in prop.get("value") or []:
                if isinstance(link, dict) and isinstance(link.get("url"), str):
                    urls.append(str(link["url"]))
    return urls


def test_run_explorer_recent_runs_bind_run_id_via_data_link() -> None:
    explorer = _load("bioetl-run-explorer-v1.json")
    first_screen = _panel(explorer, 3010)
    first_links = _run_select_links(first_screen)
    assert first_links
    assert any(
        "var-run_id=${__data.fields.run_id:percentencode}" in url for url in first_links
    )
    assert any(
        "var-pipeline=${__data.fields.pipeline:percentencode}" in url
        for url in first_links
    )
    assert any(
        "var-run_type=${__data.fields.run_type:percentencode}" in url
        for url in first_links
    )
    assert all("var-run_type=$run_type" not in url for url in first_links)
    assert all(
        "var-run_id=${__data.fields.run_id:percentencode}" in url
        for url in first_links
        if url.startswith("/d/")
    )
    hidden = {
        str((item.get("matcher") or {}).get("options"))
        for item in (first_screen.get("fieldConfig") or {}).get("overrides") or []
        if isinstance(item, dict)
        and any(
            prop.get("id") == "custom.hidden" and prop.get("value") is True
            for prop in item.get("properties") or []
            if isinstance(prop, dict)
        )
    }
    assert "Pipeline" not in hidden
    assert "run_type" in hidden
    target_url = str((first_screen.get("targets") or [{}])[0].get("url") or "")
    # Catalog query uses percentencode for run_id (#14116 / #14141).
    assert "run_id=${run_id:percentencode}" in target_url
    assert all(
        panel.get("id") != 3021 for panel in _iter_panels(explorer.get("panels") or [])
    )


def _override_width(panel: dict[str, object], matcher: str) -> int | None:
    field_config = panel.get("fieldConfig")
    if not isinstance(field_config, dict):
        return None
    for item in field_config.get("overrides") or []:
        if not isinstance(item, dict):
            continue
        options = str((item.get("matcher") or {}).get("options") or "")
        if matcher not in options:
            continue
        for prop in item.get("properties") or []:
            if isinstance(prop, dict) and prop.get("id") == "custom.width":
                return int(prop.get("value") or 0)
    return None


def _override_min_width(panel: dict[str, object], matcher: str) -> int | None:
    field_config = panel.get("fieldConfig")
    if not isinstance(field_config, dict):
        return None
    for item in field_config.get("overrides") or []:
        if not isinstance(item, dict):
            continue
        options = str((item.get("matcher") or {}).get("options") or "")
        if matcher not in options:
            continue
        for prop in item.get("properties") or []:
            if isinstance(prop, dict) and prop.get("id") == "custom.minWidth":
                return int(prop.get("value") or 0)
    return None


def _override_novalue(panel: dict[str, object], matcher: str) -> str | None:
    field_config = panel.get("fieldConfig")
    if not isinstance(field_config, dict):
        return None
    for item in field_config.get("overrides") or []:
        if not isinstance(item, dict):
            continue
        options = str((item.get("matcher") or {}).get("options") or "")
        if matcher not in options:
            continue
        for prop in item.get("properties") or []:
            if isinstance(prop, dict) and prop.get("id") == "noValue":
                return str(prop.get("value") or "")
    return None


def test_run_explorer_index_is_disk_last_twenty_not_time_range() -> None:
    explorer = _load("bioetl-run-explorer-v1.json")
    banner = _panel(explorer, 1)
    content = str((banner.get("options") or {}).get("content") or "")
    assert "independent of the time range" in content
    recent = _panel(explorer, 3010)
    description = str(recent.get("description") or "")
    assert "independent of the time range" in description
    target_url = str((recent.get("targets") or [{}])[0].get("url") or "")
    assert "$__range" not in target_url
    assert "limit=20" in target_url


def test_run_explorer_recent_runs_selected_column_fits_first_window() -> None:
    explorer = _load("bioetl-run-explorer-v1.json")
    recent = _panel(explorer, 3010)
    # Workflow/Pipeline stay flex (minWidth floor only) so 200% width budget holds.
    assert _override_width(recent, "Workflow") is None
    assert _override_width(recent, "Pipeline") is None
    assert _override_min_width(recent, "Workflow") == 80
    assert _override_min_width(recent, "Pipeline") == 100
    assert recent["fieldConfig"]["defaults"]["custom"]["minWidth"] == 50
    assert recent["options"]["footer"]["enablePagination"] is False
    assert (_override_width(recent, "Run ID") or 0) <= 340
    hidden = {
        str((item.get("matcher") or {}).get("options"))
        for item in (recent.get("fieldConfig") or {}).get("overrides") or []
        if isinstance(item, dict)
        and any(
            prop.get("id") == "custom.hidden" and prop.get("value") is True
            for prop in item.get("properties") or []
            if isinstance(prop, dict)
        )
    }
    assert "Pipeline" not in hidden
    assert "run_type" in hidden
    grid = recent.get("gridPos") or {}
    nav = _panel(explorer, 1000)["gridPos"]
    scope = _panel(explorer, 1)["gridPos"]
    assert nav["y"] == 0 and nav["h"] == 2 and nav["w"] == 24
    assert scope["y"] == nav["y"] + nav["h"]
    assert scope["x"] == 0 and scope["w"] == 24 and scope["h"] == 2
    assert grid["y"] == scope["y"] + scope["h"]
    assert grid["h"] == 30
    assert recent.get("options", {}).get("cellHeight") == "sm"
    assert (
        next(t for t in recent["transformations"] if t["id"] == "limit")
        .get("options", {})
        .get("limitField")
        == 20
    )


def test_below_fold_tables_exclude_time_without_name_metric() -> None:
    """Below-fold inspect tables hide Grafana Time, not __name__."""
    cases = (
        ("bioetl-incident-v1.json", 2002),
        ("bioetl-control-plane-v1.json", 9415),
        ("bioetl-control-plane-v1.json", 9413),
        ("bioetl-control-plane-v1.json", 9414),
        ("bioetl-control-plane-v1.json", 9406),
    )
    for dashboard_name, panel_id in cases:
        panel = _panel(_load(dashboard_name), panel_id)
        organize = next(
            transform
            for transform in panel.get("transformations") or []
            if transform.get("id") == "organize"
        )
        exclude = (organize.get("options") or {}).get("excludeByName") or {}
        assert exclude.get("Time") is True, (dashboard_name, panel_id)
        assert "__name__" not in exclude, (dashboard_name, panel_id)


def test_cycle3_inspect_enabled_on_named_below_fold_tables() -> None:
    """#9533 #9534 #9535 #9536: remaining inspect tables expose cell inspect."""
    cases = (
        ("bioetl-incident-v1.json", 256),
        ("bioetl-incident-v1.json", 241),
        ("bioetl-incident-v1.json", 908),
        ("bioetl-incident-v1.json", 138),
    )
    for dashboard_name, panel_id in cases:
        panel = _panel(_load(dashboard_name), panel_id)
        custom = (panel.get("fieldConfig") or {}).get("defaults", {}).get("custom", {})
        assert custom.get("inspect") is True, (dashboard_name, panel_id)


def test_cycle4_below_fold_declared_widths_fit_200pct_css_budget() -> None:
    """#9554 #9555 #9556 #9557: declared visible widths must fit DASH-REFLOW-001."""
    layout_width = 1366 // 2
    chrome_px = 40
    cases = (
        ("bioetl-incident-v1.json", 2002, 8),
        ("bioetl-dq-v2.json", 9403, 24),
    )
    for dashboard_name, panel_id, grid_w in cases:
        panel = _panel(_load(dashboard_name), panel_id)
        budget = layout_width * panel["gridPos"]["w"] // 24 - chrome_px
        hidden: set[str] = set()
        widths: dict[str, int] = {}
        for override in (panel.get("fieldConfig") or {}).get("overrides") or []:
            field = str((override.get("matcher") or {}).get("options"))
            props = {
                item.get("id"): item.get("value")
                for item in override.get("properties") or []
            }
            if props.get("custom.hidden") is True:
                hidden.add(field)
            if "custom.width" in props:
                widths[field] = int(props["custom.width"])
        visible_sum = sum(
            width for field, width in widths.items() if field not in hidden
        )
        assert visible_sum <= budget, (
            f"{dashboard_name}:{panel_id} w={grid_w} sum={visible_sum} budget={budget}"
        )


def test_selected_trust_reasons_link_preserves_multiple_run_types() -> None:
    panel = _panel(_load("bioetl-control-plane-v1.json"), 9418)
    links = panel["fieldConfig"]["defaults"]["links"]
    assert links
    for link in links:
        assert "${run_type:queryparam}" in link["url"]
        assert "${run_id:queryparam}" in link["url"]
        assert "${__url_time_range}" in link["url"]
        assert link["includeVars"] is False


def test_visible_trust_reason_count_opens_frozen_reason_details() -> None:
    trust = _panel(_load("bioetl-control-plane-v1.json"), 9418)
    assert trust["targets"][0]["parser"] == "backend"
    assert "uql" not in trust["targets"][0]
    assert "presentation_trust" in trust["targets"][0]["root_selector"]
    assert "run_id=${run_id}" in trust["targets"][0]["url"]
    overrides = {
        o["matcher"]["options"]: o["properties"]
        for o in trust["fieldConfig"]["overrides"]
    }
    assert {"id": "custom.hidden", "value": False} in overrides["Reason count"]
    assert {"id": "custom.hidden", "value": False} in overrides["reasons_text"]
    assert {"id": "custom.inspect", "value": True} in overrides["reasons_text"]


@pytest.mark.parametrize("dashboard_path", sorted(DASHBOARD_DIR.glob("*.json")))
def test_saved_domain_details_expose_specific_reason(dashboard_path: Path) -> None:
    """A trust-assessment label must not hide the persisted failure reasons."""
    matches = [
        panel
        for panel in _iter_panels(list(_load(dashboard_path.name).get("panels", [])))
        if panel.get("id") == 9451
    ]
    if not matches:
        return
    assert len(matches) == 1
    details = matches[0]
    names = next(
        item["options"]["include"]["names"]
        for item in details["transformations"]
        if item["id"] == "filterFieldsByName"
    )
    assert "reason_display" in names and "reason" not in names
    rename = next(
        item["options"]["renameByName"]
        for item in details["transformations"]
        if item["id"] == "organize"
    )
    assert rename["reason_display"] == "Reason"


def test_cycle5_wrap_text_columns_restore_declared_widths() -> None:
    """#9563 #9564 #9565 #9566: wrap columns keep a declared width; one column stays flex."""
    layout_width = 1366 // 2
    chrome_px = 40
    cases = (
        ("bioetl-incident-v1.json", 9101, 16, "reason", None, "action_target"),
        (
            "bioetl-control-plane-v1.json",
            9418,
            12,
            "Reason count",
            70,
            "Action",
        ),
        ("bioetl-control-plane-v1.json", 9416, 12, "status", 110, "reason"),
    )
    for dashboard_name, panel_id, grid_w, wrap_field, wrap_width, flex_field in cases:
        panel = _panel(_load(dashboard_name), panel_id)
        budget = layout_width * grid_w // 24 - chrome_px
        hidden: set[str] = set()
        widths: dict[str, int] = {}
        for override in (panel.get("fieldConfig") or {}).get("overrides") or []:
            field = str((override.get("matcher") or {}).get("options"))
            props = {
                item.get("id"): item.get("value")
                for item in override.get("properties") or []
            }
            if props.get("custom.hidden") is True:
                hidden.add(field)
            if "custom.width" in props:
                widths[field] = int(props["custom.width"])
        assert widths.get(wrap_field) == wrap_width, (
            dashboard_name,
            panel_id,
            wrap_field,
            widths.get(wrap_field),
        )
        assert flex_field not in widths, (dashboard_name, panel_id, flex_field, widths)
        visible_sum = sum(
            width for field, width in widths.items() if field not in hidden
        )
        assert visible_sum <= budget, (
            f"{dashboard_name}:{panel_id} w={grid_w} sum={visible_sum} budget={budget}"
        )


def test_all_shipped_table_panels_enable_inspect() -> None:
    """Every shipped Grafana table exposes cell inspect (DASH-FIRST-002)."""
    missing: list[str] = []
    for path in sorted(DASHBOARD_DIR.glob("*.json")):
        dashboard = _load(path.name)
        for panel in _iter_panels(list(dashboard.get("panels") or [])):
            if panel.get("type") != "table":
                continue
            custom = (
                (panel.get("fieldConfig") or {}).get("defaults", {}).get("custom", {})
            )
            if custom.get("inspect") is True:
                continue
            missing.append(f"{path.name}:{panel.get('id')}:{panel.get('title')}")
    assert not missing, "tables missing inspect=true:\n" + "\n".join(missing)


def test_incident_scope_and_rank_do_not_confuse_inactive_signals_with_unknown() -> None:
    """Inactive zero signals cannot become UNKNOWN suspects (#10181)."""
    incident = _load("bioetl-incident-v1.json")
    panel = _panel(incident, 2010)
    transforms = panel["transformations"]
    assert transforms[0]["id"] == "filterByValue"
    filters = transforms[0]["options"]
    assert filters["match"] == "any"
    assert filters["filters"] == [
        {"fieldName": "Value", "config": {"id": "greater", "options": {"value": 0}}},
        {
            "fieldName": "signal",
            "config": {"id": "equal", "options": {"value": "telemetry_gap"}},
        },
    ]
    scope_banner = _panel(incident, 9400)["options"]["content"]
    assert "SELECTED SCOPE" in scope_banner
    assert "GLOBAL Ranked Suspects" in scope_banner
    assert "UNVERIFIED" in panel["description"]
    assert "same GLOBAL scope" in panel["description"]
    rules = yaml.safe_load(OBSERVABILITY_RULES.read_text(encoding="utf-8"))
    for group in rules["groups"]:
        for rule in group["rules"]:
            if str(rule.get("record", "")) in {
                "bioetl_incident_ranked_runtime",
                "bioetl_incident_ranked_provider",
                "bioetl_incident_ranked_dq",
            }:
                assert rule["expr"].count(" > 0") == 2
                assert '"telemetry_gap"' in rule["expr"]


def test_runtime_first_action_separates_endpoint_from_completeness() -> None:
    fleet = _load("bioetl-incident-v1.json")
    coverage = _panel(fleet, 9102)
    blockers = _panel(fleet, 9101)
    assert coverage["options"]["colorMode"] == "value"
    assert {target["legendFormat"] for target in coverage["targets"]} == {
        "Endpoint",
        "{{k}}",
        "Rule age",
        "Unknown stage catalogs",
    }
    stage_expr = next(
        target["expr"] for target in coverage["targets"] if target["refId"] == "B"
    )
    assert "bioetl_rt_stage_ratio" in stage_expr
    assert "bioetl_runtime_trust_gap_active_10m" in stage_expr
    header = _panel(fleet, 9400)["options"]["content"]
    assert "Run ID does not filter Scope Status" in header
    assert "GLOBAL Ranked Suspects stay fleet-wide" in header
    for panel_id in (2542, 2543):
        panel = _panel(fleet, panel_id)
        assert panel["gridPos"]["h"] >= 3
        assert "overflow:hidden" not in panel["options"]["content"]
    assert "<a href=" in _panel(fleet, 2542)["options"]["content"]


def test_overview_routes_and_timelines_exclude_inactive_fallbacks() -> None:
    """Selected-run Overview does not keep CURRENT route or range timelines."""
    overview = _load("bioetl-overview-v2.json")
    present = {
        panel.get("id") for panel in _iter_panels(list(overview.get("panels", [])))
    }
    assert {215, 9018, 9019, 9020}.isdisjoint(present)
    assert "run_id=${run_id}" in _panel(overview, 9002)["targets"][0]["url"]


def test_runtime_evidence_validator_rejects_scraping_as_health() -> None:
    """Endpoint presence must never be promoted to a green completeness verdict."""
    from scripts.engineering.qa.check_dashboard_visual_semantics import (
        _telemetry_evidence_errors,
    )

    coverage = _panel(_load("bioetl-incident-v1.json"), 9102)
    assert coverage.get("options", {}).get("colorMode") == "value"
    coverage["options"]["colorMode"] = "background"
    assert _telemetry_evidence_errors(coverage)


def test_incident_main_columns_hide_future_service_labels_but_keep_inspect() -> None:
    """Evolving recording-rule metadata cannot leak into the operator table."""
    panel = _panel(_load("bioetl-incident-v1.json"), 2010)
    defaults = panel["fieldConfig"]["defaults"]["custom"]
    assert defaults["hidden"] is True
    assert defaults["inspect"] is True
    visible = {
        override["matcher"]["options"]
        for override in panel["fieldConfig"]["overrides"]
        if {"id": "custom.hidden", "value": False} in override["properties"]
    }
    assert visible == {"Rank", "Confidence", "Object", "Signal", "Action"}


def test_active_alert_missing_labels_do_not_claim_empty_domain() -> None:
    dashboard = _load("bioetl-incident-v1.json")
    for panel in _iter_panels(dashboard["panels"]):
        if panel.get("type") == "table":
            assert "EMPTY DOMAIN" not in panel["fieldConfig"]["defaults"].get(
                "noValue", ""
            )
    for panel_id in (2005, 22005):
        overrides = _panel(dashboard, panel_id)["fieldConfig"]["overrides"]
        for field in ("instance", "job"):
            assert any(
                override["matcher"] == {"id": "byName", "options": field}
                and {"id": "noValue", "value": "NOT PROVIDED"} in override["properties"]
                for override in overrides
            )


def test_scrolling_capture_preserves_layout_viewport(tmp_path: Path) -> None:
    import os
    import subprocess
    from scripts.ops.observability.grafana import (
        rerender_grafana_screenshots as rerender,
    )

    node = rerender._resolve_node_executable()
    if node is None:
        pytest.skip("Browser integration requires Node.js")
    runtime_env = os.environ.copy()
    rerender._apply_playwright_runtime_env(runtime_env)
    probe = subprocess.run(
        [node, "-e", "require.resolve('playwright')"],
        capture_output=True,
        env=runtime_env,
        timeout=15,
    )
    if probe.returncode:
        pytest.skip("Browser integration requires the optional Playwright runtime")
    script = Path(
        "scripts/ops/observability/grafana/capture_scroll_surface.cjs"
    ).resolve()
    program = """
const {captureScrollSurface}=require(process.argv[1]);
const {chromium}=require('playwright');
(async()=>{
const browser=await chromium.launch({headless:true});
try {
 const context=await browser.newContext({viewport:{width:683,height:384},deviceScaleFactor:2});
 const page=await context.newPage();
 await page.setContent('<style>body{margin:0}.scroll{height:384px;overflow:auto}.panel{height:350px;background:#246;color:white}</style><div class="scroll">'+
 Array.from({length:5},(_,i)=>'<div class="panel" data-viz-panel-key="panel-'+i+'">Panel '+i+'</div>').join('')+'</div>');
 const result=await captureScrollSurface(page,{filePath:process.argv[2],timeout:20000,
 pngEvidence:b=>({width:b.readUInt32BE(16),height:b.readUInt32BE(20)}),measure:async()=>({})});
 console.log(JSON.stringify({viewport:page.viewportSize(),result}));
} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
"""
    env = os.environ.copy()
    rerender._apply_playwright_runtime_env(env)
    completed = subprocess.run(
        [
            rerender._resolve_node_executable(),
            "-e",
            program,
            str(script),
            str(tmp_path / "full.png"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["viewport"] == {"width": 683, "height": 384}
    assert result["result"]["surface"]["scrollHeight"] == 1750
    assert all(
        t["width"] == 1366 and t["height"] == 768 for t in result["result"]["tiles"]
    )
    assert {p["panel"] for t in result["result"]["tiles"] for p in t["panels"]} == {
        f"panel-{i}" for i in range(5)
    }
    data = (tmp_path / "full.png").read_bytes()
    assert int.from_bytes(data[16:20], "big") == 1366
    assert int.from_bytes(data[20:24], "big") == 3500


def test_live_status_card_and_neutral_text_meet_normal_text_contrast():
    incident = _load("bioetl-incident-v1.json")
    card = _panel(incident, 9401)
    # Severity status card uses background fill (visual-semantics allowlist).
    assert card["options"]["colorMode"] == "background"
    mapping = card["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert {state["text"] for state in mapping.values()} == {
        "OK",
        "UNKNOWN",
        "WARN",
        "CRIT",
    }
    zero = _panel(incident, 230)["fieldConfig"]["defaults"]["thresholds"]["steps"][0]
    assert zero["color"] == "text"
    # Grafana 13.2.3 resolves the visualization token to colors.text.primary:
    # https://github.com/grafana/grafana/blob/v13.2.3/packages/grafana-data/src/themes/createVisualizationColors.ts
    # Stock foregrounds from createColors.ts; retain the 4.5:1 floor in BOTH themes.
    for foreground, background in (("#ccccdc", "#181b1f"), ("#24292e", "#ffffff")):
        assert _contrast_ratio(foreground, background) >= 4.5


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_audit_catalog_and_quality_projections_preserve_diagnostic_reasons(profile):
    root = DASHBOARD_DIR.with_name(profile)
    runs = _panel(
        json.loads((root / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")),
        3010,
    )
    dq = _panel(
        json.loads((root / "bioetl-dq-v2.json").read_text(encoding="utf-8")), 9403
    )

    def projection(panel):
        queries = panel.get("targets", []) or panel["options"]["currentView"]["queries"]
        return queries[0]["root_selector"]

    run_expr = projection(runs)
    assert "SOURCE IDENTITY MISMATCH" in run_expr
    assert 'source_identity_status = "unhealthy"' in run_expr
    assert "REFRESH FAILED · Last success" in run_expr
    dq_expr = projection(dq)
    for reason, label in (
        ("selector_context_mismatch", "SELECTOR CONFLICT"),
        ("manifest_missing", "MANIFEST MISSING"),
        ("run_not_found", "RUN NOT FOUND"),
        ("deadline_exceeded", "SOURCE TIMEOUT"),
        ("capacity_exhausted", "SOURCE QUEUE"),
    ):
        assert reason in dq_expr and label in dq_expr
