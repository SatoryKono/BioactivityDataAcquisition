"""Generate the JSON-to-Scenes semantic parity ledger for ADR-053."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[3]
DASHBOARDS = ROOT / "grafana" / "dashboards"
ROUTES = (
    ROOT
    / "grafana"
    / "plugins"
    / "bioetl-scenes-app"
    / "src"
    / "routes"
    / "routes.json"
)
DEFAULT_JSON = ROOT / "reports" / "observability" / "scenes-parity-ledger.json"
DEFAULT_MD = ROOT / "reports" / "observability" / "scenes-parity-ledger.md"

# Snake_case allow-list aligned with grafana/plugins/bioetl-scenes-app/src/kernel/contracts.ts
# CONTEXT_KEYS / QUERY_KEYS (including timezone).
CONTEXT_ALLOW_LIST: tuple[str, ...] = (
    "workflow",
    "pipeline",
    "from",
    "to",
    "timezone",
    "run_type",
    "run_id",
    "provider",
    "stage",
    "reason",
    "basis",
    "origin",
)

PrimaryBinding = tuple[str, str, int]

# ADR-053, five-dashboard cutover (#14598). Keep the accepted v1 bindings
# independent of both generated rows and the routes under test. Otherwise
# deleting an entry in routes.json also shrinks the expected set.
_V1_PRIMARY_PANELS = {
    ("operations-home", "bioetl-overview-v2"): (9604, 9002, 9300),
    ("dependency-health", "bioetl-overview-v2"): (9480, 9481),
    ("pipeline-flow", "bioetl-incident-v1"): (9101, 9102, 9105, 9991),
    ("incident-console", "bioetl-incident-v1"): (9400, 2005, 2006, 2010),
    ("data-trust-recovery", "bioetl-control-plane-v1"): (9422, 9423),
    ("data-trust-recovery", "bioetl-dq-v2"): (9403,),
    ("run-explorer", "bioetl-run-explorer-v1"): (3010,),
}
_V1_BINDINGS = {
    (slug, uid, panel_id)
    for (slug, uid), panel_ids in _V1_PRIMARY_PANELS.items()
    for panel_id in panel_ids
}


def _sha256(path: Path) -> str:
    """Hash file bytes with platform-independent LF newline normalization."""
    payload = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(payload).hexdigest()


def _walk_panels(panels: object) -> Iterator[dict[str, Any]]:
    if not isinstance(panels, list):
        return
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        yield panel
        yield from _walk_panels(panel.get("panels"))


def _display_title(panel: dict[str, Any]) -> str:
    options = panel.get("options")
    if isinstance(options, dict):
        custom_title = options.get("bioetlDisplayTitle")
        if isinstance(custom_title, str) and custom_title.strip():
            return custom_title.strip()
    return str(panel.get("title") or "")


def _targets(panel: dict[str, Any]) -> list[dict[str, Any]]:
    targets = panel.get("targets")
    if not isinstance(targets, list):
        return []
    return [target for target in targets if isinstance(target, dict)]


def _source_summary(panel: dict[str, Any]) -> dict[str, object]:
    targets = _targets(panel)
    datasource = panel.get("datasource")
    datasource_uid = None
    datasource_type = None
    if isinstance(datasource, dict):
        datasource_uid = datasource.get("uid")
        datasource_type = datasource.get("type")
    expressions = [
        str(target.get("expr") or target.get("url") or target.get("query") or "")
        for target in targets
    ]
    return {
        "datasource_uid": datasource_uid,
        "datasource_type": datasource_type,
        "target_count": len(targets),
        "expressions": [expression for expression in expressions if expression],
    }


def _routes_by_dashboard_uid(
    routes: Sequence[Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Map each compatibility UID to every route that references it (no overwrite)."""
    mapping: dict[str, list[dict[str, Any]]] = {}
    for route in routes:
        for uid in route["compatibilityUids"]:
            mapping.setdefault(str(uid), []).append(dict(route))
    return mapping


