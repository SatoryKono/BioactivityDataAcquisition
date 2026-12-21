"""Generate same-UID static notices for the unvalidated Ops HTTP profile."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.ops.observability.grafana.dashboard_context_links import (
    DASHBOARD_TITLES,
    PATH_BY_UID,
)

ROOT = Path(__file__).resolve().parents[4]

_PORTFOLIO_UIDS: tuple[str, ...] = (
    "bioetl-run-explorer-v1",
    "bioetl-control-plane-v1",
    "bioetl-overview-v2",
    "bioetl-dq-v2",
    "bioetl-incident-v1",
)

_SERVICE_DASHBOARDS: tuple[tuple[str, str], ...] = (
    ("Grafana Metrics", "/d/isFoa0z7k/grafana-metrics"),
    ("Prometheus Stats", "/d/UDdpyzz7z/prometheus-2-0-stats"),
)

_UNAVAILABLE = {
    "bioetl-run-explorer-v1": "The recent run catalog and run selection are unavailable.",
    "bioetl-control-plane-v1": "Replay checks and checkpoint evidence are unavailable.",
    "bioetl-overview-v2": "Run identity, domain verdicts and provider checks are unavailable.",
    "bioetl-dq-v2": "The quality verdict and processed record counts are unavailable.",
    "bioetl-incident-v1": "Incident signals, alerts and run diagnostics are unavailable.",
}


def _notice_links(current_uid: str) -> list[dict[str, Any]]:
    """Build static navigation links without queries, variables, or datasources."""
    links: list[dict[str, Any]] = []
    for uid in _PORTFOLIO_UIDS:
        if uid == current_uid:
            continue
        links.append(
            {
                "title": DASHBOARD_TITLES[uid],
                "url": f"/d/{uid}/{PATH_BY_UID[uid]}",
                "type": "link",
                "icon": "dashboard",
                "targetBlank": False,
                "keepTime": True,
                "includeVars": False,
                "asDropdown": False,
                "tags": [],
            }
        )
    for title, url in _SERVICE_DASHBOARDS:
        links.append(
            {
                "title": title,
                "url": url,
                "type": "link",
                "icon": "external link",
                "targetBlank": False,
                "keepTime": True,
                "includeVars": False,
                "asDropdown": False,
                "tags": [],
            }
        )
    return links


def _notice_navigation_markdown(current_uid: str) -> str:
    """Render fail-closed markdown navigation for portfolio and service screens."""
    portfolio_items: list[str] = []
    for uid in _PORTFOLIO_UIDS:
        title = DASHBOARD_TITLES[uid]
        if uid == current_uid:
            portfolio_items.append(f"**{title}** (current)")
        else:
            portfolio_items.append(f"[{title}](/d/{uid}/{PATH_BY_UID[uid]})")
    service_items = [f"[{title}]({url})" for title, url in _SERVICE_DASHBOARDS]
    return (
        "### Navigation\n\n"
        "- Portfolio: " + " · ".join(portfolio_items) + "\n"
        "- Prometheus & Grafana service dashboards: " + " · ".join(service_items)
    )


def build_notice(dashboard: dict[str, Any]) -> dict[str, Any]:
    """Copy identity only; never inherit query or datasource-bearing objects."""
    uid = str(dashboard["uid"])
    detail = _UNAVAILABLE.get(uid, "Dashboard evidence is unavailable.")
    nav_markdown = _notice_navigation_markdown(uid)
    return {
        "id": None,
        "uid": uid,
        "title": dashboard["title"],
        "tags": ["bioetl", "prometheus-only", "ops-http-unavailable"],
        "schemaVersion": dashboard["schemaVersion"],
        "version": 1,
        "editable": False,
        "timezone": "browser",
        "refresh": "",
        "time": {"from": "now-12h", "to": "now"},
        "annotations": {"list": []},
        "templating": {"list": []},
        "links": _notice_links(uid),
        "panels": [
            {
                "id": 1,
                "title": "Ops HTTP not provisioned",
                "type": "text",
                "gridPos": {"x": 0, "y": 0, "w": 24, "h": 10},
                "options": {
                    "mode": "markdown",
                    "content": (
                        "## Ops HTTP not provisioned\n\n"
                        "This static dashboard is the fail-closed prometheus_only profile. "
                        "No retention, replay, identity, or run verdict can be inferred.\n\n"
                        f"{detail}\n\n"
                        "Verify managed runtime identity, Ops HTTP readiness and the Infinity "
                        "dependency before selecting dashboard_profile=full. "
                        "This notice performs no queries and does not report a healthy state.\n\n"
                        f"{nav_markdown}"
                    ),
                },
            }
        ],
    }


def render_notices(root: Path = ROOT, *, check: bool = False) -> bool:
    """Write or verify the five notices without modifying the full profile."""
    sources = sorted((root / "grafana/dashboards").glob("*.json"))
    if len(sources) != 5:
        raise ValueError("Expected exactly five full dashboard sources")
    destination = root / "grafana/dashboards-prometheus-only"
    ok = True
    for source in sources:
        notice = build_notice(json.loads(source.read_text(encoding="utf-8")))
        serialized = json.dumps(notice, indent=2, ensure_ascii=False) + "\n"
        target = destination / source.name
        if check:
            if not target.exists() or target.read_text(encoding="utf-8") != serialized:
                print(f"drift prometheus_only/{source.name}")
                ok = False
        else:
            from scripts.ops.observability.grafana.render_nav_bus import (
                write_dashboard_source,
            )

            write_dashboard_source(target, serialized, root=root)
    return ok
