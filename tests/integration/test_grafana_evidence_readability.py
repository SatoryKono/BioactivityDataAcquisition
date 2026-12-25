"""Regression coverage for visual follow-ups #10614 through #10624."""

from copy import deepcopy
import json
import re
from pathlib import Path

from tests.integration._dashboard_layout_budgets import ROOT_PANEL_GEOMETRY

import pytest

from scripts.ops.observability.grafana._evidence_readability import (
    apply_evidence_readability,
)

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def _panels(items):
    for panel in items:
        yield panel
        yield from _panels(panel.get("panels", []))


@pytest.mark.parametrize(
    "path", sorted((ROOT / "grafana/dashboards").glob("*.json")), ids=lambda p: p.stem
)
def test_readability_pass_is_idempotent_and_preserves_metric_evidence(path):
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    before = {
        p["id"]: [t["expr"] for t in p.get("targets", []) if "expr" in t]
        for p in _panels(dashboard["panels"])
    }
    apply_evidence_readability(dashboard)
    once = deepcopy(dashboard)
    apply_evidence_readability(dashboard)
    assert dashboard == once
    after = {
        p["id"]: [t["expr"] for t in p.get("targets", []) if "expr" in t]
        for p in _panels(dashboard["panels"])
    }
    assert before == after, "Layout must not remove panels or alter PromQL evidence"