def _primary_panel_owners(
    routes_for_uid: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Map primary panel id → owning route for one dashboard UID.

    Primary panel ids across routes that share a UID must not collide; a
    collision raises so the ledger cannot silently drop a binding.
    """
    owners: dict[int, dict[str, Any]] = {}
    for route in routes_for_uid:
        for raw_id in route["primaryPanelIds"]:
            panel_id = int(raw_id)
            prior = owners.get(panel_id)
            if prior is not None and prior["slug"] != route["slug"]:
                raise ValueError(
                    "primary panel id collision on shared dashboard UID: "
                    f"panel_id={panel_id} routes={prior['slug']!r},{route['slug']!r}"
                )
            owners[panel_id] = dict(route)
    return owners


def _panel_ids(dashboard: Mapping[str, Any]) -> set[int]:
    ids: set[int] = set()
    for panel in _walk_panels(dashboard.get("panels")):
        if panel.get("type") == "row":
            continue
        raw_id = panel.get("id")
        if raw_id is None:
            continue
        ids.add(int(raw_id))
    return ids


def expected_route_primary_bindings(
    *,
    routes: Sequence[Mapping[str, Any]],
    dashboard_panel_ids: Mapping[str, set[int]],
) -> set[PrimaryBinding]:
    """Return the set of (route slug, dashboard UID, panel id) primary bindings.

    A listed primary panel contributes one triple per compatibility UID on which
    the panel actually exists. Order of ``routes`` does not affect the set.
    """
    bindings: set[PrimaryBinding] = set()
    for route in routes:
        slug = str(route["slug"])
        primary_ids = [int(value) for value in route["primaryPanelIds"]]
        for uid in route["compatibilityUids"]:
            uid_key = str(uid)
            present = dashboard_panel_ids.get(uid_key, set())
            for panel_id in primary_ids:
                if panel_id in present:
                    bindings.add((slug, uid_key, panel_id))
    return bindings


def missing_route_primary_panel_ids(
    *,
    routes: Sequence[Mapping[str, Any]],
    dashboard_panel_ids: Mapping[str, set[int]],
) -> dict[str, list[int]]:
    """Per-route primary panel ids absent from every compatibility UID board."""
    missing: dict[str, list[int]] = {}
    for route in routes:
        slug = str(route["slug"])
        available: set[int] = set()
        for uid in route["compatibilityUids"]:
            available |= dashboard_panel_ids.get(str(uid), set())
        absent = sorted(
            panel_id
            for panel_id in (int(value) for value in route["primaryPanelIds"])
            if panel_id not in available
        )
        if absent:
            missing[slug] = absent
    return missing


def _binding_records(bindings: set[PrimaryBinding]) -> list[dict[str, object]]:
    return [
        {
            "route": route,
            "dashboard_uid": uid,
            "panel_id": panel_id,
        }
        for route, uid, panel_id in sorted(bindings)
    ]


def _panel_disposition(*, panel_id: int, primary_ids: set[int], has_query: bool) -> str:
    if panel_id in primary_ids:
        return "route-primary"
    return "advanced-evidence" if has_query else "fallback-only"


def _scene_panel_row(
    *,
    uid: str,
    panel: dict[str, Any],
    route: Mapping[str, Any],
    primary_ids: set[int],
) -> tuple[dict[str, object], str | None]:
    panel_id = int(panel["id"])
    source = _source_summary(panel)
    raw_expressions = source["expressions"]
    expressions = (
        [str(value) for value in raw_expressions]
        if isinstance(raw_expressions, list)
        else []
    )
    target_count = source["target_count"]
    disposition = _panel_disposition(
        panel_id=panel_id,
        primary_ids=primary_ids,
        has_query=isinstance(target_count, int) and target_count > 0,
    )
    violation = None
    if source["datasource_type"] == "prometheus" and any(
        "run_id" in expression for expression in expressions
    ):
        violation = f"{uid}#{panel_id}"
    return {
        "dashboard_uid": uid,
        "panel_id": panel_id,
        "panel_title": _display_title(panel),
        "route": route["slug"],
        "component": (
            route["decisionObjects"][0]
            if disposition == "route-primary"
            else "JSON fallback"
        ),
        "disposition": disposition,
        "source": source,
        "basis": "preserved-from-json",
        "empty_semantics": "preserved-from-json",
        "json_fallback": f"/d/{uid}",
    }, violation


def _dashboard_scene_rows(
    *,
    dashboard: Mapping[str, Any],
    routes_for_uid: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, object]], list[str]]:
    uid = str(dashboard["uid"])
    owners = _primary_panel_owners(routes_for_uid)
    primary_ids = set(owners)
    # Non-primary panels stay attributed to the first route that lists this UID.
    default_route = dict(routes_for_uid[0])
    rows: list[dict[str, object]] = []
    violations: list[str] = []
    for panel in _walk_panels(dashboard.get("panels")):
        if panel.get("type") == "row":
            continue
        panel_id = int(panel["id"])
        route = owners.get(panel_id, default_route)
        row, violation = _scene_panel_row(
            uid=uid,
            panel=dict(panel),
            route=route,
            primary_ids=primary_ids,
        )
        rows.append(row)
        if violation is not None:
            violations.append(violation)
    return rows, violations


def build_payload() -> dict[str, object]:
    contract = json.loads(ROUTES.read_text(encoding="utf-8"))
    routes = contract["routes"]
    uid_to_routes = _routes_by_dashboard_uid(routes)

    rows: list[dict[str, object]] = []
    run_id_prometheus_violations: list[str] = []
    dashboard_hashes: dict[str, str] = {}
    dashboard_panel_ids: dict[str, set[int]] = {}

    for path in sorted(DASHBOARDS.glob("*.json")):
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        uid = str(dashboard["uid"])
        dashboard_hashes[uid] = _sha256(path)
        dashboard_panel_ids[uid] = _panel_ids(dashboard)
        if uid not in uid_to_routes:
            continue  # Report the unmapped UID and missing bindings below.
        dashboard_rows, violations = _dashboard_scene_rows(
            dashboard=dashboard, routes_for_uid=uid_to_routes[uid]
        )
        rows.extend(dashboard_rows)
        run_id_prometheus_violations.extend(violations)

    found_bindings = {
        (str(row["route"]), str(row["dashboard_uid"]), cast(int, row["panel_id"]))
        for row in rows
        if row["disposition"] == "route-primary"
    }
    declared_bindings = expected_route_primary_bindings(
        routes=routes, dashboard_panel_ids=dashboard_panel_ids
    )
    missing_bindings = _V1_BINDINGS - found_bindings
    unexpected_bindings = found_bindings - _V1_BINDINGS
    missing_panels = missing_route_primary_panel_ids(
        routes=routes, dashboard_panel_ids=dashboard_panel_ids
    )
    bound_routes = {route for route, _uid, _panel_id in found_bindings}
    expected_routes = {route for route, _uid, _panel_id in _V1_BINDINGS}
    fallback_links = [
        (route["slug"], uid) for route in routes for uid in route["compatibilityUids"]
    ]

    mapped_uids = sorted(uid_to_routes)
    shipped_uids = sorted(dashboard_hashes)
    bindings_complete = (
        not missing_bindings
        and not unexpected_bindings
        and not missing_panels
        and bound_routes == expected_routes
        and declared_bindings == found_bindings
        and len(routes) == len(expected_routes)
        and sorted(fallback_links) == sorted(_V1_PRIMARY_PANELS)
    )
    return {
        "schema_version": "bioetl-scenes-parity-v1",
        "adr": "ADR-053",
        "authoritative_surface": "grafana/dashboards/*.json",
        "route_contract_sha256": _sha256(ROUTES),
        "dashboard_sha256": dashboard_hashes,
        "summary": {
            "route_count": len(routes),
            "dashboard_uid_count": len(shipped_uids),
            "panel_disposition_count": len(rows),
            "route_primary_binding_count": len(found_bindings),
            "route_primary_route_count": len(bound_routes),
            "expected_route_primary_binding_count": len(_V1_BINDINGS),
            "expected_route_primary_route_count": len(expected_routes),
            "missing_route_primary_bindings": _binding_records(missing_bindings),
            "unexpected_route_primary_bindings": _binding_records(unexpected_bindings),
            "missing_route_primary_panel_ids": missing_panels,
            "unmapped_dashboard_uids": sorted(set(shipped_uids) - set(mapped_uids)),
            "missing_dashboard_uids": sorted(set(mapped_uids) - set(shipped_uids)),
            "run_id_prometheus_violations": run_id_prometheus_violations,
            "hidden_datasources": contract["hidden_datasources"],
            "write_actions": contract["write_actions"],
            "parity_status": (
                "pass"
                if bindings_complete
                and not run_id_prometheus_violations
                and set(shipped_uids) == set(mapped_uids)
                else "fail"
            ),
        },
        "route_primary_bindings": _binding_records(found_bindings),
        "context_contract": {
            "allow_list": list(CONTEXT_ALLOW_LIST),
            "preserves_time": True,
            "preserves_origin": True,
            "round_trip_test": "src/kernel/contracts.test.ts",
        },
        "visual_upgrade_gates": {
            "pipeline_stage_swimlane": "disabled_pending_ordered_stage_frame_fixture",
            "accounting_funnel": "disabled_pending_conservation_frame_fixture",
            "event_annotations": "disabled_pending_stable_event_source",
            "heatmap": "disabled_pending_bounded_dimension_fixture",
            "topology_sankey_waterfall": "forbidden_without_separate_contract",
        },
        "panels": rows,
    }


def _render_markdown(payload: dict[str, object]) -> str:
    summary = payload["summary"]
    assert isinstance(summary, dict)
    panels = payload["panels"]
    assert isinstance(panels, list)
    by_disposition: dict[str, int] = {}
    for row in panels:
        assert isinstance(row, dict)
        disposition = str(row["disposition"])
        by_disposition[disposition] = by_disposition.get(disposition, 0) + 1
    lines = [
        "# JSON ↔ Scenes semantic parity ledger",
        "",
        "Generated by `python -m scripts.engineering.qa.report_dashboard_scenes_parity`.",
        "",
        f"- Status: **{summary['parity_status']}**",
        f"- Routes: {summary['route_count']}",
        f"- JSON UIDs: {summary['dashboard_uid_count']}",
        f"- Panel dispositions: {summary['panel_disposition_count']}",
        (
            "- Route-primary bindings: "
            f"{summary['route_primary_binding_count']}/"
            f"{summary['expected_route_primary_binding_count']} "
            f"across {summary['route_primary_route_count']}/"
            f"{summary['expected_route_primary_route_count']} routes"
        ),
        f"- `run_id` Prometheus violations: {len(summary['run_id_prometheus_violations'])}",
        "",
        "## Dispositions",
        "",
    ]
    lines.extend(
        f"- `{name}`: {count}" for name, count in sorted(by_disposition.items())
    )
    lines.extend(
        [
            "",
            "All query functionality remains reachable through the authoritative JSON",
            "fallback. Shadow routes add no datasource or write path. Visual upgrades",
            "remain disabled until their explicit frame contracts exist.",
            "",
        ]
    )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--md-out", type=Path, default=DEFAULT_MD)
    return parser


def main(argv: list[str] | None = None) -> int:
    from scripts.engineering.common.repo_paths import (
        REPO_ROOT,
        confined_io_path,
        read_text_confined,
        write_text_confined,
    )

    args = _parser().parse_args(argv)
    # Confine CLI/LLM path args under REPO_ROOT before any I/O (pythonsecurity:S8707).
    json_out = confined_io_path(args.json_out, root=REPO_ROOT)
    md_out = confined_io_path(args.md_out, root=REPO_ROOT)
    payload = build_payload()
    json_text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    md_text = _render_markdown(payload)
    if args.check:
        for path, expected in ((json_out, json_text), (md_out, md_text)):
            if not path.is_file():
                raise SystemExit(
                    f"Scenes parity ledger is missing at {path.relative_to(REPO_ROOT)}"
                )
            if read_text_confined(path, root=REPO_ROOT) != expected:
                raise SystemExit(
                    f"Scenes parity ledger is stale at {path.relative_to(REPO_ROOT)}"
                )
        summary = payload["summary"]
        assert isinstance(summary, dict)
        if summary.get("parity_status") != "pass":
            raise SystemExit(
                f"Scenes parity_status={summary.get('parity_status')!r}; expected 'pass'"
            )
    else:
        write_text_confined(json_out, json_text, root=REPO_ROOT)
        write_text_confined(md_out, md_text, root=REPO_ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
