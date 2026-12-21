"""DUX6 residual readability contracts (post-DUX5 re-audit)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from tests.integration._dashboard_layout_budgets import ROOT_PANEL_GEOMETRY

ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / "grafana" / "dashboards"
DOCS = ROOT / "docs" / "03-guides" / "dashboards"
AUDIT_PROTOCOLS = DOCS / "archive" / "audit-protocols"

pytestmark = pytest.mark.integration


def _walk(panels: list[dict[str, Any]] | None):
    for panel in panels or []:
        yield panel
        yield from _walk(panel.get("panels"))


def test_dux6_docs_exist() -> None:
    assert (AUDIT_PROTOCOLS / "dux6-residual-readability.md").is_file()
    assert "dux6-residual-readability.md" in (
        AUDIT_PROTOCOLS / "dux5-copy-dictionary.md"
    ).read_text(encoding="utf-8")


def test_no_developer_tokens_or_endpoints_in_text_bodies() -> None:
    endpoint_re = re.compile(r"GET\s+/ops/", re.I)
    for path in sorted(DASH.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for panel in _walk(data.get("panels")):
            if panel.get("type") != "text" or panel.get("id") == 1000:
                continue
            content = (panel.get("options") or {}).get("content") or ""
            if not isinstance(content, str):
                continue
            assert "VALID_EMPTY" not in content, path.name
            assert not endpoint_re.search(content), path.name
            assert "### " not in content and not content.lstrip().startswith("###")


def test_run_explorer_orientation_is_compact_html() -> None:
    data = json.loads(
        (DASH / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")
    )
    for panel in _walk(data.get("panels")):
        title = panel.get("title") or ""
        if title == "Provenance · Run Scope" or title.startswith("Next actions"):
            opts = panel.get("options") or {}
            content = opts.get("content") or ""
            assert opts.get("mode") == "html"
            assert len(content) < 700
            if title == "Provenance · Run Scope":
                assert "font-size:16px" in content
                assert "font-size:18px" in content
                assert "overflow-wrap:anywhere" in content
            else:
                assert "overflow:hidden" in content or "font-size:12px" in content


def test_provenance_panels_share_readability_contract() -> None:
    specs = {
        "bioetl-control-plane-v1.json": 9400,
        "bioetl-overview-v2.json": 99,
        "bioetl-dq-v2.json": 9400,
        "bioetl-incident-v1.json": 9400,
        "bioetl-run-explorer-v1.json": 1,
    }
    required_css = (
        "padding:6px 10px",
        "border-left:4px solid #6b7280",
        "font-size:16px",
        "font-size:18px",
        "line-height:1.35",
        "white-space:normal",
        "overflow-wrap:anywhere",
        "max-width:96ch",
    )

    for filename, panel_id in specs.items():
        data = json.loads((DASH / filename).read_text(encoding="utf-8"))
        panels = {panel.get("id"): panel for panel in _walk(data.get("panels"))}
        provenance = panels[panel_id]
        if filename in {"bioetl-overview-v2.json", "bioetl-dq-v2.json"}:
            assert provenance["title"] == (
                "Review Selected Run Context"
                if filename == "bioetl-dq-v2.json"
                else "Review Run Context"
            )
            assert provenance["type"] == ("table" if panel_id == 99 else "stat")
            if panel_id == 9400:
                assert provenance["options"]["textMode"] == "value_and_name"
            assert provenance["gridPos"] == ROOT_PANEL_GEOMETRY[filename][panel_id]
            target = provenance["targets"][0]
            assert target["withTransforms"] is False, filename
            assert target["panelId"] == (9002 if panel_id == 99 else 9406)
            assert any(
                transform["id"] == "limit" and transform["options"]["limitField"] == 1
                for transform in provenance["transformations"]
            ), filename
            assert provenance["fieldConfig"]["defaults"]["custom"]["inspect"] is True
            assert "selection_context" in json.dumps(provenance["transformations"])
            for token in (
                "SELECT RUN",
                "EXPLICIT",
                "UNKNOWN",
                "SELECTED RUN",
                "TIME RANGE",
            ):
                assert token in provenance["description"], filename
            assert "font-size:12px" not in json.dumps(provenance), filename
            continue
        if filename == "bioetl-control-plane-v1.json":
            # Static Inspect Scope & Evidence card (generator-owned HTML text).
            assert provenance["type"] == "text"
            assert provenance["title"] == ""
            assert (
                provenance["options"].get("bioetlDisplayTitle")
                == "Inspect Scope & Evidence"
            )
            assert provenance["gridPos"] == ROOT_PANEL_GEOMETRY[filename][panel_id]
            assert "SELECTED RUN" in provenance["description"]
            content = str((provenance.get("options") or {}).get("content") or "")
            assert provenance.get("options", {}).get("mode") == "html", filename
            assert "font-size:16px" in content, filename
            assert "padding:4px 10px" in content, filename
            assert "${run_id}" in content, filename
            assert "font-size:12px" not in content, filename
            continue
        content = str((provenance.get("options") or {}).get("content") or "")

        compact_banner = "font-size:16px" in content and (
            "padding:4px 10px" in content or "padding:0 6px" in content
        )
        assert provenance.get("gridPos") == ROOT_PANEL_GEOMETRY[filename][panel_id], (
            filename
        )
        assert provenance.get("options", {}).get("mode") == "html", filename
        if compact_banner:
            assert "font-size:16px" in content, filename
            assert "padding:4px 10px" in content or "padding:0 6px" in content, filename
            backgrounds = re.findall(r"background(?:-color)?:([^;\"]+)", content)
            assert all(
                value.strip() in {"none", "transparent"} for value in backgrounds
            ), filename
        else:
            assert '<div style="font-size:18px;font-weight:700">' in content, filename
            assert all(token in content for token in required_css), filename
        assert "white-space:nowrap" not in content, filename
        assert "font-size:12px" not in content, filename

        status = next(
            (
                panel
                for panel in data.get("panels", [])
                if panel.get("title") == "Status"
            ),
            None,
        )
        if status is not None:
            assert status.get("gridPos", {}).get("h") == 4, filename
            assert status.get("gridPos", {}).get("y") == provenance.get(
                "gridPos", {}
            ).get("y"), filename


def test_browse_hides_raw_path_columns() -> None:
    data = json.loads(
        (DASH / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")
    )
    browse = next(p for p in _walk(data.get("panels")) if p.get("id") == 3010)
    transforms = browse.get("transformations") or []
    organize = next(t for t in transforms if t.get("id") == "organize")
    exclude = (organize.get("options") or {}).get("excludeByName") or {}
    assert exclude.get("json_path") is True
    assert exclude.get("markdown_path") is True
    assert exclude.get("row_kind") is True


def test_pfill_12_browse_explains_artifact_backing_and_backend_failure() -> None:
    data = json.loads(
        (DASH / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")
    )
    browse = next(
        panel for panel in _walk(data.get("panels")) if panel.get("id") == 3010
    )
    defaults = (browse.get("fieldConfig") or {}).get("defaults") or {}
    no_value = str(defaults.get("noValue") or "")
    description = str(browse.get("description") or "")
    target = (browse.get("targets") or [])[0]

    assert no_value.startswith("UNKNOWN")
    assert "VALID EMPTY" not in no_value
    assert "QUERY ERROR" in no_value
    assert "$pipeline" not in no_value
    assert "tree_missing" in description.lower()
    assert "verify_report_bind.py" in description
    assert "query error" in description.lower()
    selector = target.get("root_selector", "")
    assert 'index_state = "valid_empty"' in selector
    assert "$exists(items)" in selector
    assert "$count(items) = 0" in selector
    assert '{"catalog_label": "VALID EMPTY"}' in selector
    assert '"pipeline_label": "VALID EMPTY"' not in selector
    # Identity-gated row merge: only UUID rows keep passport/report fields.
    assert "items.(($type(run_id)" in selector
    assert "$merge([$, {" in selector
    assert "IDENTITY_UNHEALTHY" in selector
    handoffs = {
        "Overview": ("Overview", "bioetl-overview-v2"),
        "Saved Evidence": ("Saved Evidence", "bioetl-control-plane-v1"),
        "Data Quality": ("Open Data Quality", "bioetl-dq-v2"),
        "Replay Readiness": ("Replay Readiness", "bioetl-control-plane-v1"),
    }
    overrides = {
        override["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in override["properties"]
        }
        for override in browse["fieldConfig"]["overrides"]
    }
    menu_by_title = {link["title"]: link for link in overrides["Run ID"]["links"]}
    for column, (title, dashboard_uid) in handoffs.items():
        column_links = overrides[column].get("links") or []
        link = column_links[0] if column_links else menu_by_title[title]
        assert link["url"].startswith(f"/d/{dashboard_uid}/")
        assert "var-run_id=${__data.fields.run_id:percentencode}" in link["url"]
    assert '"run_label": $substring(run_id,0,8)' in selector
    assert '"workflow_id": workflow_id != "" ? workflow_id : "N/A"' in selector
    assert (
        '"workflow_passport_url": $validWorkflowPassport ? workflow_passport_url : ""'
        in selector
    )
    assert (
        '"pipeline_passport_url": $validPassport ? pipeline_passport_url : ""'
        in selector
    )
    assert selector.endswith("})")
    assert target.get("url") == (
        "/ops/observability/pipeline-run-reports?pipeline=${pipeline:percentencode}&limit=20"
        "&run_id=${run_id:percentencode}&view=recent&workflow=${workflow:percentencode}"
        "&run_type=${run_type:csv}&lookup_run_id=${lookup_run_id:percentencode}"
    )
    organize = next(
        item for item in browse["transformations"] if item["id"] == "organize"
    )
    status_column = organize["options"]["renameByName"]["status"]
    assert status_column == "Overview"
    mapped = {
        key
        for entry in overrides[status_column]["mappings"]
        for key in entry["options"]
    }
    assert {"TREE_MISSING", "LAYOUT_UNHEALTHY", "IDENTITY_UNHEALTHY"} <= mapped


def test_pfill_12_workflow_browser_is_not_panel_3010() -> None:
    data = json.loads(
        (DASH / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")
    )
    panels = {panel.get("id"): panel for panel in _walk(data.get("panels"))}
    assert 3010 in panels
    assert 3020 not in panels
    browse = panels[3010]
    assert (
        browse.get("title")
        == "Inspect Recent Runs (last 20) · independent of time range"
    )
    browse_url = ((browse.get("targets") or [])[0]).get("url")
    assert "pipeline-run-reports" in str(browse_url)
    assert "workflow-run-reports" not in str(browse_url)


def test_pfill_11_dq_freshness_is_not_a_selected_run_panel() -> None:
    data = json.loads((DASH / "bioetl-dq-v2.json").read_text(encoding="utf-8"))
    assert all(panel.get("id") != 8 for panel in _walk(data.get("panels")))


def test_pfill_10_provider_missing_series_has_reason_and_action() -> None:
    data = json.loads((DASH / "bioetl-overview-v2.json").read_text(encoding="utf-8"))
    panels = {panel.get("id"): panel for panel in _walk(data.get("panels"))}
    assert not {9401, 9101, 9104} & set(panels)
    verdict = panels[9481]
    evidence = panels[9480]

    description = str(verdict.get("description") or "").lower()
    assert "unknown" in description
    assert "not live fleet health" in description
    evidence_description = str(evidence.get("description") or "").lower()
    assert "unknown" in evidence_description or "valid empty" in evidence_description
    report_properties = {
        prop["id"]: prop["value"]
        for override in evidence["fieldConfig"]["overrides"]
        if override["matcher"] == {"id": "byName", "options": "Evidence"}
        for prop in override["properties"]
    }
    assert report_properties["links"] == []
    assert report_properties["custom.cellOptions"]["type"] == "markdown"
    donor = panels[evidence["targets"][0]["panelId"]]["targets"][0]
    assert "require_exact_run=1" in donor["url"]
    selector = donor["root_selector"]
    assert "$reportLabel := $saved and" in selector
    assert (
        "pipeline-run-report-artifact?pipeline=' & $encodeUrlComponent(pipeline)"
        in selector
    )
    assert "'&run_id=' & $encodeUrlComponent(run_id)" in selector
    assert "'&format=pipeline_run_report_json)' : 'No saved report'" in selector


def test_percent_scores_integer_precision() -> None:
    for path in sorted(DASH.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for panel in _walk(data.get("panels")):
            defaults = (panel.get("fieldConfig") or {}).get("defaults") or {}
            if defaults.get("unit") in {"percent", "percentunit"}:
                dec = defaults.get("decimals")
                if dec is not None:
                    assert int(dec) == 0, f"{path.name}:{panel.get('title')}"


def test_primary_status_documents_unknown_class() -> None:
    for path, status_id in (
        (DASH / "bioetl-incident-v1.json", 9401),
        (DASH / "bioetl-overview-v2.json", 9603),
    ):
        data = json.loads(path.read_text(encoding="utf-8"))
        status = next(p for p in _walk(data.get("panels")) if p.get("id") == status_id)
        desc = (status.get("description") or "").lower()
        no_value = str(
            (status.get("fieldConfig") or {}).get("defaults", {}).get("noValue") or ""
        ).lower()
        if path.name == "bioetl-incident-v1.json":
            assert "unknown" in desc or "unknown" in no_value
            assert "current" in desc and "run id does not filter" in desc
        else:
            assert no_value == "no result · inspect source panel 9002"
            assert status["targets"][0]["panelId"] == 9002
            assert "query status" in desc
            assert "incomplete means saved checks are missing" in desc
            processing = next(
                item
                for item in status["fieldConfig"]["overrides"]
                if item["matcher"] == {"id": "byName", "options": "Processing"}
            )
            mappings = next(
                prop["value"]
                for prop in processing["properties"]
                if prop["id"] == "mappings"
            )
            assert any(
                entry["options"].get("UNKNOWN", {}).get("text") == "UNKNOWN"
                for entry in mappings
            )
    dq = json.loads((DASH / "bioetl-dq-v2.json").read_text(encoding="utf-8"))
    selected = next(p for p in _walk(dq.get("panels")) if p.get("id") == 9406)
    assert selected["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"
    assert "missing" in str(selected.get("description") or "").lower()


def test_dux6_run_context_collapsed_outside_explorer() -> None:
    expected_by_uid = {
        "bioetl-runtime": True,
        "bioetl-overview-v2": True,
    }
    for path in sorted(DASH.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        expected = expected_by_uid.get(data.get("uid"))
        if expected is None:
            continue
        for panel in _walk(data.get("panels")):
            if (
                panel.get("type") == "row"
                and "run context" in (panel.get("title") or "").lower()
            ):
                assert panel.get("collapsed") is expected
