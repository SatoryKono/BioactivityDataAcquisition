"""Visible next-step affordances for the shipped Grafana fleet (#14304).

The contract in ``docs/03-guides/dashboards/contracts/action-affordances.yaml``
declares, per panel, the operator-visible next step and the list-completeness
signal. This module applies that contract to a dashboard payload so the
generator stays the single source of truth for the shipped models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.ops.observability.grafana.dashboard_context_links import PATH_BY_UID

CONTRACT_PATH = Path("docs/03-guides/dashboards/contracts/action-affordances.yaml")

_SCOPE_QUERY = (
    "${workflow:queryparam}&${pipeline:queryparam}"
    "&${run_type:queryparam}&${run_id:queryparam}"
)
_TIME_TOKEN = "${__url_time_range}"


def load_action_affordances(root: Path | None = None) -> dict[str, Any]:
    """Load the shipped action-affordance contract."""
    path = CONTRACT_PATH
    if root is not None:
        path = Path(root) / CONTRACT_PATH
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must be a mapping")
    return payload


def board_link_url(uid: str, panel: int | None = None) -> str:
    """Return the scope-preserving URL of a board root or of one of its panels."""
    slug = PATH_BY_UID.get(uid)
    if not slug:
        raise ValueError(f"unknown dashboard addressee {uid!r}")
    url = "/d/" + uid + "/" + slug + "?" + _SCOPE_QUERY
    if panel is not None:
        url += "&viewPanel=" + str(panel)
    return url + "&" + _TIME_TOKEN


def _build_link(entry: dict[str, Any]) -> dict[str, Any]:
    label = str(entry["label"])
    url = entry.get("url")
    if not url:
        target = entry.get("target") or {}
        uid = str(target.get("uid") or "")
        panel = target.get("panel")
        url = board_link_url(uid, int(panel) if panel is not None else None)
        return {
            "title": label,
            "url": url,
            "includeVars": False,
            "targetBlank": False,
        }
    return {"title": label, "url": str(url), "targetBlank": True}


def _walk_panels(items: object):
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        yield item
        yield from _walk_panels(item.get("panels"))


def _panel_index(payload: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        int(panel["id"]): panel
        for panel in _walk_panels(payload.get("panels"))
        if isinstance(panel.get("id"), int)
    }


def apply_action_affordances(
    payload: dict[str, Any],
    *,
    dashboard_name: str,
    contract: dict[str, Any] | None = None,
) -> None:
    """Attach the contracted next step and the visible row counter.

    The generator is idempotent: a rerun replaces the link with the same
    label or destination instead of appending a second one.
    """
    data = contract if contract is not None else load_action_affordances()
    panels = _panel_index(payload)
    _apply_cta_links(panels, dashboard_name, data.get("cta_links") or [])
    _apply_list_completeness(
        panels, dashboard_name, data.get("list_completeness") or []
    )


def _require_panel(
    panels: dict[int, dict[str, Any]],
    *,
    dashboard_name: str,
    panel_id: int,
    kind: str,
) -> dict[str, Any]:
    panel = panels.get(panel_id)
    if panel is None:
        raise ValueError(
            f"{dashboard_name}: contracted {kind} panel {panel_id} is missing"
        )
    return panel


def _apply_cta_links(
    panels: dict[int, dict[str, Any]],
    dashboard_name: str,
    entries: list[dict[str, Any]],
) -> None:
    for entry in entries:
        if entry.get("dashboard") != dashboard_name:
            continue
        panel = _require_panel(
            panels,
            dashboard_name=dashboard_name,
            panel_id=int(entry["id"]),
            kind="CTA",
        )
        link = _build_link(entry)
        links = panel.setdefault("links", [])
        links[:] = [
            item
            for item in links
            if isinstance(item, dict)
            and item.get("title") != link["title"]
            and item.get("url") != link["url"]
        ]
        links.append(link)


def _apply_list_completeness(
    panels: dict[int, dict[str, Any]],
    dashboard_name: str,
    entries: list[dict[str, Any]],
) -> None:
    for entry in entries:
        if entry.get("dashboard") != dashboard_name:
            continue
        panel = _require_panel(
            panels,
            dashboard_name=dashboard_name,
            panel_id=int(entry["id"]),
            kind="list",
        )
        options = panel.setdefault("options", {})
        footer = options.setdefault("footer", {})
        _set_row_counter(footer, entry.get("count_field"))


def _set_row_counter(footer: dict[str, Any], count_field: str | None) -> None:
    """Count a launch field on lists that can show a diagnostic in place of data."""
    # Grafana 12.2.5 requires reducer during migrateFooterV2. A true countRows
    # selects countAll and ignores fields, which would count diagnostics too.
    footer.update(show=True, countRows=not count_field, reducer=["count"])
    if count_field:
        footer["fields"] = [count_field]
