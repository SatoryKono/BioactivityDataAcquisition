"""Regression contracts for selector serialization and actionable row fields."""

import json
from pathlib import Path
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.ops.observability.grafana.dashboard_context_links import build_handoff_url

pytestmark = pytest.mark.integration


def panels(payload):
    for panel in payload.get("panels", []):
        yield panel
        yield from panels(panel)


@pytest.mark.parametrize(
    "path",
    sorted(Path("grafana/dashboards").glob("*.json"))
    + sorted(Path("grafana/dashboards-adaptive").glob("bioetl-*.json")),
)
def test_navigation_changes_scope_only_on_global_return_to_catalog(path: Path) -> None:
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    nav = next(p for p in panels(dashboard) if p["id"] == 1000)
    content = unescape(nav["options"]["content"])
    for link in nav["links"]:
        url = link["url"]
        assert "${__url_time_range}" in url
        assert url in content
        assert link["includeVars"] is False
        if link["title"] != "1. Run Explorer":
            for selector in ("workflow", "pipeline", "run_type", "run_id"):
                assert f"${{{selector}:queryparam}}" in url
            assert "Preserves selected scope and time range." in link["tooltip"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_run_explorer_has_explicit_header_reset(profile: str) -> None:
    """R1-19 / #14109: «Reset filters» is the in-panel link, not Grafana chrome."""
    path = Path("grafana") / profile / "bioetl-run-explorer-v1.json"
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    header = next(p for p in panels(dashboard) if p["id"] == 1)
    catalog = next(p for p in panels(dashboard) if p["id"] == 3010)
    assert header["type"] == "text"
    assert header["options"]["mode"] == "html"
    assert header["options"]["bioetlDisplayTitle"] == "Understand Run Scope"
    # Scope banner shares the header band with navigation, above the catalog.
    assert header["gridPos"]["y"] == 0
    assert header["gridPos"]["x"] == 14
    assert catalog["gridPos"]["y"] == header["gridPos"]["y"] + header["gridPos"]["h"]
    html = unescape(header["options"]["content"])
    assert "Reset filters" in html
    assert "<a href=" in html and "</a>" in html
    assert "<strong>Reset filters</strong>" in html
    # Instruction must not point at a missing chrome control: the link *is* the UI.
    assert not any(
        link.get("title") == "Reset filters" for link in dashboard.get("links", [])
    )
    url = html.split('href="', maxsplit=1)[1].split('"', maxsplit=1)[0]
    assert url.startswith("/d/bioetl-run-explorer-v1/")
    query = parse_qs(urlsplit(url).query, keep_blank_values=True)
    for selector in ("workflow", "pipeline", "run_type"):
        assert query[f"var-{selector}"] == [".*"]
    assert query["var-run_id"] == ["-"]
    assert query["var-lookup_run_id"] == [""]
    assert "${__url_time_range}" in url
    assert "Run ID / Details for evidence and quality" in html
    assert "Last 20 launches" in html
    assert "independent of the time range" in html
    assert html.index("Reset filters") < html.index("Last 20 launches")
    assert html.index("Last 20 launches") < html.index("Run ID / Details")
    assert html.count("<br>") >= 2
    description = header["description"]
    assert "Running means a recorded start" in description
    assert "REPORT MISSING means no final report" in description
    assert "not a verified quality or replay verdict" in description
    # The 10×4 header clips a long interpretation sentence. Keep it in the
    # accessible panel description instead of the guide body.
    assert "REPORT MISSING" not in html


@pytest.mark.parametrize("path", sorted(Path("grafana/dashboards").glob("*.json")))
def test_range_action_keeps_its_frame_fields(path: Path) -> None:
    for panel in panels(json.loads(path.read_text(encoding="utf-8"))):
        if not any(
            t.get("root_selector") == "summary" for t in panel.get("targets", [])
        ):
            continue
        # Retention 9416 also reads a JSON `summary` object for OK/UNKNOWN
        # counts; that is not the selected-run range action.
        blob = json.dumps(panel)
        if "from_ms" not in blob:
            continue
        for name in ("from_ms", "to_ms"):
            assert all(
                not t.get("options", {}).get("excludeByName", {}).get(name)
                for t in panel.get("transformations", [])
            )
            override = next(
                o
                for o in panel["fieldConfig"]["overrides"]
                if o["matcher"]["options"] == name
            )
            assert {"id": "custom.hidden", "value": True} in override["properties"]


def test_recent_report_column_uses_the_row_http_link() -> None:
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in panels(dashboard) if p["id"] == 3010)
    override = next(
        o
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Run ID"
    )
    menu = next(p["value"] for p in override["properties"] if p["id"] == "links")
    links = [
        link
        for link in menu
        if link["title"] == "Select this run"
        or link["url"] == "${__data.fields.report_url:raw}"
    ]
    assert len(links) == 2
    assert links[0]["title"] == "Select this run"
    assert "var-run_id=${__data.fields.run_id:percentencode}" in links[0]["url"]
    assert links[0]["targetBlank"] is False
    assert links[1]["url"] == "${__data.fields.report_url:raw}"
    assert links[1]["targetBlank"] is True


