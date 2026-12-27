"""Regression coverage for the state-follow-up migration and data loss risks."""

import copy
import json

import pytest

from scripts.ops.observability.grafana._dashboard_state_followup import (
    DASH,
    _ensure_stage_panel,
    apply_dashboard,
    walk,
)

pytestmark = pytest.mark.unit


def test_followup_is_idempotent_and_preserves_unique_panel_ids():
    for path in DASH.glob("*.json"):
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        apply_dashboard(dashboard)
        once = copy.deepcopy(dashboard)
        apply_dashboard(dashboard)
        assert dashboard == once, path.name
        ids = [p["id"] for p in walk(dashboard["panels"])]
        assert len(ids) == len(set(ids))
        assert "data:text/plain" not in json.dumps(dashboard)


def test_full_evidence_tables_do_not_truncate_ranked_results():
    for filename, pairs in [
        ("bioetl-incident-v1.json", [(2010, 22010), (2005, 22005)]),
    ]:
        dashboard = json.loads((DASH / filename).read_text(encoding="utf-8"))
        apply_dashboard(dashboard)
        panels = {p["id"]: p for p in walk(dashboard["panels"])}
        for summary, full in pairs:
            assert panels[full]["targets"][0]["panelId"] == summary
            assert panels[full]["targets"][0]["withTransforms"] is False
            assert not any(t["id"] == "limit" for t in panels[full]["transformations"])
            assert panels[full]["options"]["footer"]["enablePagination"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_compact_trust_exposes_multiline_reasons_in_place(profile):
    dashboard = json.loads(
        (DASH.parent / profile / "bioetl-control-plane-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in dashboard["panels"] if p["id"] == 9418)
    wrapped = [
        o["matcher"]["options"]
        for o in panel["fieldConfig"]["overrides"]
        if any(
            p["id"] == "custom.cellOptions" and p["value"].get("wrapText")
            for p in o["properties"]
        )
    ]
    assert wrapped == []
    props = {
        item["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in item["properties"]
        }
        for item in panel["fieldConfig"]["overrides"]
    }
    assert props["reasons_text"]["custom.inspect"] is True
    assert props["reasons_text"]["custom.hidden"] is False
    assert props["reasons_text"]["displayName"] == "Reasons"
    assert not props.keys() & {"trust_reasons_action", "trust_action_note", "Action"}
    assert "viewPanel=9418" not in json.dumps(panel)
    assert "viewPanel=9418" in json.dumps(
        next(p for p in dashboard["panels"] if p["id"] == 9400)
    )
    assert "Inspect the Reasons cell" in panel["description"]
    fields = next(
        t for t in panel["transformations"] if t["id"] == "filterFieldsByName"
    )
    assert "reasons_text" in fields["options"]["include"]["names"]
    assert "trust_reasons_action" not in fields["options"]["include"]["names"]
    selector = panel["targets"][0]["root_selector"]
    assert "reasons_text ? reasons_text" in selector
    assert "reasons_count = 0 ? 'No trust issues' : 'Not assessed'" in selector
    assert "trust_status = 'SELECT RUN'" in selector
    assert "View trust reasons" not in selector
    assert not panel["fieldConfig"]["defaults"]["custom"]["cellOptions"]["wrapText"]


def test_runtime_stage_panel_uses_declared_run_selectors():
    parent = {"id": 9993, "panels": []}
    _ensure_stage_panel({9993: parent})
    panel = parent["panels"][0]
    assert panel["targets"][0]["url"] == (
        "/ops/observability/selected-run-status?pipeline=${pipeline}"
        "&run_id=${run_id}&run_type=${run_type:csv}&workflow=${workflow:csv}"
    )
