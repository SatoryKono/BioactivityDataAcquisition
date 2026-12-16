"""Prepare the existing optional legacy service dashboard for Prometheus 3.

This is not a sixth BioETL dashboard or an automatic provisioning step. Call
``repair_dashboard`` on a current Grafana export, then review/apply that export.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


_LEGACY_DASHBOARD_UID = "rpfmFFz7z"
_HISTORICAL_NOTES_TITLE = "Historical notes"
_HISTORICAL_NOTE_IDS = frozenset({8, 9, 11, 15})
_UNSUPPORTED_STORAGE_IDS = frozenset({3, 6, 7})
_UNSUPPORTED_PREFIX = "UNSUPPORTED · "
_COMPACT_STORAGE_TITLES = {
    "Local Storage Memory Series": "Storage series",
    "Internal Storage Queue Length": "Index queue",
}
_MODERN_DASHBOARD_LINK = (
    "**Legacy** · [Open Prometheus 2.0 Stats]"
    "(/d/UDdpyzz7z/prometheus-2-0-stats?from=${__from}&to=${__to})"
)


def collapse_historical_notes(source: dict[str, Any]) -> dict[str, Any]:
    """Group the legacy notes while retaining the diagnostic links and queries."""
    if source.get("uid") != _LEGACY_DASHBOARD_UID:
        raise ValueError("Expected the existing Prometheus Stats service dashboard")

    dashboard = deepcopy(source)
    panels = dashboard["panels"]
    row = next(
        (
            panel
            for panel in panels
            if panel.get("type") == "row"
            and panel.get("title") == _HISTORICAL_NOTES_TITLE
        ),
        None,
    )
    inline_notes = [
        panel
        for panel in panels
        if panel.get("id") in _HISTORICAL_NOTE_IDS and panel.get("type") == "text"
    ]
    nested_notes = row.get("panels", []) if row else []
    notes = [*nested_notes, *inline_notes]
    if not notes:
        return dashboard

    visible = [
        panel for panel in panels if panel not in inline_notes and panel is not row
    ]
    if not any(panel.get("id") == 40 for panel in visible):
        _prepend_modern_dashboard_link(visible)

    _prepare_visible_panels(visible)

    row_y = max(panel["gridPos"]["y"] + panel["gridPos"]["h"] for panel in visible)
    if row is None:
        row = {
            "id": max(panel["id"] for panel in [*visible, *notes]) + 1,
            "type": "row",
            "title": _HISTORICAL_NOTES_TITLE,
        }
    for index, panel in enumerate(notes):
        _repair_text_note(panel, nested=index < len(nested_notes))
        panel["gridPos"] = {"x": 0, "y": row_y + 1 + index * 4, "w": 24, "h": 4}

    row.update(
        collapsed=True,
        gridPos={"x": 0, "y": row_y, "w": 24, "h": 1},
        panels=notes,
    )
    dashboard["panels"] = [*visible, row]
    return dashboard


def _prepare_visible_panels(visible: list[dict[str, Any]]) -> None:
    """Retain the duration query and mark unsupported storage panels."""
    for panel in visible:
        panel_id = panel.get("id")
        if panel_id == 12:
            _describe_rule_duration(panel)
        if panel_id in {5, 6, 7}:
            panel["gridPos"].update(x=(panel_id - 5) * 8, w=8)
        if panel_id in _UNSUPPORTED_STORAGE_IDS:
            title = panel["title"].removeprefix(_UNSUPPORTED_PREFIX)
            label = _COMPACT_STORAGE_TITLES.get(title, title)
            panel["title"] = f"{_UNSUPPORTED_PREFIX}{label}"


def _prepend_modern_dashboard_link(panels: list[dict[str, Any]]) -> None:
    """Make room for the navigation panel on the stored reference dashboard."""
    for panel in panels:
        panel["gridPos"]["y"] += 2
    panels.insert(
        0,
        {
            "id": 40,
            "type": "text",
            "transparent": True,
            "gridPos": {"x": 0, "y": 0, "w": 24, "h": 2},
            "options": {"content": _MODERN_DASHBOARD_LINK, "mode": "markdown"},
        },
    )


def repair_dashboard(source: dict[str, Any]) -> dict[str, Any]:
    """Retain the existing UID and distinguish unavailable legacy signals."""
    if source.get("uid") != _LEGACY_DASHBOARD_UID:
        raise ValueError("Expected the existing Prometheus Stats service dashboard")
    dashboard = deepcopy(source)
    dashboard["title"] = "Prometheus Stats (legacy)"
    dashboard["tags"] = sorted(set(dashboard.get("tags", [])) | {"legacy"})
    dashboard["description"] = (
        "Legacy service dashboard. Prometheus 1 local-storage metrics are unsupported "
        "on the current TSDB. Use Prometheus 2.0 Stats for storage telemetry. "
        "Unavailable legacy metrics never establish healthy storage."
    )
    for panel in dashboard.get("panels", []):
        _repair_panel(panel)
    return dashboard


def _repair_panel(panel: dict[str, Any]) -> None:
    """Apply only the migration rules relevant to this panel."""
    panel_id = panel.get("id")
    if panel_id in {3, 6, 7}:
        _mark_unsupported_storage(panel)
    _repair_text_note(panel)
    if panel.get("type") == "row" and panel.get("title") == _HISTORICAL_NOTES_TITLE:
        for note in panel.get("panels", []):
            _repair_text_note(note, nested=True)
    if panel_id == 12:
        _repair_rule_duration(panel)
    if panel_id == 14:
        _repair_scrape_interval(panel)


def _repair_text_note(panel: dict[str, Any], *, nested: bool = False) -> None:
    """Explain what each historical note covers without implying it runs a query."""
    if panel.get("type") != "text":
        return
    panel_id = panel.get("id")
    if panel_id == 8:
        _explain_unavailable_ingestion(panel, nested=nested)
    elif panel_id == 11:
        _explain_scrape_interval(panel, nested=nested)
    elif panel_id == 15:
        _explain_rule_percentiles(panel)


def _mark_unsupported_storage(panel: dict[str, Any]) -> None:
    """Mark removed local-storage metrics as unsupported."""
    description = "Unsupported legacy local-storage metric; use Prometheus 2.0 Stats."
    if panel.get("id") in {6, 7}:
        for target in panel.get("targets") or []:
            metric = target.get("expr", "").partition("{")[0].strip()
            if metric.startswith("prometheus_local_storage_") and metric.isidentifier():
                description = (
                    f"UNSUPPORTED · {metric} is unavailable on the current TSDB. "
                    "Use Prometheus 2.0 Stats for storage telemetry."
                )
                break
    panel["description"] = description
    defaults = panel.setdefault("fieldConfig", {}).setdefault("defaults", {})
    defaults.update(
        noValue="UNSUPPORTED · Legacy metric",
        color={"mode": "fixed", "fixedColor": "gray"},
    )


def _explain_unavailable_ingestion(panel: dict[str, Any], *, nested: bool) -> None:
    """Explain why legacy ingestion counts are unavailable."""
    panel["description"] = (
        "Historical note on why legacy sample counts cannot establish ingestion health."
    )
    if nested:
        return
    panel["options"] = {
        **panel.get("options", {}),
        "content": (
            "#### Samples Ingested\n"
            "Legacy local-storage export unavailable on the current TSDB. "
            "This panel does not show accepted sample counts and is not a "
            "diagnostic signal for ingestion health."
        ),
        "mode": "markdown",
    }


def _replace_note_prefix(panel: dict[str, Any], old: str, replacement: str) -> None:
    """Keep operator annotations and custom text in existing historical notes."""
    options = panel.get("options") or {}
    content = options.get("content") or ""
    if content.startswith(old):
        options["content"] = replacement + content[len(old) :]


def _explain_scrape_interval(panel: dict[str, Any], *, nested: bool) -> None:
    """Distinguish the scrape interval from execution duration."""
    panel["description"] = (
        "Historical note on the difference between scrape interval and scrape duration."
    )
    content = (
        "#### Scrape Interval\n"
        "The scrape interval measures the time between consecutive scrapes of a target. "
        "Use ``scrape_duration_seconds`` to check how long each scrape took."
    )
    if nested:
        _replace_note_prefix(
            panel,
            (
                "#### Scrape Interval\n"
                "This graph shows the observed scrape interval between target "
                "scrapes. For scrape execution duration and percentiles, use "
                "``scrape_duration_seconds``; this panel does not show duration."
            ),
            content,
        )
    else:
        panel["options"] = {
            **panel.get("options", {}),
            "content": content,
            "mode": "markdown",
        }


def _explain_rule_percentiles(panel: dict[str, Any]) -> None:
    """Keep custom notes and replace the original promise of three plotted series."""
    panel["description"] = (
        "Historical note on interpreting rule evaluation percentiles."
    )
    _replace_note_prefix(
        panel,
        (
            "#### Rule Evaluation Duration\n"
            "This graph panel plots the duration for all evaluations to execute. "
            "The 50th percentile, 90th percentile and 99th percentile are shown as "
            "three separate series to help identify outliers that may be skewing the data."
        ),
        (
            "#### Rule Evaluation Duration\n"
            "The median describes a typical evaluation. Higher percentiles highlight slower evaluations. "
            "The available percentiles depend on the exporter and query filters."
        ),
    )


def _describe_rule_duration(panel: dict[str, Any]) -> None:
    """Describe the metric present in this export without migrating the query."""
    for target in panel.get("targets") or []:
        metric = (target.get("expr") or "").partition("{")[0].strip()
        if metric in {
            "prometheus_evaluator_duration_seconds",
            "prometheus_rule_group_duration_seconds",
        }:
            panel["description"] = (
                f"Rule evaluation duration by quantile for the selected host ({metric})."
            )
            return


def _repair_rule_duration(panel: dict[str, Any]) -> None:
    """Migrate the removed evaluator metric without changing filters."""
    panel.setdefault("fieldConfig", {}).setdefault("defaults", {})["unit"] = "s"
    for target in panel.get("targets") or []:
        expr = str(target.get("expr") or "")
        if "prometheus_evaluator_duration_seconds" in expr:
            target["expr"] = expr.replace(
                "prometheus_evaluator_duration_seconds",
                "prometheus_rule_group_duration_seconds",
            )
    _describe_rule_duration(panel)


def _repair_scrape_interval(panel: dict[str, Any]) -> None:
    """Retain the interval query and label its unit accurately."""
    # Preserve the actual query and its history rather than silently
    # exchanging the metric underneath an existing graph.
    panel["title"] = "Scrape Interval"
    panel["description"] = (
        "Observed time between target scrapes, not scrape execution duration. "
        "Use scrape_duration_seconds to diagnose scrape execution cost."
    )
    panel.setdefault("fieldConfig", {}).setdefault("defaults", {})["unit"] = "s"
