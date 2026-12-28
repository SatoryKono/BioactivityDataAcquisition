# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
"""Focused contract test for DASH-ACTION-001 (9963/9964)."""

from __future__ import annotations

import json
import pathlib
from urllib.parse import parse_qs, urlsplit

import yaml

import pytest

from scripts.ops.observability.grafana.action_target_routes import (
    DQ_REASON_ACTION_MAP,
    RUNTIME_BLOCKER_ACTION_MAP,
)

pytestmark = pytest.mark.integration

RULES_PATH = pathlib.Path("grafana/prometheus-rules/bioetl_observability.yml")
RUNTIME_DASH = pathlib.Path("grafana/dashboards/bioetl-incident-v1.json")
DQ_DASH = pathlib.Path("grafana/dashboards/bioetl-dq-v2.json")


def _load_dashboard(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _all_panels(panels):
    for panel in panels:
        yield panel
        yield from _all_panels(panel.get("panels", []))


def _panel(dashboard: dict, panel_id: int) -> dict:
    for panel in _all_panels(dashboard.get("panels", [])):
        if panel.get("id") == panel_id:
            return panel
    raise AssertionError(f"panel {panel_id} not found")


def _action_target_override(panel: dict) -> dict:
    for ov in panel.get("fieldConfig", {}).get("overrides", []) or []:
        if ov.get("matcher", {}).get("options") == "action_target":
            props = {p["id"]: p["value"] for p in ov.get("properties", []) or []}
            return props
    raise AssertionError("action_target override missing")


def _recording_targets_for(record: str) -> set[str]:
    payload = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    targets: set[str] = set()
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            if rule.get("record") == record:
                labels = rule.get("labels", {}) or {}
                tgt = labels.get("action_target")
                if tgt:
                    targets.add(str(tgt))
    return targets


def test_runtime_blocker_action_target_is_allowlisted_and_complete() -> None:
    expected = _recording_targets_for("bioetl_runtime_current_blocker_reason")
    assert expected == {"runtime", "control_plane", "data_quality", "workflow"}
    dashboard = _load_dashboard(RUNTIME_DASH)
    panel = _panel(dashboard, 9101)
    props = _action_target_override(panel)
    mappings = props.get("mappings", [])
    assert isinstance(mappings, list)
    value_opts = {}
    for m in mappings:
        if m.get("type") == "value":
            value_opts = m.get("options", {}) or {}
    assert set(value_opts.keys()) >= expected
    assert any(
        m.get("type") == "special" and m.get("options", {}).get("match") == "null"
        for m in mappings
    )
    assert any(
        m.get("type") == "special" and m.get("options", {}).get("match") == "nan"
        for m in mappings
    )
    # Inheriting other links turns the keyboard-accessible Action into a menu.
    assert not panel["fieldConfig"]["defaults"].get("links")
    severity = next(
        rule
        for rule in panel["fieldConfig"]["overrides"]
        if rule["matcher"] == {"id": "byName", "options": "severity"}
    )
    (menu,) = [p["value"] for p in severity["properties"] if p["id"] == "links"]
    assert len(menu) == 4
    assert {link["title"] for link in menu} == {
        "Open Incident Workspace",
        "Open Replay Readiness",
        "Open Data Quality",
        "Open Run Explorer",
    }
    links = props.get("links", [])
    assert len(links) == 1
    assert "${__data.fields.action_dashboard_uid}" in links[0]["url"]
    assert "${__data.fields.action_scope}" in links[0]["url"]
    assert "from=${__from}&to=${__to}" in links[0]["url"]
    assert '"action_scope"' in RULES_PATH.read_text(encoding="utf-8")
    assert props.get("custom.width", 0) <= 90
    assert set(RUNTIME_BLOCKER_ACTION_MAP.keys()) == expected


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize("target", sorted(RUNTIME_BLOCKER_ACTION_MAP))
def test_runtime_blocker_row_owns_single_pipeline_and_resets_run(profile, target):
    """A row selects one pipeline even when the source dashboard selects many."""
    path = pathlib.Path("grafana") / profile / RUNTIME_DASH.name
    panel = _panel(_load_dashboard(path), 9101)
    url = _action_target_override(panel)["links"][0]["url"]
    uid = RUNTIME_BLOCKER_ACTION_MAP[target]["uid"]
    assert uid
    scope = "var-pipeline=chembl_assay"
    if target == "data_quality":
        scope += "&var-stage=$__all"
    for key, value in {
        "${__data.fields.action_dashboard_uid}": uid,
        "${__data.fields.action_scope}": scope,
        "${__data.fields.pipeline:percentencode}": "chembl_assay",
        "${__from}": "1797872945000",
        "${__to}": "1797876545000",
    }.items():
        url = url.replace(key, value)
    parts = urlsplit(url)
    assert parts.path == f"/d/{uid}/"
    expected = {
        "var-workflow": ["$__all"],
        "var-pipeline": ["chembl_assay"],
        "var-run_type": ["$__all"],
        "var-run_id": ["-"],
        "from": ["1797872945000"],
        "to": ["1797876545000"],
    }
    if target == "data_quality":
        expected["var-stage"] = ["$__all"]
    assert parse_qs(parts.query, keep_blank_values=True) == expected


def test_dq_reason_action_target_is_allowlisted_and_complete() -> None:
    assert set(DQ_REASON_ACTION_MAP.keys()) == {
        "data_quality",
        "verify_dq_reason_rules",
    }
    assert DQ_REASON_ACTION_MAP["data_quality"]["uid"] == "bioetl-dq-v2"
    assert DQ_REASON_ACTION_MAP["verify_dq_reason_rules"]["kind"] == "runbook"
    # CURRENT reason cards are no longer part of the saved-run DQ dashboard.
    dashboard = _load_dashboard(DQ_DASH)
    assert all(p.get("id") != 9102 for p in _all_panels(dashboard["panels"]))


def test_unknown_action_target_is_fail_closed() -> None:
    from scripts.ops.observability.grafana.action_target_routes import (
        dashboard_uid_for_target,
    )

    assert dashboard_uid_for_target("future_runtime_target_xyz") is None
    assert dashboard_uid_for_target("verify_dq_reason_rules") is None

    for path in (RUNTIME_DASH,):
        dash = _load_dashboard(path)
        pid = 9101
        panel = _panel(dash, pid)
        props = _action_target_override(panel)
        mappings = props.get("mappings", [])
        unknown_texts = set()
        for m in mappings:
            if m.get("type") == "special":
                unknown_texts.add(
                    str(m.get("options", {}).get("result", {}).get("text", ""))
                )
        assert "UNKNOWN" in unknown_texts


def test_recorded_action_scope_is_destination_specific() -> None:
    """Route metadata must preserve values and never pass foreign selectors."""
    payload = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    records = {
        "bioetl_l0_next_action_route",
        "bioetl_runtime_current_blocker_reason",
        "bioetl_dq_current_reason",
    }
    checked = set()
    for group in payload["groups"]:
        for rule in group["rules"]:
            uid = rule.get("labels", {}).get("action_dashboard_uid")
            if rule.get("record") not in records or not uid:
                continue
            expected = "var-pipeline=$1"
            if uid in {"bioetl-dq-v2"}:
                expected += "&var-stage=$$__all"
            elif rule.get("labels", {}).get("action_target") == "provider":
                assert uid == "bioetl-overview-v2"
                expected += "&viewPanel=9480"
            expr = rule["expr"]
            assert expr.startswith("label_replace((")
            assert expr.endswith(
                f'), "action_scope", "{expected}", "pipeline", "([A-Za-z0-9_]+)")'
            )
            checked.add(rule["record"])
    assert checked == records
