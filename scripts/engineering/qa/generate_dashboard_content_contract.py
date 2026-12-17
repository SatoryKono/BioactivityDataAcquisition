#!/usr/bin/env python3
"""Сгенерировать полный semantic content contract для shipped Grafana panels."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from scripts.engineering.qa.report_dashboard_inventory import provisioned_service_paths
from scripts.engineering.qa.validate_dashboard_content_contract import (
    service_observation,
)

ROOT = Path(__file__).resolve().parents[3]
DASHBOARD_DIR = ROOT / "grafana" / "dashboards"
CONTRACT_PATH = (
    ROOT
    / "docs"
    / "03-guides"
    / "dashboards"
    / "contracts"
    / "panel-content-contract.yaml"
)

_ALLOWED_ROLES = [
    "verdict",
    "confidence",
    "next_action",
    "navigation",
    "selected_range_count",
    "selected_range_duration",
    "identity_table",
    "accounting_table",
    "severity_table",
    "causes_table",
    "freshness",
    "forensic_table",
    "alert_timeline",
    "row_group",
    "guidance",
    "indicator",
    "evidence_table",
    "trend",
    "heatmap",
    "state_timeline",
]
_ALLOWED_SCOPES = ["current", "selected_run", "time_range", "global"]
_ALLOWED_EVIDENCE_SOURCES = ["prometheus", "ops_http", "grafana_builtin"]
_ALLOWED_STATES = [
    "OK",
    "WARN",
    "CRIT",
    "UNKNOWN",
    "INCOMPLETE",
    "ERROR",
    "VALID_EMPTY",
    "TELEMETRY_ABSENT",
    "N/A",
    "READY",
    "BLOCKED",
    "INSUFFICIENT",
    "UNSUPPORTED",
    "SELECT RUN",
    "QUERY ERROR",
]
_RENDER_PROFILES = ["full_dark", "full_light", "zoom_200"]
_ALLOWED_EMPTY_STATE_CLASSES = [
    "event_empty",
    "telemetry_missing",
    "unsupported",
    "select_run",
]
_NON_DATA_ROLES = frozenset({"navigation", "row_group", "guidance"})


def _iter_panels(payload: dict[str, object]) -> Iterable[dict[str, object]]:
    raw_panels = payload.get("panels", [])
    if not isinstance(raw_panels, list):
        return
    stack = [panel for panel in raw_panels if isinstance(panel, dict)]
    while stack:
        panel = stack.pop(0)
        yield panel
        nested = panel.get("panels", [])
        if isinstance(nested, list):
            stack[0:0] = [child for child in nested if isinstance(child, dict)]


def _is_ops_http(panel: dict[str, object]) -> bool:
    targets = panel.get("targets", [])
    if not isinstance(targets, list):
        targets = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        url = target.get("url")
        if isinstance(url, str) and "/ops/" in url:
            return True
        datasource = target.get("datasource")
        if (
            isinstance(datasource, dict)
            and datasource.get("type") == "yesoreyeram-infinity-datasource"
        ):
            return True
    datasource = panel.get("datasource")
    return (
        isinstance(datasource, dict)
        and datasource.get("type") == "yesoreyeram-infinity-datasource"
    )


def _uses_prometheus(panel: dict[str, object]) -> bool:
    datasource = panel.get("datasource")
    if isinstance(datasource, str) and datasource.lower() == "prometheus":
        return True
    if isinstance(datasource, dict) and datasource.get("type") == "prometheus":
        return True
    targets = panel.get("targets", [])
    if not isinstance(targets, list):
        targets = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        if isinstance(target.get("expr"), str) and target["expr"].strip():
            return True
        target_datasource = target.get("datasource")
        if (
            isinstance(target_datasource, dict)
            and target_datasource.get("type") == "prometheus"
        ):
            return True
    return False


def _evidence_source(panel: dict[str, object]) -> str:
    if _is_ops_http(panel):
        return "ops_http"
    if _uses_prometheus(panel):
        return "prometheus"
    return "grafana_builtin"


def _scope(title: str, panel: dict[str, object]) -> str:
    normalized = title.lower()
    description = str(panel.get("description") or "").strip()
    for badge, scope in (
        ("SELECTED RUN", "selected_run"),
        ("TIME RANGE", "time_range"),
        ("CURRENT", "current"),
        ("GLOBAL", "global"),
    ):
        if description.startswith(badge):
            if scope == "selected_run" and _uses_prometheus(panel):
                return "time_range"
            return scope
    if panel.get("type") in {"row", "text"}:
        return "global"
    if _is_ops_http(panel) and (
        any(
            "run_id=" in str(target.get("url") or "")
            for target in panel.get("targets") or []
            if isinstance(target, dict)
        )
        or "run" in normalized
        or "manifest" in normalized
        or "retention" in normalized
    ):
        return "selected_run"
    if _uses_prometheus(panel):
        if "current" in normalized or "fleet" in normalized:
            return "current"
        return "time_range"
    if "run" in normalized or "manifest" in normalized:
        return "selected_run"
    return "time_range"


def _empty_state_class(
    panel: dict[str, object], role: str, evidence_source: str
) -> str:
    if role in _NON_DATA_ROLES:
        return "unsupported"
    if evidence_source == "ops_http":
        return "select_run"
    if evidence_source == "grafana_builtin":
        return "unsupported"
    title = str(panel.get("title") or "").lower()
    if any(token in title for token in ("event", "total", "count", "failure", "alert")):
        return "event_empty"
    return "telemetry_missing"


def _role(title: str, panel: dict[str, object]) -> str:
    panel_type = panel.get("type")
    normalized = title.lower()
    panel_id = panel.get("id")
    if panel_type == "row":
        return "row_group"
    if panel_type == "text":
        return "navigation" if panel_id == 1000 else "guidance"
    if panel_type == "table":
        return "forensic_table" if "inspect" in normalized else "evidence_table"
    if panel_type == "timeseries":
        return "trend"
    if panel_type == "heatmap":
        return "heatmap"
    if panel_type == "state-timeline":
        return "state_timeline"
    if "freshness" in normalized or "age" in normalized:
        return "freshness"
    if "confidence" in normalized:
        return "confidence"
    if "action" in normalized:
        return "next_action"
    return "indicator"


def _state_model(role: str) -> list[str]:
    if role in {"row_group", "guidance", "navigation"}:
        return ["N/A"]
    if role in {"forensic_table", "evidence_table"}:
        return ["VALID_EMPTY", "UNKNOWN", "ERROR", "TELEMETRY_ABSENT"]
    if role in {"trend", "heatmap", "state_timeline", "alert_timeline"}:
        return ["OK", "WARN", "CRIT", "UNKNOWN", "ERROR", "VALID_EMPTY"]
    return [
        "OK",
        "WARN",
        "CRIT",
        "UNKNOWN",
        "INCOMPLETE",
        "ERROR",
        "VALID_EMPTY",
        "TELEMETRY_ABSENT",
    ]


def _fixture_cases(role: str) -> list[str]:
    if role in {"row_group", "guidance", "navigation"}:
        return ["not_applicable"]
    if role in {
        "forensic_table",
        "evidence_table",
        "trend",
        "heatmap",
        "state_timeline",
        "alert_timeline",
    }:
        return ["populated", "valid_empty", "telemetry_absent", "backend_error"]
    return ["ok", "warn", "crit", "telemetry_absent", "backend_error"]


def _required_copy(role: str) -> list[str]:
    if role == "navigation":
        return ["navigation_context"]
    if role in {"row_group", "guidance"}:
        return ["operator_guidance"]
    if role in {"next_action", "confidence", "freshness", "indicator"}:
        return ["evidence_scope", "no_data", "next_action"]
    return ["evidence_scope", "no_data"]


def _record(panel: dict[str, object]) -> dict[str, object]:
    panel_id = panel.get("id")
    title = panel.get("title")
    if not isinstance(panel_id, int) or not isinstance(title, str):
        raise ValueError("contractable panel requires integer id and string title")
    role = _role(title, panel)
    evidence_source = _evidence_source(panel)
    scope = _scope(title, panel)
    return {
        "title": title,
        "role": role,
        "tier": 4 if role in {"row_group", "guidance"} else 3,
        "scope": scope,
        "scope_class": scope,
        "evidence_source": evidence_source,
        "empty_state_class": _empty_state_class(panel, role, evidence_source),
        "state_model": _state_model(role),
        "required_copy": _required_copy(role),
        "fixture_cases": _fixture_cases(role),
        "render_profiles": _RENDER_PROFILES,
    }


def _load_contract(path: Path) -> dict[str, object]:
    from scripts.engineering.common.repo_paths import REPO_ROOT, resolve_output_path

    safe_path = resolve_output_path(path, root=REPO_ROOT)
    payload = yaml.safe_load(
        safe_path.read_text(encoding="utf-8")  # NOSONAR -- confined above
    )
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: expected YAML mapping")
    return payload


def _previous_panel_contracts(
    *, uid: str, existing_dashboards: dict[object, object]
) -> dict[object, object]:
    previous_dashboard = existing_dashboards.get(uid, {})
    previous_panels = (
        previous_dashboard.get("panels", {})
        if isinstance(previous_dashboard, dict)
        else {}
    )
    if not isinstance(previous_panels, dict):
        raise ValueError(f"panel-content-contract.yaml:{uid}: panels must be a mapping")
    return previous_panels


def _merge_panel_contract(
    *, generated: dict[str, object], previous: object
) -> dict[str, object]:
    if not isinstance(previous, dict):
        return generated
    if (
        generated["role"] in _NON_DATA_ROLES
        and generated["evidence_source"] == "grafana_builtin"
        and previous.get("role") not in _NON_DATA_ROLES
    ):
        # A data panel replaced by an operator handoff must not retain the
        # old panel's data role, evidence fixtures, or empty-state contract.
        return generated
    merged = {**generated, **previous}
    merged["title"] = generated["title"]
    merged["evidence_source"] = generated["evidence_source"]
    merged["state_model"] = list(
        dict.fromkeys(
            [*generated.get("state_model", []), *previous.get("state_model", [])]
        )
    )
    if (
        previous.get("evidence_source")
        and previous["evidence_source"] != generated["evidence_source"]
    ):
        # A data-source migration changes the semantic scope and empty states.
        for key in ("scope", "scope_class", "empty_state_class"):
            merged[key] = generated[key]
    role = str(merged.get("role") or generated["role"])
    # Query/copy scope wins over obsolete portfolio overrides.
    merged["scope"] = generated["scope"]
    if (
        merged["evidence_source"] == "prometheus"
        and merged.get("scope") == "selected_run"
        and role not in _NON_DATA_ROLES
    ):
        generated_scope = str(generated["scope"])
        merged["scope"] = (
            generated_scope if generated_scope != "selected_run" else "time_range"
        )
    merged["scope_class"] = merged.get("scope", generated["scope"])
    if merged.get("empty_state_class") not in _ALLOWED_EMPTY_STATE_CLASSES:
        merged["empty_state_class"] = generated["empty_state_class"]
    elif role in _NON_DATA_ROLES:
        merged["empty_state_class"] = "unsupported"
    return merged


def _resolved_evidence_source(panel, panels_by_id, seen=frozenset()):
    """Follow Dashboard datasource reuse to its real source; reject broken chains."""
    datasource = panel.get("datasource", {})
    if not isinstance(datasource, dict) or datasource.get("uid") != "-- Dashboard --":
        return _evidence_source(panel)
    panel_id = panel.get("id")
    if panel_id in seen:
        raise ValueError("dashboard datasource cycle")
    sources = set()
    for target in panel.get("targets", []):
        source = panels_by_id.get(target.get("panelId"))
        if source is None:
            raise ValueError("dashboard datasource source missing")
        sources.add(_resolved_evidence_source(source, panels_by_id, seen | {panel_id}))
    if len(sources) != 1:
        raise ValueError("dashboard datasource must have one evidence source")
    return sources.pop()


def _dashboard_panel_contracts(
    *,
    payload: dict[str, object],
    uid: str,
    existing_dashboards: dict[object, object],
    service: bool = False,
) -> dict[str, object]:
    previous_panels = _previous_panel_contracts(
        uid=uid, existing_dashboards=existing_dashboards
    )
    panels: dict[str, object] = {}
    panels_by_id = {panel.get("id"): panel for panel in _iter_panels(payload)}
    for panel in _iter_panels(payload):
        panel_id = panel.get("id")
        if not isinstance(panel_id, int):
            continue
        generated = _record(panel)
        if generated["scope"] == "selected_run":
            generated["evidence_source"] = _resolved_evidence_source(
                panel, panels_by_id
            )
        generated["empty_state_class"] = _empty_state_class(
            panel, generated["role"], generated["evidence_source"]
        )
        record = _merge_panel_contract(
            generated=generated, previous=previous_panels.get(str(panel_id))
        )
        if service:
            record["service_observation"] = service_observation(panel)
            if record["evidence_source"] == "prometheus":
                record["empty_state_class"] = "telemetry_missing"
        panels[str(panel_id)] = record
    return dict(sorted(panels.items(), key=lambda item: int(item[0])))


def _full_contract(existing: dict[str, object]) -> dict[str, object]:
    existing_dashboards = existing.get("dashboards", {})
    if not isinstance(existing_dashboards, dict):
        raise ValueError("panel-content-contract.yaml: dashboards must be a mapping")
    dashboards: dict[str, object] = {}
    service_paths = set(provisioned_service_paths(DASHBOARD_DIR))
    for dashboard_path in sorted(DASHBOARD_DIR.glob("*.json")) + sorted(service_paths):
        payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"{dashboard_path}: expected JSON object")
        uid = payload.get("uid")
        if not isinstance(uid, str) or not uid:
            raise ValueError(f"{dashboard_path}: missing dashboard uid")
        dashboards[uid] = {
            "panels": _dashboard_panel_contracts(
                payload=payload,
                uid=uid,
                existing_dashboards=existing_dashboards,
                service=dashboard_path in service_paths,
            )
        }
    return {
        "schema_version": 2,
        "coverage_policy": "all_shipped_panels",
        "allowed_roles": _ALLOWED_ROLES,
        "allowed_scopes": _ALLOWED_SCOPES,
        "allowed_evidence_sources": _ALLOWED_EVIDENCE_SOURCES,
        "allowed_states": _ALLOWED_STATES,
        "allowed_empty_state_classes": _ALLOWED_EMPTY_STATE_CLASSES,
        "dashboards": dashboards,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, default=CONTRACT_PATH)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    from scripts.engineering.common.repo_paths import REPO_ROOT, resolve_output_path

    contract_path = resolve_output_path(args.contract, root=REPO_ROOT)
    existing = _load_contract(contract_path)
    generated = _full_contract(existing)
    rendered = yaml.safe_dump(
        generated, allow_unicode=True, sort_keys=False, width=1000
    )
    if args.check:
        current = contract_path.read_text(encoding="utf-8")
        if current != rendered:
            print(f"dashboard content contract is stale: {contract_path}")
            return 1
        print("dashboard content contract is current")
        return 0
    contract_path.write_text(rendered, encoding="utf-8")
    print(f"wrote full semantic contract -> {contract_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
