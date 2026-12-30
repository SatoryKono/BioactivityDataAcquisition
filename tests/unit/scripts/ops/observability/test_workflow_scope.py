"""Regression boundaries for selected workflow and saved-run dashboard evidence."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from scripts.ops.observability.grafana._workflow_scope import apply_workflow_scope

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[5]
_DASHBOARDS = _REPO_ROOT / "grafana" / "dashboards"


def _find_panel(panels: list[dict], panel_id: int) -> dict:
    for panel in panels:
        if panel.get("id") == panel_id:
            return panel
        nested = panel.get("panels")
        if isinstance(nested, list):
            for child in nested:
                if isinstance(child, dict) and child.get("id") == panel_id:
                    return child
    raise KeyError(panel_id)


@pytest.mark.parametrize(
    ("uid", "saved_run_panel_id"),
    [("bioetl-overview-v2", 9603), ("bioetl-incident-v1", 9451)],
)
def test_scope_is_idempotent_and_does_not_rewrite_saved_run(uid, saved_run_panel_id):
    payload = json.loads((_DASHBOARDS / f"{uid}.json").read_text(encoding="utf-8"))
    saved = deepcopy(_find_panel(payload["panels"], saved_run_panel_id))
    apply_workflow_scope(payload)
    first = deepcopy(payload)
    apply_workflow_scope(payload)
    assert payload == first
    assert _find_panel(payload["panels"], saved_run_panel_id) == saved
    if uid == "bioetl-overview-v2":
        titles = {panel.get("title") for panel in payload["panels"]}
        assert "Monitor Scope Health" not in titles
        assert "Review First Action" not in titles
        return
    card = next(p for p in payload["panels"] if p["id"] == 9401)
    expr = card["targets"][0]["expr"]
    assert 'workflow=~"$workflow"' in expr
    assert "$run_id" not in expr
    assert "bioetl_workflow_scope_priority_by_input" in expr
    assert expr.startswith("topk(1, label_replace(")
    assert "label_replace(" in expr
    assert '"Standalone"' in expr
    assert '"__standalone__"' in expr
    assert card["targets"][0]["legendFormat"] == "{{workflow}} · {{input}}"
    assert card["options"]["textMode"] == "value_and_name"
    assert "displayName" not in card["fieldConfig"]["defaults"]
    assert "viewPanel=9701" in card["fieldConfig"]["defaults"]["links"][0]["url"]
    assert (
        card["fieldConfig"]["defaults"]["mappings"][0]["options"]["3"]["text"] == "CRIT"
    )


def test_overview_does_not_keep_current_first_action():
    payload = json.loads(
        (_DASHBOARDS / "bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    assert all(panel.get("id") != 215 for panel in payload["panels"])


def test_incident_published_at_has_one_complete_override() -> None:
    """Rebuilding the evidence row must retain formatting and the missing value."""
    payload = json.loads(
        (_DASHBOARDS / "bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    from scripts.ops.observability.grafana._audit_presentation import (
        restore_native_current_presentation,
    )

    for _ in range(2):
        restore_native_current_presentation(payload)
        apply_workflow_scope(payload)
        panel = _find_panel(payload["panels"], 9701)
        published = [
            item["properties"]
            for item in panel["fieldConfig"]["overrides"]
            if item["matcher"] == {"id": "byName", "options": "Published at"}
        ]
        assert published == [
            [
                {"id": "unit", "value": "time:YYYY-MM-DD HH:mm"},
                {"id": "noValue", "value": "Not verified"},
            ]
        ]


def test_workflow_freshness_is_scoped_publication_age_not_saved_run_health():
    payload = json.loads(
        (_DASHBOARDS / "bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    row = next(p for p in payload["panels"] if p["id"] == 2100)
    panel = next(child for child in row["panels"] if child["id"] == 9701)
    assert "${workflow_evidence_freshness}" in panel["title"]
    assert "threshold 24h" in panel["title"]
    queries = {target["refId"]: target["expr"] for target in panel["targets"]}
    assert "time() - " in queries["C"]
    assert "bioetl_workflow_scope_published_seconds" in queries["C"]
    assert "> bool 86400" in queries["E"]
    assert "or on(workflow)" in queries["E"]
    assert "* 0 + 2" in queries["E"]
    assert "unless on(workflow)" in queries["E"]
    assert "or on(workflow)" in queries["C"]
    assert "* 0 / 0" in queries["C"]
    assert "* 86400" in queries["D"]
    for expr in queries.values():
        assert "$run_id" not in expr
        assert 'workflow=~"$workflow"' in expr
        assert 'pipeline=~"$trb_pipe"' in expr
        assert "$pipeline" not in expr
        assert 'run_type=~"$run_type"' in expr
    variable = next(
        v
        for v in payload["templating"]["list"]
        if v["name"] == "workflow_evidence_freshness"
    )
    assert variable["skipUrlSync"] is True
    assert variable["current"]["value"] == "Not verified"
    state_query = variable["query"]["query"]
    assert 'pipeline=~"$trb_pipe"' in state_query
    assert "$pipeline" not in state_query
    pipeline = next(v for v in payload["templating"]["list"] if v["name"] == "trb_pipe")
    assert pipeline["skipUrlSync"] is True
    assert '"$pipeline"' in pipeline["query"]["query"]
    assert "unless on(workflow)" in state_query
    assert '"STALE"' in state_query and '"Not verified"' in state_query
    assert "absent(" in state_query
    overrides = panel["fieldConfig"]["overrides"]
    freshness = next(o for o in overrides if o["matcher"]["options"] == "Freshness")
    props = {p["id"]: p["value"] for p in freshness["properties"]}
    assert props["noValue"] == "Not verified"
    assert props["mappings"][0]["options"]["1"]["text"] == "STALE"
    assert props["mappings"][0]["options"]["2"]["text"] == "Not verified"


@pytest.mark.parametrize(
    ("selection", "canonical"),
    [
        ("All", ".*"),
        ("audit", "audit"),
        ("workflow_audit", "audit"),
        ("workflow_A7_b", "A7_b"),
        ("workflow_café", "unknown"),
        ("a.b", "unknown"),
        ("a|b", "unknown"),
    ],
)
def test_incident_promql_alias_does_not_rewrite_the_handoff(
    selection: str, canonical: str
) -> None:
    from scripts.ops.observability.grafana import (
        audit_live_grafana_panels as audit_subject,
    )

    config = audit_subject._parse_args(["--pipeline", selection])
    rendered = audit_subject._substitute_dashboard_tokens(
        'pipeline=~"$trb_pipe",raw=~"(${trb_pipe}|workflow_${trb_pipe})"',
        config,
        prometheus=True,
    )
    assert (
        rendered == f'pipeline=~"{canonical}",raw=~"({canonical}|workflow_{canonical})"'
    )
    assert audit_subject._substitute_dashboard_tokens("$pipeline", config) == selection