def test_overview_paired_tables_have_fixed_rows_and_inspectable_reasons():
    dashboard = json.loads(
        (ROOT / "grafana/dashboards/bioetl-overview-v2.json").read_text(
            encoding="utf-8"
        )
    )
    panels = {p["id"]: p for p in _panels(dashboard["panels"])}
    summary, domains = panels[9603], panels[9002]
    context = panels[99]["gridPos"]
    overview_geometry = ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"]
    assert context == overview_geometry[99]
    assert domains["gridPos"] == overview_geometry[9002]
    assert domains["gridPos"]["y"] == context["y"]
    assert summary["gridPos"]["y"] < domains["gridPos"]["y"]
    assert context["w"] + domains["gridPos"]["w"] == 24
    assert summary["gridPos"] == overview_geometry[9603]
    assert domains["gridPos"]["h"] == 9
    assert (
        domains["gridPos"]["y"] + domains["gridPos"]["h"]
        == (panels[9300]["gridPos"]["y"])
    )
    assert 9301 not in panels
    assert summary["options"]["footer"]["enablePagination"] is False
    assert domains["options"]["footer"]["enablePagination"] is False
    assert domains["options"]["enablePagination"] is False
    assert summary["options"]["cellHeight"] == "sm"
    assert summary["options"]["showHeader"] is False
    assert domains["options"]["cellHeight"] == "sm"
    for panel in (summary, domains):
        custom = panel["fieldConfig"]["defaults"]["custom"]
        assert custom["inspect"] is True
        assert custom["wrapText"] is False
        assert custom["cellOptions"]["wrapText"] is False
        for rule in panel["fieldConfig"]["overrides"]:
            name = rule["matcher"]["options"]
            wrap = panel is summary and name in {"Reason", "Run status"}
            for prop in rule["properties"]:
                if prop["id"] == "custom.wrapText":
                    assert prop["value"] is wrap
                if prop["id"] == "custom.cellOptions":
                    assert prop["value"]["wrapText"] is wrap
    hidden = {
        rule["matcher"]["options"]
        for rule in summary["fieldConfig"]["overrides"]
        if any(
            prop["id"] == "custom.hidden" and prop["value"] is True
            for prop in rule["properties"]
        )
    }
    assert {
        "Processing",
        "Parent workflow",
        "Trust",
        "Overall verdict",
        "Reason",
    } <= hidden
    card = next(
        rule
        for rule in summary["fieldConfig"]["overrides"]
        if rule["matcher"]["options"] == "Run status"
    )
    card_props = {prop["id"]: prop["value"] for prop in card["properties"]}
    assert card_props["custom.hidden"] is False
    assert card_props["custom.inspect"] is True
    assert card_props["custom.cellOptions"] == {"type": "markdown", "wrapText": True}
    assert "custom.width" not in card_props
    trust = next(
        o
        for o in summary["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Trust"
    )
    assert {p["id"]: p["value"] for p in trust["properties"]}["displayName"] == "Trust"


def test_overview_paginates_tracks_without_limiting_evidence():
    dashboard = json.loads(
        (ROOT / "grafana/dashboards/bioetl-incident-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panels = {p["id"]: p for p in _panels(dashboard["panels"])}
    # The unbounded workflow evidence table paginates without discarding rows.
    panel = panels[9701]
    assert panel["options"]["footer"]["enablePagination"] is True
    assert not any(t.get("id") == "limit" for t in panel.get("transformations", []))
    assert panel["fieldConfig"]["defaults"]["custom"]["inspect"] is True


@pytest.mark.parametrize(
    "uid", ["bioetl-overview-v2", "bioetl-dq-v2", "bioetl-incident-v1"]
)
def test_summary_uses_aggregate_verdict_and_explains_missing_archive(uid):
    dashboard = json.loads(
        (ROOT / f"grafana/dashboards/{uid}.json").read_text(encoding="utf-8")
    )
    panels = {p["id"]: p for p in _panels(dashboard["panels"])}
    summary = next(
        p
        for p in panels.values()
        if p.get("title")
        == {
            "bioetl-overview-v2": "Review Selected Run Status",
            "bioetl-dq-v2": "Review Selected Run Quality",
            "bioetl-incident-v1": "Review Selected Run Verdict",
        }[uid]
    )
    target = summary["targets"][0]
    if uid == "bioetl-overview-v2":
        assert target == {
            "panelId": 9002,
            "refId": "A",
            "withTransforms": False,
            "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        }
        target = panels[9002]["targets"][0]
        assert "status_display" in target["root_selector"]
        assert "SOURCE TIMEOUT" in target["root_selector"]
        assert "run_verdict" in target["root_selector"]
    assert "/selected-run-status?" in target["url"]
    root = target.get("uql") or target["root_selector"]
    assert "presentation_summary[0]" in root
    assert "presentation_trust[0]" in root
    assert "reasons_display" in root
    trust_fallback = (
        "$r ? $r"
        if uid == "bioetl-overview-v2"
        else "presentation_trust[0].reasons_display ?"
    )
    assert root.index("$count($issues) > 0") < root.index(trust_fallback)
    # Overall != OK must not prefer Trust OK reasons (e.g. Archive verified).
    # SELECT RUN / NO RUNS are selection states: excluded from $issues;
    # Trust fallback allowed. Treat CR/review text as untrusted for this label.
    no_runs = "NO RUNS"
    assert "$count($issues) > 0 ?" in root
    assert "verdict != 'SELECT RUN'" in root
    assert f"verdict != '{no_runs}'" in root
    assert "$r ? $r : ($count($issues)" not in root
    assert (
        "presentation_trust[0].reasons_display ? "
        "presentation_trust[0].reasons_display : "
        "($issues :="
    ) not in root
    views = (summary, panels[9002]) if uid == "bioetl-overview-v2" else (summary,)
    for panel in views:
        fields = next(
            t["options"]["include"]["names"]
            for t in panel["transformations"]
            if t["id"] == "filterFieldsByName"
        )
        if panel is summary and uid == "bioetl-overview-v2":
            assert {
                "execution_state",
                "saved_trust",
                "run_reason_brief",
                "run_parent_workflow",
                "run_verdict",
                "run_status_card",
            }.issubset(fields)
        elif panel is not summary and uid == "bioetl-overview-v2":
            assert "status_display" in fields
            assert "domain_reason_brief" in fields
        else:
            # F-03 keeps source failure states distinct on the saved run verdict.
            assert "status_display" in fields
            if uid == "bioetl-dq-v2":
                assert {"dq_status_display", "dq_reason_display"} <= set(fields)
        if not (panel is summary and uid == "bioetl-overview-v2") and not (
            panel is not summary and uid == "bioetl-overview-v2"
        ):
            assert "reason_display" in fields
        assert "evidence_completeness" not in fields
        reason_column = "Run reason" if uid == "bioetl-dq-v2" else "Reason"
        reason = next(
            o
            for o in panel["fieldConfig"]["overrides"]
            if o["matcher"]["options"] == reason_column
        )
        props = {p["id"]: p["value"] for p in reason["properties"]}
        if uid == "bioetl-overview-v2":
            assert props["custom.cellOptions"]["wrapText"] is (panel is summary)
            assert props["custom.inspect"] is True
            assert panel["options"]["cellHeight"] == "sm"
            assert panel["options"]["footer"]["enablePagination"] is False
        else:
            assert props["custom.cellOptions"]["wrapText"] is (
                uid == "bioetl-incident-v1"
            )
        if uid == "bioetl-dq-v2":
            assert props["custom.wrapText"] is False
            assert props["custom.inspect"] is True
            assert props["mappings"][0]["options"][
                "Provider: run_preflight_provider_observation"
            ] == {"text": "Provider preflight check"}
        assert (
            props["mappings"][0]["options"]["Archive missing"]["text"]
            == "No verified archive"
        )


def test_provider_first_window_preserves_full_fleet_with_pagination():
    dashboard = json.loads(
        (ROOT / "grafana/dashboards/bioetl-overview-v2.json").read_text(
            encoding="utf-8"
        )
    )
    panels = {p["id"]: p for p in _panels(dashboard["panels"])}
    provider = panels[9480]
    assert provider["gridPos"]["y"] >= 18
    assert provider["options"]["footer"]["enablePagination"] is True
    assert not any(t.get("id") == "limit" for t in provider["transformations"])
    # Phase 2.5: provider evidence reuses donor 9002 via Dashboard DS.
    assert provider["targets"][0].get("panelId") == 9002
    donor = panels[9002]["targets"][0]
    assert "pipeline=${pipeline}&run_id=${run_id}" in donor["url"]
    assert "require_exact_run=1" in donor["url"]
    assert all("expr" not in t for t in provider["targets"])
    assert "not live fleet health" in panels[9481]["description"]


def test_run_cell_inspection_and_links_use_full_identity():
    dashboard = json.loads(
        (ROOT / "grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in _panels(dashboard["panels"]) if p["id"] == 3010)
    fields = next(
        t["options"]["include"]["names"]
        for t in panel["transformations"]
        if t["id"] == "filterFieldsByName"
    )
    assert "run_id" in fields and "run_label" in fields
    rules = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    links = rules["Run ID"]["links"]
    assert len(links) == 6
    menu_by_title = {link["title"]: link for link in links}
    for name, title in (
        ("Workflow", "Workflow passport"),
        ("Provider", "Provider Evidence"),
        ("Saved Evidence", "Saved Evidence"),
        ("Data Quality", "Open Data Quality"),
    ):
        assert rules[name]["custom.hidden"] is True
        assert rules[name]["links"] == []
        assert title in menu_by_title
    assert "var-run_id=${__data.fields.run_id:percentencode}" in links[0]["url"]
    assert links[1]["url"] == "${__data.fields.report_url:raw}"
    assert rules["Run ID"]["custom.inspect"] is True
    assert rules["Run ID"]["custom.wrapText"] is True
    assert rules["Run ID"]["custom.width"] == 180
    # The original identity/report actions must not invent a tooltip field.
    # Handoff actions retain their source metadata when copied into the menu.
    assert all("tooltip" not in link for link in links[:2])
    assert rules["Run ID"]["custom.tooltip.field"] == "run_id"
    for field in ("Overview", "Replay Readiness"):
        assert all(
            "var-run_id=${__data.fields.run_id:percentencode}" in link["url"]
            for link in rules[field]["links"]
        )
    for title in ("Saved Evidence", "Open Data Quality"):
        assert (
            "var-run_id=${__data.fields.run_id:percentencode}"
            in menu_by_title[title]["url"]
        )
    assert "viewPanel=9418" in menu_by_title["Saved Evidence"]["url"]


@pytest.mark.parametrize("stage", ["bronze", "silver", "gold", "quarantined"])
def test_stage_colors_match_bare_and_pipeline_qualified_names(stage):
    """Grafana stringToJsRegex anchors delimiter-free patterns on both ends."""
    from scripts.ops.observability.grafana._evidence_readability import _stage_colors

    panel = {"fieldConfig": {"overrides": []}}
    _stage_colors(panel)
    colors = []
    for name in (stage, f"chembl_molecule / {stage}"):
        matched = [
            rule
            for rule in panel["fieldConfig"]["overrides"]
            if re.fullmatch(rule["matcher"]["options"], name)
        ]
        assert len(matched) == 1
        colors.append(matched[0]["properties"])
    assert colors[0] == colors[1]
    assert not any(
        re.fullmatch(rule["matcher"]["options"], "bronze_partitioned / passed")
        for rule in panel["fieldConfig"]["overrides"]
    )
