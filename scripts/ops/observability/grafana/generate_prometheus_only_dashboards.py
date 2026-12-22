"""Generate same-UID static notices for an unavailable full dashboard profile."""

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

_UNAVAILABLE = {
    "bioetl-run-explorer-v1": "The recent run catalog and run selection are unavailable.",
    "bioetl-control-plane-v1": "Replay checks and checkpoint evidence are unavailable.",
    "bioetl-overview-v2": "Run identity, domain verdicts and provider checks are unavailable.",
    "bioetl-dq-v2": "The quality verdict and processed record counts are unavailable.",
    "bioetl-incident-v1": "Incident signals, alerts and run diagnostics are unavailable.",
}


def _notice_links(current_uid: str) -> list[dict[str, Any]]:
    """Build static navigation links strictly to provisioned prometheus_only notices."""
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
    return links


def _notice_navigation_markdown(current_uid: str) -> str:
    """Render fail-closed markdown navigation for provisioned portfolio screens."""
    portfolio_items: list[str] = []
    for uid in _PORTFOLIO_UIDS:
        title = DASHBOARD_TITLES[uid]
        if uid == current_uid:
            portfolio_items.append(f"**{title}** (current)")
        else:
            portfolio_items.append(f"[{title}](/d/{uid}/{PATH_BY_UID[uid]})")
    return (
        "### Navigation\n\n"
        "- Portfolio: " + " · ".join(portfolio_items) + "\n"
        "- Service dashboards (`Grafana Metrics`, `Prometheus Stats`) are provisioned "
        "only with `dashboard_profile=full`; use Grafana Explore if Prometheus is provisioned."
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
        "tags": ["bioetl", "prometheus-only", "full-profile-unavailable"],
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
                "title": "Full dashboard profile unavailable",
                "type": "text",
                "gridPos": {"x": 0, "y": 0, "w": 24, "h": 12},
                "options": {
                    "mode": "markdown",
                    "content": (
                        "## Full dashboard profile unavailable\n\n"
                        "> **FAIL-CLOSED MODE (`prometheus_only`):** This static dashboard is "
                        "the fail-closed prometheus_only profile. No retention, replay, "
                        "identity, or run verdict can be inferred. This notice performs no "
                        "queries and does not report a healthy state.\n\n"
                        "### Scope & Diagnostic Checklist\n\n"
                        f"- **Unavailable on this screen:** {detail}\n"
                        "- **If Prometheus is provisioned, Grafana Explore:** Direct runtime metrics, "
                        "global alert expressions, and fleet counters.\n"
                        "- **Bootstrap reason (15144):** Read `dashboard_reason`, `prometheus`, `ops_http` and "
                        "`reason` in `/var/lib/grafana/bioetl-bootstrap-status.json`. "
                        "If `ops_http` is not connected, this page explicitly states "
                        "`Ops HTTP not connected — check bootstrap status for dashboard_reason=ops_http_unavailable`. "
                        "For other reasons (e.g., full provider unavailable while Ops HTTP is healthy), "
                        "the reason text remains precise and does not falsely report Ops HTTP failure.\n\n"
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
