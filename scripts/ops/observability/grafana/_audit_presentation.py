"""Presentation-only safeguards shared by canonical dashboard generators."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import yaml
from typing import Any

from scripts.ops.observability.grafana._incident_explanations import (
    align_incident_link_titles,
    apply_incident_evidence_clocks,
)
from scripts.ops.observability.grafana._overview_identity import (
    _PROCESSING_EVALUATION_LABEL,
    apply_overview_evidence_clocks,
)
from scripts.ops.observability.grafana.dashboard_context_links import (
    canonical_link_label,
)

_RUN_ID = "Run ID"
_DATA_QUALITY = "Data Quality"
_DQ_REASON = "DQ reason"
_RUN_REASON = "Run reason"
_WRAP_RUN_FIELDS = {"Pipeline", "Run ID", "Started (browser time)"}
_WRAP_TEXT = "custom.wrapText"
_CELL_OPTIONS = "custom.cellOptions"
_CUSTOM_WIDTH = "custom.width"
_CUSTOM_MIN_WIDTH = "custom.minWidth"
_CURRENT_PRESENTATION = "bioetlCurrentPresentation"
_SNAPSHOT_PREFIX = "TIME RANGE SNAPSHOT · "
# Grafana's custom date format uses the dashboard timezone. Split hours and
# minutes because ':' is also the template syntax separator.
PERIOD_END_TITLE_SUFFIX = (
    " · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z}"
)

_LABEL_TRANSLATIONS = {
    "НЕТ ЗАПУСКОВ": "NO RUNS",
    "нет данных": "NO DATA",
    "нет записей": "NO RECORDS",
    "не применимо": "N/A",
}
_TRANSLATABLE_KEYS = frozenset({"text", "title", "description", "noValue"})


def _enforce_adaptive_field_width(panel: dict, widths: dict[str, int]) -> None:
    """Reserve space for the text and table controls in wide Adaptive tables."""
    for override in panel.get("fieldConfig", {}).get("overrides", []):
        name = override.get("matcher", {}).get("options")
        if name not in widths:
            continue
        props = override["properties"]
        floor = widths[name]
        for prop in props:
            if prop["id"] in {_CUSTOM_WIDTH, _CUSTOM_MIN_WIDTH}:
                prop["value"] = max(floor, prop["value"])
        if not any(prop["id"] == _CUSTOM_MIN_WIDTH for prop in props):
            props.append({"id": _CUSTOM_MIN_WIDTH, "value": floor})


def enable_adaptive_catalog(dashboard: dict[str, Any]) -> None:
    """Select the managed adaptive plugin after its runtime has been deployed.

    Deliberately explicit: a native selector-only plugin must never receive
    a responsive-table panel merely because a source generator was invoked.
    """
    if dashboard.get("uid") != "bioetl-run-explorer-v1":
        raise ValueError("Adaptive catalog is only applicable to Run Explorer")
    panel = next(p for p in dashboard["panels"] if p.get("id") == 3010)
    panel["type"] = "bioetl-selectorshell-panel"
    panel["options"].pop("maxRowHeight", None)
    panel["options"].update(
        viewMode="runs",
        compactFields=["Overview", "Started (browser time)", "Pipeline", _RUN_ID],
    )
    overrides = panel.get("fieldConfig", {}).get("overrides", [])
    run_id = next(
        (
            item
            for item in overrides
            if item.get("matcher", {}).get("options") == _RUN_ID
        ),
        {},
    )
    actions = next(
        (
            prop["value"]
            for prop in run_id.get("properties", [])
            if prop["id"] == "links"
        ),
        [],
    )
    # Native compact tables move hidden-column actions into the Run ID menu.
    # Restoring a wide column must restore its row-bound action as well, while
    # retaining that menu for the narrow view and full details.
    for override in panel.get("fieldConfig", {}).get("overrides", []):
        _restore_catalog_field(override, actions)
    # UNKNOWN needs 83 px at normal zoom before table padding is applied.
    _enforce_adaptive_field_width(
        panel,
        {
            "Overview": 104,
            _DATA_QUALITY: 104,
            "Replay Readiness": 104,
        },
    )
    if "description" in panel:
        panel["description"] = panel["description"].replace(
            "Compact view: Pipeline, Run ID, Started, Overview and Replay Readiness. "
            "Workflow, Provider, Duration, Saved Evidence and Data Quality remain "
            "in the table data inspector.",
            "Wide table: Workflow, Pipeline, Run ID, Started, Duration, Overview, "
            "Data Quality and Replay Readiness. Compact view: Started, Pipeline, "
            "Run ID and Overview. Details retains all fields.",
        )


def _translate_label_text(item: str) -> str:
    """Apply the English label map to one presentation string."""
    for source, target in _LABEL_TRANSLATIONS.items():
        item = item.replace(source, target)
    return item


def _translate_mapping(value: dict[str, Any]) -> None:
    """Translate string labels in one mapping node, then descend."""
    for key, item in value.items():
        if key in _TRANSLATABLE_KEYS and isinstance(item, str):
            value[key] = _translate_label_text(item)
            continue
        _translate_audit_labels(item)


def _translate_audit_labels(value: Any) -> None:
    """Replace legacy Russian presentation tokens with English labels."""
    if isinstance(value, dict):
        _translate_mapping(value)
        return
    if isinstance(value, list):
        for item in value:
            _translate_audit_labels(item)


def _set_wrap(properties: list[dict[str, Any]], *, enabled: bool) -> None:
    """Toggle wrapText / cellOptions.wrapText on one override property list."""
    seen: set[str] = set()
    for prop in properties:
        prop_id = prop.get("id")
        if isinstance(prop_id, str):
            seen.add(prop_id)
        if prop_id == _WRAP_TEXT:
            prop["value"] = enabled
        elif prop_id == _CELL_OPTIONS:
            prop["value"]["wrapText"] = enabled
    if _WRAP_TEXT not in seen:
        properties.append({"id": _WRAP_TEXT, "value": enabled})
    if _CELL_OPTIONS not in seen:
        properties.append(
            {"id": _CELL_OPTIONS, "value": {"type": "auto", "wrapText": enabled}}
        )


def _stamp_run_explorer_wrap(panel: dict[str, Any]) -> None:
    """Keep twenty native rows stable; full identity stays available in Inspect."""
    panel["options"].setdefault("footer", {})["enablePagination"] = False
    # The 1082 px grid includes a wrapped header AND a count footer.
    # At 200% those take 106 px, plus TableNG adds 12 px per data row.
    panel["options"]["maxRowHeight"] = 36
    custom = panel["fieldConfig"]["defaults"]["custom"]
    custom.update(
        wrapText=False,
        wrapHeaderText=True,
        cellOptions={"type": "auto", "wrapText": False},
    )
    overrides = panel["fieldConfig"].get("overrides", [])
    for override in overrides:
        properties = override.get("properties", [])
        # Legacy TableRT applies cellOptions.wrapText to the whole row.
        # TableNG supports a separate, field-specific custom.wrapText.
        _set_wrap(properties, enabled=False)
        if override.get("matcher", {}).get("options") in _WRAP_RUN_FIELDS:
            # TableNG honors field-specific custom.wrapText. cellOptions.wrapText
            # stays false so TableRT does not wrap every cell in the row.
            for prop in properties:
                if prop.get("id") == _WRAP_TEXT:
                    prop["value"] = True


def _stamp_overview_widths(panel: dict[str, Any]) -> None:
    """Keep the responsive status card after later presentation passes.

    The previous five-column widths (86+107+55+63) left Reason about 57px at
    200% zoom. Those pins are not restored.
    """
    from scripts.ops.observability.grafana._selected_run_panels import (
        stamp_overview_status_card,
    )

    stamp_overview_status_card(panel)


def _ensure_cached_bronze_reason_mapping(prop: dict[str, Any]) -> None:
    """Insert or merge the cached-Bronze reason value mapping."""
    mapping = {
        "type": "value",
        "options": {
            "cached_bronze_no_remote_probe": {
                "text": "Cached Bronze used; provider API was not called."
            }
        },
    }
    value_map = next(
        (item for item in prop["value"] if item.get("type") == "value"),
        None,
    )
    if value_map is not None:
        value_map["options"].update(mapping["options"])
        return
    prop["value"].insert(0, mapping)


def _stamp_overview_reason_mapping(panel: dict[str, Any]) -> None:
    """Expose the cached-Bronze reason as readable English copy."""
    for override in panel.get("fieldConfig", {}).get("overrides", []):
        if override.get("matcher", {}).get("options") != "Reason":
            continue
        for prop in override.get("properties", []):
            if prop.get("id") == "mappings":
                _ensure_cached_bronze_reason_mapping(prop)


def _stamp_panel_presentation(dashboard: dict[str, Any], panel: dict[str, Any]) -> None:
    """Apply dashboard-specific presentation rules to one panel."""
    uid = dashboard.get("uid")
    panel_id = panel.get("id")
    if uid == "bioetl-run-explorer-v1" and panel_id == 3010:
        _stamp_run_explorer_wrap(panel)
        return
    if uid == "bioetl-dq-v2" and panel_id == 9406:
        # Six columns must share the grid at 200%. Keep full long reasons
        # available in Inspect, and let short status labels wrap.
        panel["fieldConfig"]["defaults"]["custom"]["wrapText"] = True
        for override in panel["fieldConfig"]["overrides"]:
            override["properties"][:] = [
                prop
                for prop in override["properties"]
                if prop.get("id") != _CUSTOM_WIDTH
            ]
        return
    if uid != "bioetl-overview-v2":
        return
    if panel_id == 9604:
        panel.setdefault("options", {})["text"] = {"valueSize": 18}
        return
    if panel_id == 9603:
        _stamp_overview_widths(panel)
        return
    if panel_id == 9002:
        _stamp_overview_reason_mapping(panel)


def _shift_panel(panel: dict[str, Any], delta: int) -> None:
    panel["gridPos"]["y"] += delta
    for child in panel.get("panels", []):
        _shift_panel(child, delta)


def _move_detail_rows(panels: list[dict], start: int, new_start: int) -> None:
    delta = new_start - start
    for panel in panels:
        if panel["gridPos"]["y"] >= start:
            _shift_panel(panel, delta)


def _fit_coverage_stats(dashboard: dict[str, Any]) -> None:
    """Allocate a readable line per series without changing status semantics."""
    for row in dashboard.get("panels", []):
        if row.get("id") != 8809:
            continue
        old_bottom, delta = _expand_coverage_row(row)
        if delta <= 0:
            continue
        for panel in dashboard["panels"]:
            if panel is not row and panel["gridPos"]["y"] >= old_bottom:
                _shift_panel(panel, delta)


def _expand_coverage_row(row: dict[str, Any]) -> tuple[int, int]:
    children = row.get("panels", [])
    old_bottom = max(
        (p["gridPos"]["y"] + p["gridPos"]["h"] for p in children),
        default=row["gridPos"]["y"] + 1,
    )
    for panel in children:
        if panel.get("id") in {9102, 9491}:
            panel["gridPos"]["h"] = max(8, panel["gridPos"]["h"])
            # Preserve the main branch's explicit per-field reduction while
            # stacking readable named rows in the narrower coverage panel.
            panel["options"]["orientation"] = "horizontal"
            reduction = {
                "id": "reduce",
                "options": {"reducers": ["lastNotNull"], "mode": "reduceFields"},
            }
            transformations = panel.setdefault("transformations", [])
            if reduction not in transformations:
                transformations.append(reduction)
            panel["options"].setdefault("reduceOptions", {})["values"] = True
    new_bottom = max(
        (p["gridPos"]["y"] + p["gridPos"]["h"] for p in children),
        default=old_bottom,
    )
    # Grafana's v2 conversion preserves array order. Keep that order aligned
    # with the declared grid, including short explanatory cards above stats.
    children.sort(key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"]))
    return old_bottom, new_bottom - old_bottom


def stamp_audit_presentation(dashboard: dict[str, Any]) -> None:
    """Keep cached-provider explanations and long verdicts readable."""
    _translate_audit_labels(dashboard)
    if dashboard.get("uid") == "bioetl-run-explorer-v1":
        for item in [dashboard, *dashboard.get("panels", [])]:
            if "description" in item:
                item["description"] = item["description"].replace(
                    "latest 10 launches", "latest 20 launches"
                )
    if dashboard.get("refresh") in {"60s", "1m"}:
        dashboard["refresh"] = "1m"
        old_note = " Saved refresh is 60s; Grafana suspends automatic refresh for an absolute time range. CURRENT managed panels use their own clock."
        refresh_note = " Saved refresh is 1m (60 seconds), matching the refresh selector. CURRENT managed panels use their own clock."
        description = dashboard.get("description", "").replace(old_note, "")
        if refresh_note not in description:
            dashboard["description"] = description + refresh_note
    if dashboard.get("uid") == "bioetl-incident-v1":
        _fit_coverage_stats(dashboard)
    for panel in dashboard.get("panels", []):
        stamp_audit_presentation(panel)
        _stamp_panel_presentation(dashboard, panel)


def _walk_panels(panels: list[dict]):
    for panel in panels:
        yield panel
        yield from _walk_panels(panel.get("panels", []))


def _is_current_panel(panel: dict, spec: dict) -> bool:
    if spec.get("evidence_source") not in {"prometheus", "grafana_builtin"}:
        return False
    scope = spec.get("scope")
    prefix = panel.get("description", "").split("·", 1)[0]
    declared_current = "CURRENT" in prefix and "TIME RANGE" not in prefix
    current = (
        scope == "current"
        or declared_current
        or _CURRENT_PRESENTATION in panel.get("options", {})
    )
    return current and panel.get("type") in {"stat", "table", "timeseries"}


def restore_native_current_presentation(
    dashboard: dict, *, remove: bool = False
) -> None:
    """Restore source presentation before a deterministic projection/rebuild."""
    for panel in _walk_panels(dashboard.get("panels", [])):
        options = panel.get("options", {})
        original = options.get(_CURRENT_PRESENTATION)
        if original is None:
            continue
        panel.update(title=original["title"], description=original["description"])
        if "content" in original:
            options["content"] = original["content"]
        if remove:
            options.pop(_CURRENT_PRESENTATION)


def _native_snapshot_description(panel: dict) -> str:
    # Preserve the source scope and the Adaptive copy. Only the leading
    # clock label changes when projecting a query onto the selected end.
    body = panel["description"]
    for label, scope in (
        ("GLOBAL / CURRENT · ", "GLOBAL · "),
        ("SELECTED SCOPE · CURRENT · ", "SELECTED SCOPE · "),
        ("CURRENT snapshot · ", ""),
        ("CURRENT · ", ""),
    ):
        if body.startswith(label):
            body = scope + body.removeprefix(label)
            break
    description = _SNAPSHOT_PREFIX + "Evaluated at the selected period end. " + body
    if panel["id"] not in {2460, 9491, 9606}:
        return description
    return (
        description.replace(", and the historical range", "")
        .replace(
            "the historical dashboard range does not set this clock",
            "the selected period end anchors the queries",
        )
        .replace(
            "Run ID and dashboard time range do not change these fixed-window checks.",
            "Run ID does not filter these checks. The selected period end anchors the fixed window.",
        )
    )


def mark_native_snapshot_clocks(dashboard: dict) -> None:
    """Native Grafana instant queries use the selected end, including absolute ranges.

    Only the managed CURRENT renderer owns an independent clock. Native values
    therefore remain usable historical snapshots and never claim live health.
    Keep the original presentation as projection metadata, not a second query.
    """
    root = Path(__file__).resolve().parents[4]
    contract = yaml.safe_load(
        (
            root / "docs/03-guides/dashboards/contracts/panel-content-contract.yaml"
        ).read_text(encoding="utf-8")
    )
    specs = contract["dashboards"].get(dashboard.get("uid"), {}).get("panels", {})
    for panel in _walk_panels(dashboard.get("panels", [])):
        options = panel.get("options", {})
        content = options.get("content", "")
        if panel.get("type") == "text" and "CURRENT:" in content:
            options[_CURRENT_PRESENTATION] = {
                "title": panel["title"],
                "description": panel.get("description", ""),
                "content": content,
            }
            options["content"] = content.replace("CURRENT:", "PERIOD END SNAPSHOT:")
        if panel.get("type") == "text" and "PERIOD END SNAPSHOT:" in options.get(
            "content", ""
        ):
            panel["description"] = (
                options[_CURRENT_PRESENTATION]["description"]
                .replace("CURRENT", "PERIOD END SNAPSHOT")
                .replace(
                    "current fleet telemetry",
                    "fleet telemetry at the selected period end",
                )
                .replace("current scope", "selected period-end scope")
            )
        if panel.get("description", "").startswith(_SNAPSHOT_PREFIX):
            original = panel["options"][_CURRENT_PRESENTATION]
            panel.update(title=original["title"], description=original["description"])
        if not _is_current_panel(panel, specs.get(str(panel["id"]), {})):
            continue
        panel.setdefault("options", {})[_CURRENT_PRESENTATION] = {
            "title": panel["title"],
            "description": panel.get("description", ""),
        }
        title = (
            panel["title"].replace("Current", "Snapshot").replace("CURRENT", "SNAPSHOT")
        )
        if dashboard.get("uid") == "bioetl-overview-v2" and panel["id"] == 9605:
            panel["description"] = (
                _SNAPSHOT_PREFIX
                + "Global FIRING and PENDING counts at the selected period end. Independent of "
                "Run ID and other selectors. A verified zero requires a fresh scrape and successful "
                "recent evaluations of all alert groups. INCOMPLETE counts are lower bounds. "
                "Missing evidence is UNKNOWN. Open Incident Workspace for triage. Adaptive uses Global Now."
            )
            title = "Review Fleet Alerts"
        else:
            panel["description"] = _native_snapshot_description(panel)
        panel["title"] = title + PERIOD_END_TITLE_SUFFIX
    _rename_clock_actions(dashboard, period_end=True)


def _rename_clock_actions(value: object, *, period_end: bool) -> None:
    """Keep data and panel action captions aligned with the destination clock."""
    if isinstance(value, list):
        for child in value:
            _rename_clock_actions(child, period_end=period_end)
    elif isinstance(value, dict):
        label, url = value.get("title"), value.get("url")
        for panel_id, current_title, snapshot_title in (
            (22005, "Inspect current alert evidence", "Inspect alerts at period end"),
            (
                9701,
                "Expand current workflow evidence",
                "Expand workflow evidence at period end",
            ),
            (
                9701,
                "Inspect Current Workflow Evidence",
                "Inspect workflow evidence at period end",
            ),
        ):
            source, destination = (
                (current_title, snapshot_title)
                if period_end
                else (snapshot_title, current_title)
            )
            if (
                label == source
                and isinstance(url, str)
                and f"viewPanel={panel_id}" in url
            ):
                value["title"] = destination
                return
        for child in value.values():
            _rename_clock_actions(child, period_end=period_end)


def _current_queries(panel: dict, native_panels: dict) -> list[dict]:
    queries = panel.get("targets", [])
    if len(queries) == 1 and "panelId" in queries[0]:
        # Dashboard datasource consumers request the donor's raw frames.
        donor = native_panels.get(queries[0]["panelId"])
        if queries[0].get("withTransforms") or donor is None:
            raise ValueError("Current consumer requires an untransformed donor")
        queries = donor.get("targets", [])
    if not queries or any("expr" not in query for query in queries):
        raise ValueError(f"Current panel {panel['id']} requires Prometheus queries")
    return queries


def _wrap_current_panel(panel: dict, queries: list[dict]) -> None:
    transforms = panel.get("transformations", [])
    if panel["id"] == 9606:
        # Adaptive displays the verified query clock in its panel header.
        transforms = [
            transform
            for transform in transforms
            if transform["options"].get("alias") != _PROCESSING_EVALUATION_LABEL
        ]
    view = {
        "pluginId": panel["type"],
        "clockScope": "global"
        if "GLOBAL" in panel["description"].split("·", 1)[0]
        else "selected",
        "queries": deepcopy(queries),
        "transformations": deepcopy(transforms),
        "options": deepcopy(panel.get("options", {})),
    }
    if panel["id"] in {2005, 22005} and panel["type"] == "table":
        view["coverageRefId"] = "Coverage"
        view["queries"].append(
            {
                "refId": "Coverage",
                "expr": "max(bioetl_alert_rules_coverage and (time() - timestamp(bioetl_alert_rules_coverage) < 45)) or vector(0)",
                "instant": True,
                "format": "time_series",
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        )
    panel["type"] = "bioetl-selectorshell-panel"
    panel["options"] = {"viewMode": "current", "currentView": view}
    # The host must not also execute a historical request or duplicate queries.
    panel["targets"] = []
    panel["transformations"] = []
    panel["description"] += (
        " Managed CURRENT queries use an independent clock and refresh every 30s. "
        "The timestamp is query evaluation time, not publication or event time. "
        "The historical dashboard interval does not set the current query end; "
        "current trends retain the selected duration and end at now. "
        "Timeouts, failed queries and unverified response time remain unavailable."
    )
    if panel["id"] == 9701:
        panel["title"] = "Review Current Workflow Evidence · threshold 24h"


def _verify_current_donors(panels: dict) -> None:
    for panel in panels.values():
        for query in panel.get("targets", []):
            donor = panels.get(query.get("panelId"), {})
            if donor.get("options", {}).get("viewMode") == "current":
                raise ValueError("Historical consumer cannot reuse a CURRENT donor")


def _project_current_time(dashboard: dict) -> None:
    """Use an independent query clock for source-declared CURRENT telemetry."""
    restore_native_current_presentation(dashboard)
    root = Path(__file__).resolve().parents[4]
    contract = yaml.safe_load(
        (
            root / "docs/03-guides/dashboards/contracts/panel-content-contract.yaml"
        ).read_text(encoding="utf-8")
    )
    specs = contract["dashboards"].get(dashboard.get("uid"), {}).get("panels", {})
    panels = {panel["id"]: panel for panel in _walk_panels(dashboard.get("panels", []))}
    native_panels = deepcopy(panels)
    for panel_id, panel in panels.items():
        if "${workflow_evidence_freshness}" in panel.get("title", ""):
            panel["title"] = panel["title"].replace(
                " · ${workflow_evidence_freshness}", ""
            )
        current = _is_current_panel(panel, specs.get(str(panel_id), {}))
        panel.get("options", {}).pop(_CURRENT_PRESENTATION, None)
        if current:
            _wrap_current_panel(panel, _current_queries(panel, native_panels))
    _rename_clock_actions(dashboard, period_end=False)
    _verify_current_donors(panels)
    if "templating" in dashboard:
        dashboard["templating"]["list"] = [
            item
            for item in dashboard["templating"]["list"]
            if item.get("name") != "workflow_evidence_freshness"
        ]


def _adapt_dq(dashboard: dict) -> None:
    for panel in dashboard["panels"]:
        if panel["id"] == 9406:
            panel["type"] = "bioetl-selectorshell-panel"
            panel["options"].update(
                viewMode="record",
                reasonDetailFields=[_DQ_REASON, _RUN_REASON],
                compactFields=[
                    _DATA_QUALITY,
                    _DQ_REASON,
                    "Run verdict",
                    "Processing",
                    "Trust",
                ],
            )
            if "select Full reasons" not in panel.get("description", ""):
                panel["description"] += (
                    " For long explanations, select Full reasons to read the complete DQ and "
                    "Run reason in a keyboard-accessible detail view."
                )


_INCIDENT_COUNT_AXES = {
    107: "Writes per rate window",
    108: "Queries per rate window",
    112: "Fragments per rate window",
    131: "Writes per rate window",
    134: "Events per rate window",
    209: "Starts per rate window",
    210: "Completions per rate window",
    238: "Records",
    240: "Sum of series peaks",
    8805: "Decisions per rate window",
    8806: "Reads per rate window",
    8807: "Appends per rate window",
}
_INCIDENT_RATE_WINDOW_NOTE = (
    " Each point uses the Prometheus rate interval, which depends on chart resolution "
    "and the scrape interval."
)


def _clarify_incident_chart_axes(dashboard: dict) -> None:
    for panel in _walk_panels(dashboard["panels"]):
        if panel["type"] != "timeseries":
            continue
        if label := _INCIDENT_COUNT_AXES.get(panel["id"]):
            custom = panel["fieldConfig"]["defaults"].setdefault("custom", {})
            custom["axisLabel"] = label
        description = panel.get("description", "").replace(
            " Axis: reads per Grafana interval ($__interval); K is thousands of reads.",
            "",
        )
        has_rate_window = any(
            "$__rate_interval" in target.get("expr", "")
            for target in panel.get("targets", [])
        )
        if has_rate_window and _INCIDENT_RATE_WINDOW_NOTE not in description:
            description += _INCIDENT_RATE_WINDOW_NOTE
        panel["description"] = description


def align_native_incident_fold(dashboard: dict) -> None:
    """Keep the scope above the bounded incident comparisons."""
    from scripts.ops.observability.grafana._evidence_readability import _table
    from scripts.ops.observability.grafana._incident_alert_history import (
        apply_alert_history,
    )

    root = dashboard["panels"]
    panels = {panel["id"]: panel for panel in root}
    _table(
        panels[2010],
        {
            "Rank": 52,
            "Severity": 76,
            "Confidence": 95,
            "Pipeline": 100,
            "Action": 78,
            "Status": 78,
            "Event freshness": 112,
        },
    )
    root[:] = [panel for panel in root if panel.get("id") != 2001]
    panels = {panel["id"]: panel for panel in root}
    detail_start = panels[2020]["gridPos"]["y"]
    _move_detail_rows(root, detail_start, 23)
    # Pair provider counts like their DQ/control-plane neighbours. This keeps
    # the fleet section denser than the visible scope status (DASH-DENSITY-002).
    provider_row = next(
        panel
        for panel in root
        if panel.get("type") == "row"
        and any(child.get("id") == 6 for child in panel.get("panels", []))
    )
    fleet = provider_row["panels"]
    positions = {child["id"]: child["gridPos"] for child in fleet}
    provider_y = positions[6]["y"]
    _move_detail_rows(fleet, positions[908]["y"], provider_y + 4)
    positions[6].update(x=0, w=12)
    positions[259].update(x=12, y=provider_y, w=12)
    panels[9400]["gridPos"].update(x=14, y=0, w=10, h=7)
    panels[2010]["gridPos"].update(x=0, y=7, w=24, h=9)
    panels[2005]["gridPos"].update(x=0, y=16, w=24, h=7)
    panels[1000]["gridPos"].update(x=0, y=4, w=14, h=3)
    panels[9401]["gridPos"].update(x=0, y=0, w=14, h=4)
    # Severity status card: background fill matches visual-semantics allowlist.
    panels[9401]["options"]["colorMode"] = "background"
    apply_alert_history(dashboard, {panel["id"]: panel for panel in _walk_panels(root)})
    align_incident_link_titles(root)
    _clarify_incident_chart_axes(dashboard)
    root.sort(key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"]))


def _adapt_incident(dashboard: dict) -> None:
    """Make row actions visible in the compact CURRENT view."""
    compact_fields = {
        2010: ["Action", "Scope / object", "Signal"],
        2005: ["Alert", "State", "Pipeline / provider"],
    }
    routing_fields = {
        2010: [
            "action_scope",
            "action_dashboard_uid",
            "route_pipeline",
            "route_context",
        ],
        2005: ["history_key", "alert_clock_key", "pipeline_context"],
    }
    for panel in _walk_panels(dashboard["panels"]):
        panel_id = panel["id"]
        if panel_id in compact_fields:
            view = panel["options"]["currentView"]
            view["compactFields"] = compact_fields[panel_id]
            view["options"]["hiddenDetailFields"] = routing_fields[panel_id]
            _enforce_adaptive_field_width(
                panel, {2010: {"Rank": 80}, 2005: {"alertname": 256}}[panel_id]
            )
        elif panel_id == 22011:
            panel["description"] = panel["description"].replace(
                "Empty successful result means no matching threshold crossings; query failures are errors.",
                "A verified response with no observation rows shows UNKNOWN — no current observations. "
                "Query failures are errors.",
            )


def _adapt_replay_verdict(dashboard: dict) -> None:
    from scripts.ops.observability.grafana._replay_readiness_design import (
        REPLAY_NEXT_ACTION,
    )

    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    verdict = panels[9422]
    verdict["type"] = "bioetl-selectorshell-panel"
    # Grafana withholds the panel body until a configured query returns data.
    # Adaptive owns the request lifecycle so the cold-load status can render.
    verdict.pop("datasource", None)
    verdict["targets"] = []
    verdict["transformations"] = []
    verdict["options"] = {
        "viewMode": "replay-verdict",
        "replayVerdict": {
            "nextActions": dict(REPLAY_NEXT_ACTION),
            "requestHref": (
                "/api/datasources/proxy/uid/bioetl-ops-http"
                + panels[9418]["targets"][0]["url"].replace(
                    "pipeline=${pipeline}&run_id=${run_id}",
                    "pipeline=${pipeline:percentencode}&run_id=${run_id:percentencode}",
                )
            ),
            "checksHref": verdict["links"][0]["url"],
            "checksLabel": verdict["links"][0]["title"],
            "catalogLabel": "Open Run Explorer",
            "catalogHref": (
                "/d/bioetl-run-explorer-v1/1-run-explorer?"
                "${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
                "&var-run_id=-&${__url_time_range}"
            ),
        },
    }


def project_adaptive_dashboard(source: dict) -> dict:
    """Preserve queries and identity; adapt the catalog and prioritize the verdict."""
    result = deepcopy(source)
    _project_current_time(result)
    projectors = {
        "bioetl-run-explorer-v1": enable_adaptive_catalog,
        "bioetl-dq-v2": _adapt_dq,
        "bioetl-incident-v1": _adapt_incident,
        "bioetl-control-plane-v1": _adapt_replay_verdict,
    }
    projector = projectors.get(result.get("uid"))
    if projector is not None:
        projector(result)
    return result


def apply_portfolio_evidence_contract(payload: dict) -> None:
    """Apply only confirmed presentation fixes after older layout migrations."""
    uid = payload.get("uid")
    note = (
        " Canonical presentation contract: dashboard-2.0; UID v1/v2 suffixes are stable compatibility identifiers. "
        "Shared selectors are Workflow, Pipeline, Run Type and Run ID; local lookup, derived selectors and diagnostic views have role-specific scope. "
        "Saved outcomes, current alert urgency, coverage and replay readiness are distinct state vocabularies."
    )
    if note not in payload.get("description", ""):
        payload["description"] = payload.get("description", "") + note
    panels = {p["id"]: p for p in payload.get("panels", [])}
    if uid == "bioetl-run-explorer-v1":
        panels[1]["description"] = (
            panels[1].get("description", "").replace("latest 10", "latest 20")
        )
    if uid == "bioetl-dq-v2":
        panels[9400]["gridPos"].update(x=0, y=0, w=14, h=4)
        panels[9402]["gridPos"].update(x=14, y=0, w=10, h=7)
        # Nav sits under the context card so the 10×7 action panel has a
        # matching lower edge. Shared two-row nav labels stay with #14699.
        panels[1000]["gridPos"].update(x=0, y=4, w=14, h=3)
        # The 7-row header leaves 9 first-window rows. 9406 fills that band so
        # 9403 can start on the fold instead of straddling FIRST_WINDOW_Y.
        panels[9406]["gridPos"].update(x=0, y=7, w=24, h=9)
        panels[9403]["gridPos"].update(x=0, y=16, w=24, h=6)
        row = panels[9450]
        _shift_panel(row, 22 - row["gridPos"]["y"])
        exact_run_guidance = "Choose a Run ID to inspect its saved evidence"
        payload["description"] = (
            payload.get("description", "")
            .replace("Run ID is always selected", exact_run_guidance)
            .replace(
                "Run ID '-' resolves AUTO to the latest run in scope; an explicit UUID stays selected",
                exact_run_guidance,
            )
        )
    if uid == "bioetl-incident-v1":
        apply_incident_evidence_clocks(payload, panels)
    if uid == "bioetl-overview-v2":
        apply_overview_evidence_clocks(payload, panels)


def _restore_catalog_field(override: dict, actions: list[dict]) -> None:
    restored_actions = {
        "Workflow": "Workflow passport",
        _DATA_QUALITY: canonical_link_label("bioetl-dq-v2"),
    }
    name = override.get("matcher", {}).get("options")
    restored = name in {"Workflow", "Duration", "Replay Readiness", _DATA_QUALITY}
    props = override.get("properties", [])
    if restored:
        props[:] = [prop for prop in props if prop["id"] != "custom.hideFrom.viz"]
    if name == "Pipeline":
        # The Adaptive renderer supplies <wbr> without changing copied text.
        props[:] = [prop for prop in props if prop["id"] != "mappings"]
    for prop in props:
        if name in restored_actions and prop["id"] == "links":
            prop["value"] = deepcopy(
                [
                    action
                    for action in actions
                    if action.get("title") == restored_actions[name]
                ]
            )
        if restored and prop.get("id") == "custom.hidden":
            prop["value"] = False


_NO_RESULT_OV = "No result · inspect source panel 9002"
_NO_RESULT_DQ = "No result · inspect source panel 9406"
_GUIDANCE_NO_RESULT_OV = (
    "If this panel has no result, inspect Review Run Domains (panel 9002) "
    "and its query status. No result alone cannot distinguish a successful "
    "query without evidence from a source query error."
)
_GUIDANCE_NO_RESULT_DQ = (
    "If this panel has no result, inspect Review Selected Run Quality "
    "(panel 9406) and its query status. No result alone cannot "
    "distinguish a successful query without evidence from a source "
    "query error."
)
_GUIDANCE_EXACT_SCOPE = (
    "Choose a Run ID to view the saved assessment. SELECT RUN appears until "
    "a Run ID is selected."
)
_GUIDANCE_QUERY_ERROR = (
    "QUERY ERROR means the request or query evaluation failed; use Query "
    "Inspector for the cause. A failed expression does not establish a backend outage."
)
_GUIDANCE_INCIDENT_EXACT = (
    "Requires an exact Run ID; '-' prompts selection and does not request AUTO. "
    "The Provider selector is not an input for this saved-run request."
    " INC-09 14582: DQ vs overall verdict separated, duration typed."
)
_OV_NOVALUE_PANEL_IDS = frozenset({99, 9300, 9480, 9481, 9482, 9483, 9603, 9604})
_OV_GUIDANCE_PANEL_IDS = frozenset({99, 9300, 9603, 9604})
_DQ_NOVALUE_PANEL_IDS = frozenset({9451, 9460})
_NEUTRAL_NO_VALUE_PANELS = {
    ("bioetl-dq-v2", 9400),
    ("bioetl-overview-v2", 9603),
    ("bioetl-overview-v2", 9606),
}


def _set_panel_no_value(panel: dict, text: str) -> None:
    panel.setdefault("fieldConfig", {}).setdefault("defaults", {})["noValue"] = text


def _stamp_incident_query_diagnostics(panel: dict, panel_id: object) -> None:
    if panel_id == 2101:
        _append_query_guidance(panel, _GUIDANCE_INCIDENT_EXACT)


def _stamp_dq_query_diagnostics(panel: dict, panel_id: object) -> None:
    if panel_id in _DQ_NOVALUE_PANEL_IDS:
        _set_panel_no_value(panel, _NO_RESULT_DQ)
    if panel_id == 9451:
        _append_query_guidance(panel, _GUIDANCE_NO_RESULT_DQ)


def _stamp_firing_color_override(panel: dict) -> None:
    panel["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byRegexp", "options": "^FIRING · "},
            "properties": [
                {"id": "color", "value": {"mode": "thresholds"}},
                {
                    "id": "thresholds",
                    "value": {
                        "mode": "absolute",
                        "steps": [
                            {"value": None, "color": "text"},
                            {"value": 1, "color": "red"},
                        ],
                    },
                },
            ],
        }
    ]


def _stamp_overview_query_diagnostics(panel: dict, panel_id: object) -> None:
    if panel_id in _OV_NOVALUE_PANEL_IDS:
        panel["fieldConfig"]["defaults"]["noValue"] = _NO_RESULT_OV
    if panel_id in _OV_GUIDANCE_PANEL_IDS:
        _append_query_guidance(panel, _GUIDANCE_NO_RESULT_OV)
    if panel_id == 99:
        _append_query_guidance(panel, _GUIDANCE_EXACT_SCOPE)
    elif panel_id == 9002:
        _append_query_guidance(panel, _GUIDANCE_QUERY_ERROR)
    elif panel_id == 9605:
        _stamp_firing_color_override(panel)


def stamp_overview_query_diagnostics(dashboard: dict) -> None:
    """Retain approved source/error guidance on rebuilt Overview/DQ/Incident panels."""
    uid = dashboard.get("uid")
    if uid not in {"bioetl-overview-v2", "bioetl-incident-v1", "bioetl-dq-v2"}:
        return
    pending = list(dashboard.get("panels", []))
    while pending:
        panel = pending.pop()
        pending.extend(panel.get("panels", []))
        panel_id = panel.get("id")
        if (uid, panel_id) in _NEUTRAL_NO_VALUE_PANELS:
            panel["fieldConfig"]["defaults"]["thresholds"] = {
                "mode": "absolute",
                "steps": [{"value": None, "color": "text"}],
            }
        if uid == "bioetl-incident-v1":
            _stamp_incident_query_diagnostics(panel, panel_id)
            continue
        if uid == "bioetl-dq-v2":
            _stamp_dq_query_diagnostics(panel, panel_id)
            continue
        _stamp_overview_query_diagnostics(panel, panel_id)


def _append_query_guidance(panel: dict, guidance: str) -> None:
    description = panel.get("description", "")
    if guidance not in description:
        panel["description"] = f"{description} {guidance}".strip()
