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
    label instead of appending a second one.
    """
    data = contract if contract is not None else load_action_affordances()
    panels = _panel_index(payload)
    for entry in data.get("cta_links") or []:
        if entry.get("dashboard") != dashboard_name:
            continue
        panel_id = int(entry["id"])
        panel = panels.get(panel_id)
        if panel is None:
            raise ValueError(
                f"{dashboard_name}: contracted CTA panel {panel_id} is missing"
            )
        link = _build_link(entry)
        links = panel.setdefault("links", [])
        links[:] = [
            item
            for item in links
            if isinstance(item, dict) and item.get("title") != link["title"]
        ]
        links.append(link)
    for entry in data.get("list_completeness") or []:
        if entry.get("dashboard") != dashboard_name:
            continue
        panel_id = int(entry["id"])
        panel = panels.get(panel_id)
        if panel is None:
            raise ValueError(
                f"{dashboard_name}: contracted list panel {panel_id} is missing"
            )
        options = panel.setdefault("options", {})
        footer = options.setdefault("footer", {})
        footer["show"] = True
        # Count the launch field only where a diagnostic may replace all data.
        # Grafana migrates countRows=true to countAll, ignoring footer.fields.
        count_field = entry.get("count_field")
        footer["countRows"] = not count_field
        if count_field:
            footer["fields"] = [count_field]
        # Grafana 12.2.5 migrates the legacy footer in
        # `migrateFooterV2`: it reads `oldFooter.reducer` and dereferences
        # `reducers[0]` without a guard, so a footer without a reducer makes
        # the panel migration raise a TypeError. The legacy slot carries the
        # reducer list, and `count` is migrated into the `countAll` row
        # counter of the modern `fieldConfig.defaults.custom.footer`.
        footer["reducer"] = ["count"]
