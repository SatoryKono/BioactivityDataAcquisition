"""Regression guards for request duplication and categorical status priority."""

import json
from pathlib import Path

import pytest

from scripts.ops.observability.grafana._gr_db_corrections import apply_corrections
from tests.integration._grafana_test_support import get_dashboard_panels

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def _dashboard(uid, folder="dashboards"):
    return json.loads(
        (ROOT / "grafana" / folder / f"{uid}.json").read_text(encoding="utf-8")
    )


def test_retention_does_not_repeat_hash_verification_for_header():
    dashboard = _dashboard("bioetl-control-plane-v1")
    apply_corrections(dashboard)
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9416)
    assert [target["refId"] for target in panel["targets"]] == ["A"]
    assert panel["targets"][0]["root_selector"] == "rows"
    assert "error_as_row=1" in panel["targets"][0]["url"]
    assert not any(
        t.get("options", {}).get("configRefId") == "B" for t in panel["transformations"]
    )


def test_retention_unavailable_mappings_use_theme_text_color():
    dashboard = _dashboard("bioetl-control-plane-v1")
    apply_corrections(dashboard)
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9416)
    for field in ("reason", "Reason"):
        override = next(
            item
            for item in panel["fieldConfig"]["overrides"]
            if item["matcher"].get("options") == field
        )
        mappings = next(
            prop["value"] for prop in override["properties"] if prop["id"] == "mappings"
        )
        unavailable = next(
            item["options"] for item in mappings if item["type"] == "value"
        )
        assert unavailable["retention_plan_read_error"]["color"] == "text"
        assert unavailable["checkpoint_scope_manifest_parse_error"]["color"] == "text"


@pytest.mark.parametrize("folder", ["dashboards", "dashboards-adaptive"])
def test_provider_status_uses_filtered_vectors_in_severity_order(folder):
    """Saved provider check stays categorical and never fabricates a healthy fleet."""
    dashboard = _dashboard("bioetl-overview-v2", folder)
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == 9481
    )
    assert all("expr" not in target for target in panel["targets"])
    defaults = panel["fieldConfig"]["defaults"]
    assert defaults["noValue"] == "No result · inspect source panel 9002"
    threshold_colors = [step.get("color") for step in defaults["thresholds"]["steps"]]
    assert "green" not in threshold_colors
    assert threshold_colors[0] in {"text", "gray"}
    value_maps = next(
        m["options"] for m in defaults["mappings"] if m.get("type") == "value"
    )
    assert value_maps["QUERY ERROR"]["color"] == "red"
    description = panel["description"]
    assert "not live fleet health" in description
    assert "SOURCE ERROR" in description or "SOURCE TIMEOUT" in description
    assert description.count("VALID EMPTY") == 1
    assert "VALID EMPTY means an empty successful response" in description
    assert "Missing evidence stays UNKNOWN" in description
    assert "SELECT RUN" in description
    # Workspace v5: accessible 1-row table replaces canvas while preserving the
    # saved categorical result and probe reason/time note.
    assert panel["type"] == "table"
    organize = next(
        t for t in panel.get("transformations") or [] if t.get("id") == "organize"
    )
    assert organize["options"]["renameByName"] == {
        "check_result_display": "Verdict",
        "provider_check_scope": "Scope",
        "provider_check_note": "Note",
    }
    assert any(
        t.get("id") == "filterFieldsByName"
        and t.get("options", {}).get("include", {}).get("names")
        == ["check_result_display", "provider_check_note", "provider_check_scope"]
        for t in panel.get("transformations") or []
    )
    assert "first provider returned" in description
    assert any(
        transform["id"] == "limit" and transform["options"]["limitField"] == 1
        for transform in panel["transformations"]
    )
    assert "viewPanel=9480" in panel["links"][0]["url"]
    assert "NOT PROBED" in json.dumps(
        panel["fieldConfig"]["defaults"]["mappings"], ensure_ascii=False
    )
    blob = json.dumps(panel)
    assert "vector(0)" not in blob
    assert not (ROOT / "grafana/dashboards/bioetl-provider-health-v2.json").exists()
