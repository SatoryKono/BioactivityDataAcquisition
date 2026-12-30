"""Replay simplification must retain diagnostics and exact-run evidence scope."""

import json
from itertools import pairwise
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pytestmark = pytest.mark.integration


def test_replay_layout_preserves_checks_and_identity_scope():
    root = Path(__file__).resolve().parents[2]
    dashboard = json.loads(
        (root / "grafana/dashboards/bioetl-control-plane-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panels = dashboard["panels"]
    pending = list(panels)
    by_id = {}
    while pending:
        panel = pending.pop()
        assert panel["id"] not in by_id
        by_id[panel["id"]] = panel
        pending.extend(panel.get("panels", []))
    assert {9413, 9414, 9415, 9416, 9406, 9422, 9423, 9408} <= by_id.keys()
    assert not (
        {9402, 9403, 9405, 9407, 9409, 9410, 9411, 9417, 9421, 139} & by_id.keys()
    )
    assert by_id[9423] in panels
    assert by_id[9423]["gridPos"]["y"] < by_id[9408]["gridPos"]["y"]
    assert "priority=" not in by_id[9408]["targets"][0]["url"]
    anchors = by_id[9408]["targets"][0]
    assert anchors["parser"] == "backend"
    assert "uql" not in anchors
    assert (
        "status = 'N/A' ? 2 : (present ? 1 : 0), priority, name"
        in anchors["root_selector"]
    )
    assert by_id[9408]["fieldConfig"]["defaults"]["noValue"] == "—"
    assert "Choose a Run ID in Run Explorer" in anchors["root_selector"]
    readiness_query = by_id[9418]["targets"][0]["root_selector"]
    assert "3, ordinal).check" in readiness_query
    assert "check.result='fail' ? 0 : check.result='unknown' ? 1" in readiness_query
    assert "First blocker: " in readiness_query
    for panel in by_id.values():
        for target in panel.get("targets", []):
            if panel["id"] in {9400, 9422, 9423}:
                assert target["datasource"]["uid"] == "-- Dashboard --"
                assert target["panelId"] == 9418
                assert target["withTransforms"] is False
                target = by_id[9418]["targets"][0]
            assert "run_id=${run_id}" in target["url"]
    assert {p["id"] for p in by_id[9430]["panels"]} == {9414, 9415, 9416}
    assert {p["id"] for p in by_id[9431]["panels"]} == {9413, 9406}


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_validation_row_describes_all_three_checks(profile):
    root = Path(__file__).resolve().parents[2]
    path = root / "grafana" / profile / "bioetl-control-plane-v1.json"
    dashboard = json.loads(path.read_bytes())
    row = next(panel for panel in dashboard["panels"] if panel["id"] == 9430)
    assert row["type"] == "row" and row["collapsed"]
    checks = {
        9414: "manifest validation",
        9415: "lineage validation",
        9416: "retention compliance",
    }
    assert [child["id"] for child in row["panels"]] == list(checks)
    description = row["description"].casefold()
    assert "selected run id" in description
    for check in checks.values():
        assert check in description


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_identity_evidence_does_not_use_catalog_flags(profile):
    root = Path(__file__).resolve().parents[2]
    dashboard = json.loads(
        (root / "grafana" / profile / "bioetl-control-plane-v1.json").read_text(
            encoding="utf-8"
        )
    )
    pending = list(dashboard["panels"])
    by_id = {}
    while pending:
        panel = pending.pop()
        by_id[panel["id"]] = panel
        pending.extend(panel.get("panels", []))

    for panel_id, view in [(9408, "anchors"), (9406, "checkpoint_compare")]:
        panel = by_id[panel_id]
        query = parse_qs(urlsplit(panel["targets"][0]["url"]).query)
        assert set(query) == {"pipeline", "run_type", "run_id", "view"}
        assert query["run_id"] == ["${run_id}"]
        assert query["view"] == [view]
        assert "Exact Run ID selects evidence" in panel["description"]
        assert (
            "Catalog freshness does not establish evidence freshness"
            in (panel["description"])
        )

    full_report = next(
        link for link in by_id[9408]["links"] if link["title"] == "Full identity report"
    )
    assert parse_qs(urlsplit(full_report["url"]).query) == {
        "pipeline": ["${pipeline:percentencode}"],
        "run_type": ["${run_type:percentencode}"],
        "run_id": ["${run_id:percentencode}"],
        "view": ["copy_values"],
    }


def test_exact_evidence_renderer_removes_only_catalog_parameters():
    from scripts.ops.observability.grafana._replay_layout import (
        _apply_exact_identity_scope,
    )

    catalog = "/ops/control-plane/filter-options?workflow=x&allow_stale=1"
    panel = {
        "description": "Saved anchors.",
        "targets": [
            {
                "url": "/ops/control-plane/identity-evidence?"
                "workflow=x&pipeline=p&run_type=full&run_id=r"
                "&allow_stale=1&view=anchors"
            },
            {"url": catalog},
        ],
    }
    _apply_exact_identity_scope(panel)
    _apply_exact_identity_scope(panel)
    assert panel["targets"][0]["url"] == (
        "/ops/control-plane/identity-evidence?"
        "pipeline=p&run_type=full&run_id=r&view=anchors"
    )
    assert panel["targets"][1]["url"] == catalog
    assert panel["description"].count("Exact Run ID selects evidence") == 1


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recovery_guidance_reuses_the_readiness_frame(profile):
    root = Path(__file__).resolve().parents[2]
    model = root / "grafana" / profile / "bioetl-control-plane-v1.json"
    panels = {
        panel["id"]: panel
        for panel in json.loads(model.read_text(encoding="utf-8"))["panels"]
    }

    guidance = panels[9400]
    verdict = panels[9422]
    if profile == "dashboards":
        # The recovery guidance is the authored scope card (owner-decisions
        # p.330): a static HTML rail without a donor query of its own, so it
        # reuses the shared readiness frame through the panel links below.
        assert guidance["type"] == "text"
        assert guidance["options"]["mode"] == "html"
        assert guidance.get("targets", []) == []
        assert guidance.get("transformations", []) == []
        assert verdict["targets"][0]["panelId"] == 9418
        assert verdict["targets"][0]["withTransforms"] is False
        frame_filter = verdict["transformations"][0]["options"]["filters"][0]
        assert frame_filter["config"]["options"]["value"] == "replay_readiness"
        assert verdict["fieldConfig"]["defaults"]["links"] == verdict["links"]
    else:
        assert verdict["type"] == "bioetl-selectorshell-panel"
        assert verdict["options"]["viewMode"] == "replay-verdict"
        assert verdict["targets"] == []
        links = verdict["options"]["replayVerdict"]
        request = urlsplit(links["requestHref"])
        assert request.path.endswith("/ops/observability/selected-run-status")
        assert parse_qs(request.query)["require_exact_run"] == ["1"]
        assert parse_qs(request.query)["run_id"] == ["${run_id:percentencode}"]
        assert "var-run_id=-" in links["catalogHref"]
        assert "${run_id:queryparam}" in links["checksHref"]
        assert links["checksLabel"] == "Review Exact Replay Checks"
        assert links["catalogLabel"] == "Open Run Explorer"
    assert any("viewPanel=9423" in link["url"] for link in guidance["links"])
    checks_url = next(
        link["url"] for link in guidance["links"] if "viewPanel=9423" in link["url"]
    )
    assert {
        link["title"]
        for panel in panels.values()
        for link in panel.get("links", [])
        if link.get("url") == checks_url
    } == {"Review Exact Replay Checks"}
    assert all(
        sum(link.get("url") == checks_url for link in panel.get("links", [])) <= 1
        for panel in panels.values()
    )
    content = guidance["options"]["content"]
    assert "${pipeline:text}<br>" in content
    assert "${run_id}" in content
    assert content.index("${pipeline:text}") < content.index("${run_id}")
    assert "viewPanel=9423" in content
    assert "viewPanel=9408" in content
    assert "${__url_time_range}" in content
    assert "does not authorize replay" in guidance["description"]
    assert "not current health" in guidance["description"]
    assert "does not authorize replay" in verdict["description"]
    if profile == "dashboards":
        assert verdict["options"]["text"]["valueSize"] >= 22
        assert verdict["options"]["text"]["titleSize"] >= 16
        mappings = verdict["fieldConfig"]["defaults"]["mappings"][0]["options"]
        for state in (
            "READY",
            "BLOCKED",
            "INSUFFICIENT",
            "UNSUPPORTED",
            "SELECT RUN",
            "SOURCE TIMEOUT",
            "SOURCE QUEUE",
            "SOURCE ERROR",
        ):
            assert state in mappings

    checks = panels[9423]["fieldConfig"]["overrides"]
    mappings = {
        override["matcher"]["options"]: entry["options"]
        for override in checks
        for prop in override["properties"]
        if prop["id"] == "mappings"
        for entry in prop["value"]
    }
    assert mappings["Result"]["n/a"]["text"] == "Not applicable"
    assert (
        "Source run is not a replay"
        in mappings["Reason"]["source_run_not_a_replay"]["text"]
    )


def _column_widths(panel):
    return {
        item["matcher"]["options"]: prop["value"]
        for item in panel["fieldConfig"]["overrides"]
        if item["matcher"]["id"] == "byName"
        for prop in item["properties"]
        if prop["id"] == "custom.width"
    }


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_evidence_has_room_for_six_anchors_and_keeps_all_pages(profile):
    """Preserve the measured table density, the full response and checkpoint scope."""
    root = Path(__file__).resolve().parents[2]
    path = root / "grafana" / profile / "bioetl-control-plane-v1.json"
    panels = {panel["id"]: panel for panel in json.loads(path.read_bytes())["panels"]}
    evidence = panels[9408]
    assert evidence["gridPos"] == {"x": 0, "y": 16, "w": 24, "h": 10}
    assert evidence["options"]["cellHeight"] == "sm"
    footer = evidence["options"]["footer"]
    assert footer["show"] and footer["countRows"] and footer["enablePagination"]
    custom = evidence["fieldConfig"]["defaults"]["custom"]
    assert custom["inspect"] and custom["minWidth"] == 144
    widths = _column_widths(evidence)
    assert widths["Result"] == 184 and widths["Value"] == 282
    assert "limit" not in parse_qs(urlsplit(evidence["targets"][0]["url"]).query)
    assert "limit" not in {item["id"] for item in evidence["transformations"]}
    order = (9423, 9408, 9418, 9430, 9431)
    for upper, lower in pairwise(order):
        grid = panels[upper]["gridPos"]
        assert grid["y"] + grid["h"] == panels[lower]["gridPos"]["y"]
    checkpoints = next(p for p in panels[9431]["panels"] if p["id"] == 9406)
    assert not checkpoints["options"]["enablePagination"]
    assert not checkpoints["options"]["footer"]["enablePagination"]
    assert checkpoints["gridPos"]["h"] == 9
    widths = _column_widths(checkpoints)
    # At 200% zoom the measured table has 548 CSS pixels for its four columns.
    reserved = sum(widths[key] for key in ("Parameter", "Checkpoint", "Result"))
    assert "Current" not in widths and 548 - reserved >= 110


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_discards_prior_run_before_projection(profile):
    """Dashboard datasource retains its previous response until the next one arrives."""
    model = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = {p["id"]: p for p in json.loads(model.read_bytes())["panels"]}
    for panel_id, frame in (
        (9418, "trust"),
        (9422, "replay_readiness"),
        (9423, "replay_checks"),
        (9408, None),
    ):
        panel = panels[panel_id]
        if panel_id == 9422 and profile == "dashboards-adaptive":
            # The selector shell handles in-flight changes at the proxy boundary.
            assert panel["options"]["viewMode"] == "replay-verdict"
            continue
        guard = panel["transformations"][0]
        assert guard["id"] == "filterByValue"
        options = guard["options"]
        assert (options["type"], options["match"]) == ("include", "all")
        predicates = options["filters"]
        assert all(item["config"]["id"] == "equal" for item in predicates)
        expected = (
            {"_bioetl_frame": frame, "run_id": "${run_id:raw}"}
            if frame
            else {"context_run_id": "${run_id:percentencode}"}
        )
        assert {
            f["fieldName"]: f["config"]["options"]["value"] for f in predicates
        } == expected
    assert panels[9423]["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"
