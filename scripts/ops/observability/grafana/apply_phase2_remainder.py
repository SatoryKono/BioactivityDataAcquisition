#!/usr/bin/env python3
"""Apply Phase 2 remainder (rev7 §§2.1–2.3, 2.7) on provisioned Grafana JSON.

Safe to re-run. Does not touch RF/#12708 surfaces. Pair with
``apply_phase25_srs_prr_budget.py`` (already applied) and
``lint_dashboard_phase2.py``.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from scripts.ops.observability.grafana.dashboard_context_links import PATH_BY_UID
from scripts.ops.observability.grafana.render_nav_bus import (
    BUS,
    DASH_DIR,
    FILE_BY_UID,
    NAV_HEIGHT,
    _attach_nav_bus,
    _stamp_nav_panel,
    write_dashboard_source,
)

ROOT = Path(__file__).resolve().parents[4]


def _walk(panels: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    stack = list(panels)
    while stack:
        panel = stack.pop(0)
        if not isinstance(panel, dict):
            continue
        out.append(panel)
        nested = panel.get("panels")
        if isinstance(nested, list):
            stack[0:0] = [item for item in nested if isinstance(item, dict)]
    return out


def _shift_panels_down_for_nav(panels: list[Any]) -> None:
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        grid = panel.get("gridPos")
        if isinstance(grid, dict) and isinstance(grid.get("y"), int):
            grid["y"] = int(grid["y"]) + NAV_HEIGHT


def _compact_run_explorer_first_window(panels: list[Any]) -> None:
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        grid = panel.get("gridPos")
        if not isinstance(grid, dict):
            continue
        if panel.get("id") == 1:
            grid.update({"x": 0, "y": 2, "w": 24, "h": 2})
        elif panel.get("id") == 3010:
            grid.update({"x": 0, "y": 4, "w": 24, "h": 12})


def _ensure_nav(payload: dict[str, Any], *, uid: str) -> None:
    panels = payload.setdefault("panels", [])
    if not isinstance(panels, list):
        raise SystemExit(f"{uid}: panels must be a list")
    nav = next((p for p in panels if isinstance(p, dict) and p.get("id") == 1000), None)
    if nav is None:
        nav = {
            "id": 1000,
            "type": "text",
            "title": "",
            "gridPos": {"x": 0, "y": 0, "w": 24, "h": NAV_HEIGHT},
            "options": {"mode": "html", "content": ""},
            "links": [],
            "description": "",
        }
        _shift_panels_down_for_nav(panels)
        panels.insert(0, nav)
    _stamp_nav_panel(nav, panels)
    _attach_nav_bus(nav, current_uid=uid)
    if uid == "bioetl-run-explorer-v1":
        _compact_run_explorer_first_window(panels)


def _move_data_links_to_panel_links(panel: dict[str, Any]) -> None:
    options = panel.get("options")
    if not isinstance(options, dict):
        return
    data_links = options.pop("dataLinks", None)
    if not isinstance(data_links, list) or not data_links:
        return
    existing = panel.get("links")
    links = list(existing) if isinstance(existing, list) else []
    seen = {
        (link.get("title"), link.get("url")) for link in links if isinstance(link, dict)
    }
    for link in data_links:
        if not isinstance(link, dict):
            continue
        key = (link.get("title"), link.get("url"))
        if key in seen:
            continue
        links.append(link)
        seen.add(key)
    panel["links"] = links


VIEW_PANEL_BROKEN_REPLAY = "viewPanel=130"
VIEW_PANEL_REPLAY_CHECKS = "viewPanel=9423"
_CP_SCOPE_VIEW_PANELS = frozenset({"9423", "9414", "9415", "9416"})
_RUN_ID_QUERYPARAM = "${run_id:queryparam}"
_HTML_AMP = "&amp;"
_RUN_ID_CLEARED = "var-run_id=-"
_CONTEXT_QUERYPARAMS = (
    f"${{pipeline:queryparam}}&amp;${{run_type:queryparam}}&amp;{_RUN_ID_QUERYPARAM}"
)


def _ensure_run_id_on_cp_scope_links(panel: dict[str, Any]) -> None:
    """CP panel 9400 deep-links need run_id when includeVars is false."""
    links = panel.get("links")
    if not isinstance(links, list):
        return
    for link in links:
        if not isinstance(link, dict):
            continue
        url = link.get("url")
        if not isinstance(url, str) or _RUN_ID_QUERYPARAM in url:
            continue
        match = re.search(r"(?:^|[?&])viewPanel=(\d+)", url.replace(_HTML_AMP, "&"))
        if match is None or match.group(1) not in _CP_SCOPE_VIEW_PANELS:
            continue
        needle = f"viewPanel={match.group(1)}"
        link["url"] = url.replace(needle, f"{_RUN_ID_QUERYPARAM}&{needle}")


def _is_github_host(url: str) -> bool:
    """True when the URL host is github.com or a subdomain of it."""
    host = urlsplit(url).hostname
    if not host:
        return False
    normalized = host.lower().rstrip(".")
    return normalized == "github.com" or normalized.endswith(".github.com")


def _github_docs_or_runbook(url: str) -> bool:
    normalized = url.replace(_HTML_AMP, "&")
    if not _is_github_host(normalized):
        return False
    path = urlsplit(normalized).path
    return "/blob/main/docs/" in path or "/runbooks/" in path


def _strip_github_grafana_query(url: str) -> str:
    parts = urlsplit(url.replace(_HTML_AMP, "&"))
    if not (parts.query or "${" in url):
        return url
    path_only = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return path_only.split("?", 1)[0]


def _percentencode_data_fields(url: str) -> str:
    for field in ("workflow", "pipeline", "run_type"):
        bare = f"${{__data.fields.{field}}}"
        encoded = f"${{__data.fields.{field}:percentencode}}"
        # Avoid double-encoding already-qualified templates.
        url = url.replace(encoded, "\0")
        url = url.replace(bare, encoded)
        url = url.replace("\0", encoded)
    return url


def _rewrite_static_slugs(url: str) -> str:
    for uid, path in PATH_BY_UID.items():
        bad = f"/d/{uid}/{uid}"
        if bad in url:
            url = url.replace(bad, f"/d/{uid}/{path}")
    return url


def _rewrite_url(url: str) -> str:
    if not isinstance(url, str) or not url:
        return url

    url = _rewrite_static_slugs(url)
    # F-27 dynamic: /d/${action_dashboard_uid}/${action_dashboard_uid}
    url = url.replace(
        "/d/${__data.fields.action_dashboard_uid}/${__data.fields.action_dashboard_uid}",
        "/d/${__data.fields.action_dashboard_uid}/",
    )
    # F-14 action_path glue: /${action_path}&… → /${action_path} (path already has ?)
    url = url.replace(
        "/${__data.fields.action_path}&",
        "/${__data.fields.action_path}",
    )
    if "${__data.fields.action_path}" in url and "var-pipeline=" in url:
        url = "/${__data.fields.action_path}"
    if _github_docs_or_runbook(url):
        url = _strip_github_grafana_query(url)
    url = url.replace(VIEW_PANEL_BROKEN_REPLAY, VIEW_PANEL_REPLAY_CHECKS)
    # F-12 Incident 9101 → DQ: do not carry page run_id into a different pipeline.
    if (
        "/d/bioetl-dq-v2/" in url
        and "var-pipeline=${__data.fields.pipeline" in url
        and _RUN_ID_QUERYPARAM in url
    ):
        url = url.replace(_RUN_ID_QUERYPARAM, _RUN_ID_CLEARED)
    return _percentencode_data_fields(url)


def _rewrite_links_in_obj(value: Any) -> None:
    if isinstance(value, dict):
        if "url" in value and isinstance(value["url"], str):
            value["url"] = _rewrite_url(value["url"])
        for item in value.values():
            _rewrite_links_in_obj(item)
    elif isinstance(value, list):
        for item in value:
            _rewrite_links_in_obj(item)


def _fix_incident_2542(panel: dict[str, Any]) -> None:
    options = panel.setdefault("options", {})
    if not isinstance(options, dict):
        return
    # Provider Health label → Run Overview (canonical destination); drop Incident self-link.
    options["content"] = (
        '<div style="font-size:16px;line-height:1.25;padding:0;white-space:normal;'
        'overflow-wrap:anywhere">Cross-domain action: inspect dependencies in '
        f'<a href="/d/bioetl-overview-v2/3-run-overview?${{workflow:queryparam}}&amp;'
        f"{_CONTEXT_QUERYPARAMS}"
        '&amp;${__url_time_range}"><b>Run Overview</b></a>, rejects in '
        f'<a href="/d/bioetl-dq-v2/4-data-quality?${{workflow:queryparam}}&amp;'
        f"{_CONTEXT_QUERYPARAMS}"
        '&amp;${__url_time_range}"><b>Data Quality</b></a>, replay in '
        f'<a href="/d/bioetl-control-plane-v1/2-replay-readiness?${{workflow:queryparam}}&amp;'
        f"{_CONTEXT_QUERYPARAMS}"
        '&amp;${__url_time_range}"><b>Replay Readiness</b></a>.</div>'
    )


def _fix_runtime_dq_handoff(panel: dict[str, Any]) -> None:
    # Runtime blocker rows identify a pipeline and run type, not a workflow.
    links = panel.get("fieldConfig", {}).get("defaults", {}).get("links", [])
    for link in links:
        if link.get("url", "").startswith("/d/bioetl-dq-v2/4-data-quality?"):
            link["url"] = (
                "/d/bioetl-dq-v2/4-data-quality?var-workflow=$__all"
                "&var-pipeline=${__data.fields.pipeline:percentencode}"
                "&var-run_type=${__data.fields.run_type:percentencode}"
                "&var-run_id=-&${__url_time_range}"
            )


def _named_f13_rule(payload: dict[str, Any]) -> None:
    """Describe the recorded workflow or the explicit All scope in row links."""
    previous = (
        " F-13 workflow rule: when the row workflow label is empty/missing, "
        "handoffs omit var-workflow (do not emit null/empty workflow)."
    )
    note = (
        " Row links send the recorded workflow. When it is missing, "
        "var-workflow=$__all selects All and the full run ID stays selected."
    )
    for panel in _walk(payload.get("panels", [])):
        if panel.get("id") not in {3010, 9101}:
            continue
        description = str(panel.get("description") or "")
        description = description.replace(previous, "")
        if panel["id"] == 3010:
            workflow_note = note
        else:
            _fix_runtime_dq_handoff(panel)
            workflow_note = (
                " Open Data Quality uses the row pipeline and run type across all "
                "workflows and clears the selected Run ID."
            )
        if workflow_note.strip() not in description:
            description += workflow_note
        panel["description"] = description.strip()


def apply_dashboard(path: Path, *, uid: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    _ensure_nav(payload, uid=uid)
    for panel in _walk(payload.get("panels", [])):
        if panel.get("id") == 9400:
            _move_data_links_to_panel_links(panel)
            if uid == "bioetl-control-plane-v1":
                _ensure_run_id_on_cp_scope_links(panel)
        if uid == "bioetl-incident-v1" and panel.get("id") == 2542:
            _fix_incident_2542(panel)
    _rewrite_links_in_obj(payload)
    _named_f13_rule(payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    ok = True
    for item in BUS:
        uid = item["uid"]
        path = DASH_DIR / FILE_BY_UID[uid]
        before = path.read_bytes()
        payload = apply_dashboard(path, uid=uid)
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        after = serialized.encode("utf-8")
        if args.check:
            if before != after:
                print(f"DRIFT {path.name}")
                ok = False
            else:
                print(f"ok {path.name}")
            continue
        write_dashboard_source(path, serialized, root=ROOT)
        print(f"updated {path.name}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