def test_concrete_context_values_are_not_grafana_globs() -> None:
    url = build_handoff_url("bioetl-incident-v1")
    assert "${run_type:queryparam}" in url
    assert "var-run_type=$run_type" not in url


def test_ranked_action_overrides_inspect_value_with_domain_link() -> None:
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    panel = next(p for p in panels(dashboard) if p["id"] == 2010)
    override = next(
        o
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Action"
    )
    links = next(p["value"] for p in override["properties"] if p["id"] == "links")
    assert len(links) == 1
    assert links[0]["url"] == "/d/${__value.raw}&var-run_id=-&${__url_time_range}"
    assert {"id": "custom.inspect", "value": False} in override["properties"]
    details = next(
        o
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Details"
    )
    assert {"id": "custom.inspect", "value": True} in details["properties"]
    assert {"id": "custom.hidden", "value": True} in details["properties"]
    evidence = next(p for p in panels(dashboard) if p["id"] == 22010)
    signal = next(
        o
        for o in evidence["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Signal"
    )
    assert {"id": "custom.wrapText", "value": True} in signal["properties"]
    assert {"id": "links", "value": []} in signal["properties"]
    assert {"id": "links", "value": []} in details["properties"]
    extractor = next(t for t in panel["transformations"] if t["id"] == "extractFields")
    assert extractor["options"]["source"] == "signal"
    assert extractor["options"]["regExp"] == "/(?<action_detail>.*)/"
    assert extractor["options"]["replace"] is False


def test_run_explorer_styles_processing_without_obsolete_columns() -> None:
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in panels(dashboard) if p["id"] == 3010)
    props = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    assert "Status" not in props and "Severity" not in props
    assert props["Overview"]["custom.cellOptions"]["type"] == "color-text"
    mappings = props["Overview"]["mappings"][0]["options"]
    assert mappings["failed"]["color"] == "red"
    assert mappings["unfinished"]["text"] == "unfinished"
    assert panel["fieldConfig"]["defaults"]["noValue"] != "OK"

    assert panel["fieldConfig"]["defaults"]["custom"]["wrapText"] is False
    assert props["Pipeline"]["custom.inspect"] is True
    assert panel["options"]["footer"]["enablePagination"] is False


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_detail_actions_keep_missing_selection_fallback(profile: str) -> None:
    dashboard = json.loads(
        Path(f"grafana/{profile}/bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    action = next(panel for panel in panels(dashboard) if panel["id"] == 9604)
    assert action["fieldConfig"]["defaults"]["noValue"] == (
        "No result · inspect source panel 9002"
    )
    assert "cannot distinguish" in action["description"]
    assert [link["title"] for link in action["links"]] == [
        "Open Run Domains",
        "Open Run Identity",
    ]
    for link, panel_id in zip(action["links"], (9002, 9300), strict=True):
        assert f"viewPanel={panel_id}" in link["url"]
        assert "${run_id:queryparam}" in link["url"]
        assert "${__url_time_range}" in link["url"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_dq_identity_action_keeps_explorer_fallback_and_exact_overview(
    profile: str,
) -> None:
    """No selection opens Run Explorer; an exact Run ID opens Overview 9300."""
    dashboard = json.loads(
        Path(f"grafana/{profile}/bioetl-dq-v2.json").read_text(encoding="utf-8")
    )
    identity = next(panel for panel in panels(dashboard) if panel["id"] == 9402)
    donor = next(panel for panel in panels(dashboard) if panel["id"] == 9406)
    blob = json.dumps(identity) + json.dumps(donor)
    assert "Open Run Explorer" in blob
    assert "Open run identity" in blob
    assert "/d/bioetl-run-explorer-v1/" in blob
    assert "/d/bioetl-overview-v2/" in blob
    assert "viewPanel=9300" in blob
    assert "var-lookup_run_id=" in blob
    field_url = identity["fieldConfig"]["overrides"][0]["properties"][0]["value"][0][
        "url"
    ]
    assert "${workflow:queryparam}" in field_url
    assert "${pipeline:queryparam}" in field_url
    assert "${run_type:queryparam}" in field_url
    assert "${run_id:queryparam}" in field_url
    assert "${__url_time_range}" in field_url
    links = identity.get("links") or []
    assert len(links) == 1
    assert links[0]["title"] == "Open Review Run Identity"
    assert "viewPanel=9300" in links[0]["url"]
    assert "${run_id:queryparam}" in links[0]["url"]
    assert "${__url_time_range}" in links[0]["url"]
    assert 9452 not in {panel.get("id") for panel in panels(dashboard)}


def test_run_explorer_hidden_fields_cannot_enable_table_wide_wrapping() -> None:
    """Grafana 12 TableRT applies one field's wrap option to every row cell."""
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in panels(dashboard) if p["id"] == 3010)
    assert not panel["fieldConfig"]["defaults"]["custom"]["cellOptions"].get("wrapText")
    for override in panel["fieldConfig"]["overrides"]:
        for prop in override["properties"]:
            if prop["id"] == "custom.cellOptions":
                assert not prop["value"].get("wrapText"), override["matcher"]
