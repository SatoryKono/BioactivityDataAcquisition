#!/usr/bin/env python3
"""Emit static panel audit matrix for shipped Grafana dashboards."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
DASHBOARD_DIR = ROOT / "grafana" / "dashboards"
INVENTORY_CONTRACT = (
    ROOT
    / "docs"
    / "03-guides"
    / "dashboards"
    / "contracts"
    / "dashboard-inventory.yaml"
)
CONTENT_CONTRACT = (
    ROOT
    / "docs"
    / "03-guides"
    / "dashboards"
    / "contracts"
    / "panel-content-contract.yaml"
)
HTTP_DATASOURCE_HINTS = (
    "quarantine explorer",
    "bioetl ops http",
    "bioetl-ops-http",
    "infinity",
)


def expected_panel_count_from_inventory(
    inventory_path: Path = INVENTORY_CONTRACT,
) -> int:
    """Sum `panel_count` for every shipped UID in the inventory contract."""
    payload = yaml.safe_load(inventory_path.read_text(encoding="utf-8"))
    dashboards = payload.get("dashboards", []) if isinstance(payload, dict) else []
    total = 0
    for entry in dashboards:
        if isinstance(entry, dict) and isinstance(entry.get("panel_count"), int):
            total += int(entry["panel_count"])
    return total


# Derived from dashboard-inventory.yaml. Do not hardcode a stale baseline.
EXPECTED_PANEL_COUNT = expected_panel_count_from_inventory()


def _content_contract_by_panel(
    content_contract_path: Path = CONTENT_CONTRACT,
) -> dict[tuple[str, str], dict[str, object]]:
    """Вернуть content contract records, индексированные по UID и panel ID."""
    payload = yaml.safe_load(content_contract_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{content_contract_path}: expected YAML mapping")
    dashboards = payload.get("dashboards", {})
    if not isinstance(dashboards, dict):
        raise ValueError(f"{content_contract_path}: dashboards must be a mapping")
    records: dict[tuple[str, str], dict[str, object]] = {}
    for uid, dashboard in dashboards.items():
        if not isinstance(uid, str) or not isinstance(dashboard, dict):
            continue
        panels = dashboard.get("panels", {})
        if not isinstance(panels, dict):
            continue
        for panel_id, record in panels.items():
            if isinstance(panel_id, str) and isinstance(record, dict):
                records[(uid, panel_id)] = record
    return records


def _contract_string_list(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return []
    return list(value)


def _joined_contract_list(value: object) -> str:
    return ",".join(_contract_string_list(value))


def _iter_panels(payload: dict[str, object]) -> list[dict[str, object]]:
    panels: list[dict[str, object]] = []
    raw_panels = payload.get("panels", [])
    stack = (
        [panel for panel in raw_panels if isinstance(panel, dict)]
        if isinstance(raw_panels, list)
        else []
    )
    while stack:
        panel = stack.pop(0)
        panels.append(panel)
        nested = panel.get("panels", [])
        if isinstance(nested, list):
            stack[0:0] = [item for item in nested if isinstance(item, dict)]
    return panels


def _datasource_kind(panel: dict[str, object]) -> str:
    datasource = panel.get("datasource")
    if isinstance(datasource, dict):
        ds_type = str(datasource.get("type", "")).lower()
        ds_uid = str(datasource.get("uid", "")).lower()
        if ds_type == "prometheus" or "prometheus" in ds_uid:
            return "prometheus"
        if ds_type in {"yesoreyeram-infinity-datasource", "infinity"}:
            return "http"
        name = str(datasource.get("uid", datasource.get("type", ""))).lower()
        if any(hint in name for hint in HTTP_DATASOURCE_HINTS):
            return "http"
        return ds_type or "unknown"
    if isinstance(datasource, str):
        lowered = datasource.lower()
        if "prometheus" in lowered:
            return "prometheus"
        if any(hint in lowered for hint in HTTP_DATASOURCE_HINTS):
            return "http"
    return "unknown"


def _panel_exprs(panel: dict[str, object]) -> list[str]:
    exprs: list[str] = []
    raw_targets = panel.get("targets", [])
    if not isinstance(raw_targets, list):
        return exprs
    for target in raw_targets:
        if not isinstance(target, dict):
            continue
        expr = target.get("expr")
        if isinstance(expr, str) and expr.strip():
            exprs.append(expr.strip())
        url = target.get("url")
        if isinstance(url, str) and url.strip():
            exprs.append(url.strip())
    return exprs


def _contract_field(record: dict[str, object] | None, field: str) -> object:
    return record.get(field) if record is not None else None


def _panel_audit_row(
    *,
    dashboard_path: Path,
    uid: str,
    panel: dict[str, object],
    content_record: dict[str, object] | None,
) -> dict[str, str]:
    panel_id = str(panel.get("id", ""))
    title = str(panel.get("title", ""))
    normalized_title = title.strip().lower()
    expr_blob = " | ".join(_panel_exprs(panel))
    covered = content_record is not None
    return {
        "dashboard_uid": uid,
        "dashboard_file": dashboard_path.name,
        "panel_id": panel_id,
        "panel_title": title,
        "panel_type": str(panel.get("type", "")),
        "content_contract_status": "covered" if covered else "missing",
        "eligible": "true",
        "enrolled": "true" if covered else "false",
        "coverage_reason": "all_shipped_panels" if covered else "missing_shipped_panel",
        "content_role": str(_contract_field(content_record, "role") or ""),
        "content_tier": str(_contract_field(content_record, "tier") or ""),
        "content_scope": str(_contract_field(content_record, "scope") or ""),
        "content_state_model": _joined_contract_list(
            _contract_field(content_record, "state_model")
        ),
        "fixture_case_count": str(
            len(_contract_string_list(_contract_field(content_record, "fixture_cases")))
        ),
        "render_profile_count": str(
            len(
                _contract_string_list(
                    _contract_field(content_record, "render_profiles")
                )
            )
        ),
        "datasource_kind": _datasource_kind(panel),
        "uses_run_id_in_promql": str("run_id=" in expr_blob),
        "uses_run_type_in_promql": str(
            "run_type=~" in expr_blob or 'run_type="' in expr_blob
        ),
        "is_identity_panel": str(normalized_title == "id"),
        "is_processed_records_panel": str(normalized_title == "processed records"),
        "is_provider_status_panel": str(
            normalized_title == "status" and uid == "bioetl-provider-health-v2"
        ),
        "query_preview": expr_blob[:500],
        "live_audit_status": "not_run",
        "live_classification": "",
        "render_status": "not_run",
    }


def _collect_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    content_contract = _content_contract_by_panel()
    for dashboard_path in sorted(DASHBOARD_DIR.glob("*.json")):
        if dashboard_path.name.endswith(".backup"):
            continue
        payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
        uid = str(payload.get("uid", dashboard_path.stem))
        for panel in _iter_panels(payload):
            panel_id = str(panel.get("id", ""))
            content_record = content_contract.get((uid, panel_id))
            rows.append(
                _panel_audit_row(
                    dashboard_path=dashboard_path,
                    uid=uid,
                    panel=panel,
                    content_record=content_record,
                )
            )
    return rows


def _query_sources(panel: dict) -> list[tuple[str, dict, list]]:
    """Keep plugin requests separate from Grafana targets and donor frames."""
    steps = panel.get("transformations", [])
    sources = [("target", t, steps) for t in panel.get("targets", [])]
    options = panel.get("options", {})
    view = options.get("currentView", {})
    for t in view.get("queries", []):
        sources.append(("currentView", t, view.get("transformations", []) + steps))
    href = options.get("replayVerdict", {}).get("requestHref")
    if href:
        sources.append(
            ("replayVerdict", {"url": href, "datasource": "bioetl-ops-http"}, steps)
        )
    return sources


def _query_row(
    model: dict, profile: str, panel: dict, kind: str, target: dict, steps: list
) -> dict[str, str]:
    """Expose stable join keys without exporting URLs, query literals or current values."""
    source = target.get("datasource") or panel.get("datasource")
    donor = target.get("panelId")
    settings = panel.get("fieldConfig", {})
    units = {settings.get("defaults", {}).get("unit", "")}
    for item in settings.get("overrides", []):
        units.update(p["value"] for p in item["properties"] if p["id"] == "unit")
    query = {k: v for k, v in target.items() if k not in {"current", "options"}}
    raw = json.dumps(query, sort_keys=True, ensure_ascii=False)
    names = {v["name"] for v in model.get("templating", {}).get("list", [])}
    used = set(re.findall(r"\$\{?(\w+)", raw))
    window = dict(model.get("time", {}))
    window.update({k: panel[k] for k in ("timeFrom", "timeShift") if panel.get(k)})
    return {
        "profile": profile,
        "dashboard_uid": model["uid"],
        "panel_id": str(panel.get("id", "")),
        "kind": kind,
        "ref_id": target.get("refId") or target.get("name", ""),
        "hidden": str(bool(target.get("hide", False))).lower(),
        "source": "dashboard"
        if donor is not None
        else _datasource_kind({"datasource": source}),
        "donor": "" if donor is None else str(donor),
        "variables": ",".join(
            sorted(v for v in used if v in names or v.startswith("__"))
        ),
        "transformations": ",".join(step["id"] for step in steps),
        "units": ",".join(sorted(filter(None, units))),
        "window": json.dumps(window, sort_keys=True),
        "instant": str(target.get("instant", "")).lower(),
        "range": str(target.get("range", "")).lower(),
        "spec_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "runtime_status": "NOT VERIFIED",
    }


def _profile_paths(
    profile: str, root: Path, operators: set[str], services: set[str]
) -> list[Path]:
    from scripts.engineering.qa.report_dashboard_inventory import (
        provisioned_service_paths,
    )

    if {p.name for p in root.glob("*.json")} - {"profile.json"} != operators:
        raise ValueError(f"{profile}: operator dashboard inventory drift")
    paths = [root / filename for filename in sorted(operators)]
    if profile != "prometheus_only":
        extra = provisioned_service_paths(root)
        if {p.name for p in extra} != services:
            raise ValueError(f"{profile}: service profile drift")
        paths.extend(extra)
    return paths


def _dashboard_query_rows(profile: str, root: Path, path: Path) -> list[dict[str, str]]:
    rows = []
    model = json.loads(path.read_bytes())
    if path.parent == root and model["uid"] != path.stem:
        raise ValueError(f"{profile}: UID drift in {path.name}")
    panels = _iter_panels(model)
    known = {p["id"] for p in panels}
    if not panels or len(known) != len(panels):
        raise ValueError(f"{profile}: invalid panel inventory in {path.name}")
    for panel in panels:
        for kind, target, steps in _query_sources(panel):
            if "panelId" in target and target["panelId"] not in known:
                raise ValueError(f"{path.name} panel {panel['id']}: missing donor")
            rows.append(_query_row(model, profile, panel, kind, target, steps))
    for variable in model.get("templating", {}).get("list", []):
        if variable["type"] == "query":
            rows.append(_query_row(model, profile, {}, "variable", variable, []))
    return rows


def _query_rows() -> list[dict[str, str]]:
    """Inventory all provisioned query paths, including hidden query variables."""
    from scripts.engineering.qa.report_dashboard_inventory import (
        PROFILE_ROOTS,
        provisioned_service_paths,
    )

    rows = []
    inventory = yaml.safe_load(INVENTORY_CONTRACT.read_bytes())
    operators = {entry["uid"] + ".json" for entry in inventory["dashboards"]}
    services = {p.name for p in provisioned_service_paths(DASHBOARD_DIR)}
    if not services:
        raise ValueError("Missing service dashboard providers")
    for profile in ("canonical", "adaptive", "prometheus_only"):
        root = ROOT / PROFILE_ROOTS[profile]
        for path in _profile_paths(profile, root, operators, services):
            rows.extend(_dashboard_query_rows(profile, root, path))
    keys = [
        (r["profile"], r["dashboard_uid"], r["panel_id"], r["kind"], r["ref_id"])
        for r in rows
    ]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate query identity")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT
        / "reports"
        / "observability"
        / "grafana"
        / "panel_audit_static.csv",
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--query-output",
        type=Path,
        help="Write a separate cross-profile query matrix instead of the panel CSV.",
    )
    args = parser.parse_args(argv)
    if args.query_output and args.query_output.resolve() == args.output.resolve():
        parser.error("Keep query and panel output files separate")

    try:
        rows = _query_rows() if args.query_output else _collect_rows()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"panel audit matrix error: {exc}", file=sys.stderr)
        return 1
    # Includes collapsed row headers. Expected count is the YAML inventory sum.
    if not args.query_output and args.check and len(rows) != EXPECTED_PANEL_COUNT:
        print(
            f"panel count mismatch: expected {EXPECTED_PANEL_COUNT}, got {len(rows)}",
            file=sys.stderr,
        )
        return 1

    if args.query_output:
        args.output = args.query_output
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else []
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    kind = "query" if args.query_output else "panel"
    print(f"wrote {len(rows)} {kind} rows -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
