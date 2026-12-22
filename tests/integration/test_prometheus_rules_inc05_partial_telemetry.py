"""INC-05: Monitor Replay/Ledger keep positive signals under partial telemetry."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "grafana" / "dashboards" / "bioetl-incident-v1.json"
ADAPTIVE = ROOT / "grafana" / "dashboards-adaptive" / "bioetl-incident-v1.json"
RULES = (
    ROOT / "grafana" / "prometheus-rules" / "bioetl_control_plane_current_status.yml"
)
PROM_TEST = (
    ROOT / "grafana" / "prometheus-rules" / "tests" / "inc05_partial_telemetry.test.yml"
)

_PANEL_EXPR = {
    891: (
        '(max(bioetl_cpr{pipeline=~"$pipeline",run_type=~"$run_type"})>0)'
        "or "
        'max(bioetl_cpr{pipeline=~"$pipeline",run_type=~"$run_type"})'
        "and on()"
        '(max(bioetl_cpt{pipeline=~"$pipeline",run_type=~"$run_type"})==0)'
    ),
    893: (
        '(max(bioetl_cpl{pipeline=~"$pipeline",run_type=~"$run_type"})>0)'
        "or "
        'max(bioetl_cpl{pipeline=~"$pipeline",run_type=~"$run_type"})'
        "and on()"
        '(max(bioetl_cpt{pipeline=~"$pipeline",run_type=~"$run_type"})==0)'
    ),
}
_LEGACY_FILTER_BEFORE_MAX = re.compile(
    r"and on\(pipeline,run_type\) \(bioetl_control_plane_telemetry_missing_5m == 0\)"
)


def _walk(panels: list[dict[str, Any]] | None) -> Iterator[dict[str, Any]]:
    for panel in panels or []:
        yield panel
        nested = panel.get("panels")
        if isinstance(nested, list):
            yield from _walk(nested)


def _panel_expr(dashboard: dict[str, Any], panel_id: int) -> str:
    for panel in _walk(dashboard.get("panels")):
        if panel.get("id") != panel_id:
            continue
        targets = panel.get("targets") or []
        if targets and isinstance(targets[0], dict) and targets[0].get("expr"):
            return str(targets[0]["expr"])
        options = panel.get("options") or {}
        current = options.get("currentView") or {}
        queries = current.get("queries") or []
        if queries and isinstance(queries[0], dict) and queries[0].get("expr"):
            return str(queries[0]["expr"])
        raise AssertionError(f"panel {panel_id} has no PromQL expr")
    raise AssertionError(f"panel {panel_id} missing")


def _record_map() -> dict[str, str]:
    payload = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for group in payload.get("groups") or []:
        for rule in group.get("rules") or []:
            name = rule.get("record")
            if isinstance(name, str) and "expr" in rule:
                out[name] = str(rule["expr"]).strip()
    return out


def test_inc05_recording_aliases_exist() -> None:
    records = _record_map()
    assert records["bioetl_cpr"] == "clamp_max(bioetl_replay_safety_blockers_15m, 2)"
    assert records["bioetl_cpl"] == "clamp_max(bioetl_manifest_ledger_failures_15m, 2)"
    coverage = records["bioetl_cpt"]
    assert "bioetl_control_plane_telemetry_missing_5m" in coverage
    for counter in (
        "bioetl_control_plane_manifest_writes_total",
        "bioetl_control_plane_ledger_appends_total",
        "bioetl_replay_duplicate_overwrite_risk_total",
    ):
        assert f"count_over_time({counter}" in coverage
    assert ">= 2" in coverage
    assert 'risk_type=~"duplicate|overwrite"' in coverage
    assert "bioetl_control_plane_run_type_universe" in coverage


@pytest.mark.parametrize("panel_id", [891, 893])
@pytest.mark.parametrize(
    "path,model",
    [
        (NATIVE, "native-bioetl-incident-v1"),
        (ADAPTIVE, "adaptive-bioetl-incident-v1"),
    ],
)
def test_incident_891_893_use_display_priority(
    path: Path, model: str, panel_id: int
) -> None:
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    expr = _panel_expr(dashboard, panel_id)
    assert expr == _PANEL_EXPR[panel_id], f"{model}#{panel_id}"
    assert len(expr) <= 200, f"{model}#{panel_id} exceeds first-screen expr budget"
    assert 'pipeline=~"$pipeline"' in expr
    assert _LEGACY_FILTER_BEFORE_MAX.search(expr) is None
    assert "INC-05" in (
        next(p for p in _walk(dashboard.get("panels")) if p.get("id") == panel_id).get(
            "description"
        )
        or ""
    )


def test_inc05_promtool_fixture_covers_acceptance_cases() -> None:
    text = PROM_TEST.read_text(encoding="utf-8")
    required = (
        "inc05-replay-A-covered-zero-is-ok",
        "inc05-replay-B-positive-under-incomplete-coverage",
        "inc05-replay-All-A-plus-B-keeps-positive-not-false-ok",
        "inc05-replay-partial-zeros-are-unknown-not-ok",
        "inc05-replay-all-absent-is-unknown",
        "inc05-replay-positive-with-full-coverage",
        "inc05-ledger-All-A-plus-B-keeps-positive-not-false-ok",
    )
    for name in required:
        assert name in text
    assert "Legacy filter-before-max" in text
