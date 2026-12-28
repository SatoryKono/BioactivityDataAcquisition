"""Regression contracts for global incident context and evidence navigation."""

import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

# Grafana 12 / scenes VARIABLE_REGEX. An unknown name is returned unchanged.
_GRAFANA_VARIABLE = re.compile(
    r"\$(\w+)|\[\[(\w+?)(?::(\w+))?\]\]|\$\{(\w+)(?:\.([^:^\}]+))?(?::([^\}]+))?\}"
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_read_failure_severity_refers_to_the_count_panel(profile):
    """#15094: the ratio must identify its selected-range count companion."""
    dashboard = json.loads(
        Path(f"grafana/{profile}/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    panels = {
        panel["id"]: panel
        for item in dashboard["panels"]
        for panel in (item, *item.get("panels", []))
    }
    assert panels[8804]["title"] == "Track Global Read Failures"
    assert panels[4]["title"] == "Inspect DQ Alert Conditions"
    assert "Track Global Read Failures (8804)" in panels[136]["description"]
    assert "Track Global Read Failures (4)" not in panels[136]["description"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_missing_sample_mapping_and_bounded_comparisons_survive_both_profiles(profile):
    dashboard = json.loads(
        Path(f"grafana/{profile}/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )

    def walk(items):
        return [
            panel for item in items for panel in [item, *walk(item.get("panels", []))]
        ]

    panels = {p["id"]: p for p in walk(dashboard["panels"])}
    scope = panels[9400]
    content = scope["options"]["content"]
    assert "SELECTED SCOPE ·" in content
    assert "GLOBAL Ranked Suspects" in content
    assert "Unverified signals." in content
    assert "Run ID does not filter Scope Status" in content
    assert scope["gridPos"]["y"] < panels[2010]["gridPos"]["y"]
    if profile == "dashboards-adaptive":
        assert "CURRENT:" in content
        assert panels[2010]["options"]["currentView"]["compactFields"][0] == "Action"
        assert panels[2005]["options"]["currentView"]["compactFields"][0] == "Alert"
    else:
        assert "PERIOD END SNAPSHOT:" in content
    for panel_id in (8804, 136, 104, 101, 102):
        defaults = panels[panel_id]["fieldConfig"]["defaults"]
        assert defaults["noValue"] == "UNKNOWN · no samples"
        special = [
            m
            for m in defaults["mappings"]
            if m["type"] == "special" and m["options"]["match"] == "null"
        ]
        assert special and all(
            m["options"]["result"]["text"] == "UNKNOWN" for m in special
        )
        # The qualified foreground palette resolves neutral gray to theme text.
        assert all(m["options"]["result"]["color"] in {"gray", "text"} for m in special)
    for panel_id in (2005, 2010):
        panel = panels[panel_id]
        options = (
            panel["options"].get("currentView", {}).get("options", panel["options"])
        )
        transforms = (
            panel["options"]
            .get("currentView", {})
            .get("transformations", panel.get("transformations", []))
        )
        assert options["enablePagination"] is False
        assert options["footer"]["enablePagination"] is False
        assert transforms[-1] == {"id": "limit", "options": {"limitField": 3}}
    for panel_id in (22005, 22010):
        panel = panels[panel_id]
        view = panel["options"].get("currentView", panel)
        assert view["options"]["footer"]["enablePagination"] is True
        assert all(transform["id"] != "limit" for transform in view["transformations"])
    full_suspects = panels[22010]
    view = full_suspects["options"].get("currentView", full_suspects)
    excluded = next(
        item["options"]["excludeByName"]
        for item in view["transformations"]
        if item["id"] == "organize"
    )
    retained = (
        "freshness",
        "Value",
        "pipeline",
        "provider",
        "action_detail",
        "domain",
        "owner",
        "next_step",
    )
    assert not any(excluded.get(field, False) for field in retained)
    for technical in (
        "route_context",
        "action_dashboard_uid",
        "action_scope",
        "route_pipeline",
    ):
        assert excluded[technical] is True
    organize = next(
        item["options"] for item in view["transformations"] if item["id"] == "organize"
    )
    assert not excluded["run_type"]
    assert organize["renameByName"]["run_type"] == "Run Type"
    assert organize["indexByName"]["run_type"] > organize["indexByName"]["signal"]
    assert _properties(full_suspects, "Run Type")["noValue"] == "All / unspecified"
    assert (
        "multiplicity is the number of matching ranks" in full_suspects["description"]
    )
    for field in (
        "Severity",
        "Event freshness",
        "owner",
        "next_step",
        "Run Type",
        "Domain",
    ):
        assert _properties(full_suspects, field)["custom.hidden"] is False


def _panels():
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )

    def walk(items):
        for item in items:
            yield item
            yield from walk(item.get("panels", []))

    return {panel["id"]: panel for panel in walk(dashboard["panels"])}


def _properties(panel, name):
    return {
        prop["id"]: prop["value"]
        for rule in panel["fieldConfig"]["overrides"]
        if rule["matcher"] == {"id": "byName", "options": name}
        for prop in rule["properties"]
    }


def test_global_context_and_row_action_do_not_inherit_selected_history():
    panels = _panels()
    assert (
        "independent of selected Pipeline, Provider and Run ID"
        in panels[2005]["description"]
    )
    for pid in (2010, 22010):
        panel = panels[pid]
        source = panels[2010] if pid == 22010 else panel
        assert "$pipeline" not in source["targets"][0]["expr"]
        if pid == 22010:
            assert panel["targets"][0]["panelId"] == 2010
            assert panel["targets"][0]["withTransforms"] is False
            assert "expr" not in panel["targets"][0]
        url = _properties(panel, "Action")["links"][0]["url"]
        assert url == "/d/${__value.raw}&var-run_id=-&${__url_time_range}"
        assert (
            "bioetl-run-explorer-v1/1-run-explorer?var-pipeline=$1"
            in (source["targets"][0]["expr"])
        )
        assert "run_id" not in source["targets"][0]["expr"]
        mappings = _properties(panel, "Action")["mappings"]
        assert {mapping["options"]["result"]["text"] for mapping in mappings} == {
            "Choose run",
            "Inspect signals",
        }


def test_verification_is_presentation_only_and_not_health():
    panels = _panels()
    description = panels[9400]["description"]
    assert "Suspects are not verified causes." in description
    assert (
        "FIRING and PENDING retain their original alert state."
        in panels[2005]["description"]
    )
    confidence = _properties(panels[2010], "Confidence")
    assert confidence["displayName"] == "Verification"
    assert confidence["mappings"][0]["options"]["UNVERIFIED"]["text"] == "Not verified"
    for pid in (2005, 22005):
        source = (
            panels[pid] if pid == 2005 else panels[panels[pid]["targets"][0]["panelId"]]
        )
        query, since = source["targets"]
        assert "bioetl_incident_alert_priority" in query["expr"]
        assert '"history_key"' in query["expr"]
        assert "ALERTS_FOR_STATE" in since["expr"]
        assert since["refId"] == "B"
        rules = Path("grafana/prometheus-rules/bioetl_observability.yml").read_text(
            encoding="utf-8"
        )
        assert '"provider","^$"' in rules
        if pid == 22005:
            assert "expr" not in panels[pid]["targets"][0]
        assert _properties(panels[pid], "provider")["noValue"] == "Not provided"
        assert "pipeline-failure-critical" in source["targets"][0]["expr"]
        assert "pipeline-failure-dq" in source["targets"][0]["expr"]
        assert _properties(panels[pid], "owner")["noValue"] == "See runbook"
        assert _properties(panels[pid], "next_step")["displayName"] == "Next step"
    assert panels[9401]["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"


def test_measurements_keep_stage_and_do_not_claim_event_freshness():
    panel = _panels()[22011]
    for target in panel["targets"]:
        assert "max by (pipeline, run_type, stage)" in target["expr"]
        assert "observed/published timestamps not provided" in target["expr"]
        assert '"observation_time","Not provided"' in target["expr"]
    assert "max_over_time(bioetl_stage_lag_seconds[15m])" in panel["targets"][0]["expr"]
    assert ">= 300" in panel["targets"][0]["expr"]
    assert "> 0" in panel["targets"][0]["expr"]


def test_triage_points_at_the_fleet_row_on_this_page() -> None:
    panels = _panels()
    assert 2001 not in panels
    content = panels[9400]["options"]["content"]
    assert "Unverified signals." in content
    assert "Stage metrics" in content
    assert "viewPanel=22011" in content
    assert "Open Pipeline Diagnostics" not in content
    assert "Inspect Telemetry Coverage" in content
    assert "viewPanel=9491" in content
    for panel_id in (8809, 2020, 2100, 8808, 8813, 8811, 8815):
        assert panels[panel_id]["description"]


def test_fleet_children_do_not_overlap() -> None:
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    row = next(panel for panel in dashboard["panels"] if panel.get("id") == 8808)
    boxes = []
    for child in row["panels"]:
        grid = child["gridPos"]
        boxes.append(
            (
                child.get("id"),
                grid["x"],
                grid["y"],
                grid["x"] + grid["w"],
                grid["y"] + grid["h"],
            )
        )
    for index, left in enumerate(boxes):
        for right in boxes[index + 1 :]:
            overlaps = not (
                left[3] <= right[1]
                or right[3] <= left[1]
                or left[4] <= right[2]
                or right[4] <= left[2]
            )
            assert not overlaps, f"{left[0]} overlaps {right[0]}"


def _grafana_leave_unknown(target: str) -> str:
    """Grafana 12 leaves a `$name` that is not a dashboard variable unchanged."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2) or match.group(4)
        if name not in {"1", "2", "__all"}:
            raise AssertionError(name)
        return match.group(0)

    return _GRAFANA_VARIABLE.sub(replace, target)


def _prometheus_expand(template: str, groups: dict[int, str]) -> str:
    """Go regexp Expand: `$$` is a literal dollar, `$1` is capture group 1."""
    out: list[str] = []
    index = 0
    while index < len(template):
        if template[index] == "$" and index + 1 < len(template):
            nxt = template[index + 1]
            if nxt == "$":
                out.append("$")
                index += 2
                continue
            if nxt.isdigit():
                out.append(groups[int(nxt)])
                index += 2
                continue
        out.append(template[index])
        index += 1
    return "".join(out)


def _ranked_suspect_exprs(dashboard: dict) -> list[str]:
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            expr = node.get("expr")
            if isinstance(expr, str) and "bioetl_incident_ranked_evidence" in expr:
                found.append(expr)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(dashboard["panels"])
    return found


def test_ranked_suspect_capture_reaches_prometheus() -> None:
    from scripts.ops.observability.grafana._incident_explanations import (
        _stamp_ranked_suspect_expr,
    )

    stamped: dict = {"targets": [{}]}
    _stamp_ranked_suspect_expr(stamped, summary=True)
    generated = stamped["targets"][0]["expr"]
    assert '"object","$1","object","(.*) / $"' in generated
    assert "$$1" not in generated

    for profile in ("dashboards", "dashboards-adaptive"):
        dashboard = json.loads(
            Path(f"grafana/{profile}/bioetl-incident-v1.json").read_text(
                encoding="utf-8"
            )
        )
        variable_names = {item["name"] for item in dashboard["templating"]["list"]}
        assert variable_names.isdisjoint({"1", "2", "__all"})
        exprs = _ranked_suspect_exprs(dashboard)
        assert exprs
        assert all(expr == generated for expr in exprs)

    sent = _grafana_leave_unknown(generated)
    assert '"object","$1","object"' in sent
    templates = {
        field: template
        for template, field in re.findall(
            r'"action","([^"]+)","(route_pipeline|route_context)"', sent
        )
    }
    pipeline = "chembl_target_protein_classification"
    prefix = (
        "bioetl-run-explorer-v1/1-run-explorer?"
        f"var-pipeline={pipeline}&var-workflow=$__all&var-run_type="
    )
    assert (
        _prometheus_expand(templates["route_pipeline"], {1: pipeline})
        == prefix + "$__all"
    )
    assert (
        _prometheus_expand(templates["route_context"], {1: pipeline, 2: "backfill"})
        == prefix + "backfill"
    )
    match = re.fullmatch(r"(.*) / ", "chembl_activity / ")
    assert match is not None
    assert _prometheus_expand("$1", {1: match.group(1)}) == "chembl_activity"
    assert (
        _prometheus_expand(_grafana_leave_unknown("$$1"), {1: "chembl_activity"})
        == "$1"
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_global_suspects_route_to_row_scope_without_reusing_a_saved_run(profile):
    from tests.integration._grafana_test_support import (
        get_dashboard_panels,
        load_dashboard,
        load_global_suspect_handoff_contract,
        matches_global_suspect_handoff,
    )

    def model(uid):
        dashboard = load_dashboard(Path("grafana", profile, f"{uid}.json"))
        return {p["id"]: p for p in get_dashboard_panels(dashboard)}

    panels = model("bioetl-incident-v1")
    contract = load_global_suspect_handoff_contract()
    assert set(contract["rows"]) == {"2002", "2003", "2004"}
    assert set(contract["reset"]) == {"workflow", "pipeline", "run_type", "run_id"}
    for panel_id, route in contract["rows"].items():
        panel = panels[int(panel_id)]
        config = panel["fieldConfig"]
        assert not config["defaults"].get("links")
        (override,) = (
            override
            for override in config["overrides"]
            if override["matcher"] == {"id": "byName", "options": route["field"]}
        )
        (link,) = next(p["value"] for p in override["properties"] if p["id"] == "links")
        assert link["title"] == route["label"]
        assert link["includeVars"] is False
        assert matches_global_suspect_handoff(contract["source_uid"], link)
        query = parse_qs(urlsplit(link["url"]).query, keep_blank_values=True)
        assert query["var-run_id"] == ["-"]
        assert "${run_id" not in link["url"]
        if route["scope"] == "provider":
            target = model(route["target_uid"])[route["target_panel"]]
            assert 'provider=~"$provider"' in target["targets"][0]["expr"]
            assert query["var-pipeline"] == ["$__all"]
        else:
            assert query["var-lookup_run_id"] == [""]
            assert route["target_uid"] == "bioetl-run-explorer-v1"

    route = contract["return_to_selected_run"]
    donor = panels[route["source_panel"]]
    link = next(
        link for link in donor["links"] if link["title"] == "Return to selected run"
    )
    assert urlsplit(link["url"]).path.split("/")[2] == route["target_uid"]
    assert f"viewPanel={route['target_panel']}" in link["url"]
    for var in route["retain"]:
        assert "${" + var + ":queryparam}" in link["url"]
    target = model(route["target_uid"])[route["target_panel"]]
    assert "require_exact_run=1" in target["targets"][0]["url"]
    assert "require_exact_run=1" in donor["targets"][0]["url"]
    for panel_id, frame in ((9451, "domains"), (9463, "duration")):
        panel = panels[panel_id]
        (query,) = panel["targets"]
        assert query["panelId"] == donor["id"]
        assert query.get("withTransforms", False) is False
        selected = panel["transformations"][0]["options"]["filters"][0]
        assert selected["fieldName"] == "_bioetl_frame"
        assert selected["config"]["options"]["value"] == frame


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_incident_actions_keep_menu_boundaries_and_focus_context(profile):
    from tests.integration._grafana_test_support import (
        get_dashboard_panels,
        load_dashboard,
    )

    def check_menus(item):
        if isinstance(item, dict):
            for value in item.values():
                check_menus(value)
        elif isinstance(item, list):
            actions = [
                (link["title"], link["url"])
                for link in item
                if isinstance(link, dict) and "url" in link and "title" in link
            ]
            assert len(actions) == len(set(actions)), actions
            for child in item:
                check_menus(child)

    model = load_dashboard(Path("grafana", profile, "bioetl-incident-v1.json"))
    check_menus(model["panels"])
    panels = {panel["id"]: panel for panel in get_dashboard_panels(model)}
    assert not panels[22005].get("links")
    assert "viewPanel=22005" not in json.dumps(panels[22005])
    assert (
        "incident-response.md"
        in panels[2005]["fieldConfig"]["defaults"]["links"][0]["url"]
    )
    for source, panel_id in ((2005, 22005), (9701, 9701)):
        (action,) = panels[source]["links"]
        assert action["title"].startswith("Expand ")
        assert action["targetBlank"] is False
        url = urlsplit(action["url"])
        assert url.path == "/d/bioetl-incident-v1/5-incident-workspace"
        assert parse_qs(url.query)["viewPanel"] == [str(panel_id)]
        for key in ("workflow", "pipeline", "run_type", "run_id"):
            assert "${" + key + ":queryparam}" in url.query
        assert "${__url_time_range}" in url.query

    # Both cards must work in isolation, even when the fleet row is collapsed.
    def queries(panel):
        if profile == "dashboards-adaptive":
            return panel["options"]["currentView"]["queries"]
        return panel["targets"]

    assert queries(panels[9401]) == queries(panels[18940])
    for source in (9401, 18940):
        link = panels[source]["fieldConfig"]["defaults"]["links"][0]["url"]
        assert link.startswith(
            "/d/bioetl-incident-v1/5-incident-workspace?viewPanel=9701&"
        )
        assert "var-workflow=${__field.labels.workflow_key:percentencode}" in link
        for key in ("pipeline", "run_type", "run_id"):
            assert "${" + key + ":queryparam}" in link
        assert "${__url_time_range}" in link
        expr = queries(panels[source])[0]["expr"]
        assert expr.index('"workflow_key", "$1", "workflow", "(.+)"') < expr.index(
            '"Standalone"'
        )
    blocker_fields = panels[9101]["fieldConfig"]
    assert not blocker_fields["defaults"].get("links")
    (context_links,) = [
        prop["value"]
        for rule in blocker_fields["overrides"]
        if rule["matcher"] == {"id": "byName", "options": "severity"}
        for prop in rule["properties"]
        if prop["id"] == "links"
    ]
    assert len(context_links) == 4
    (dq_link,) = [
        item["url"]
        for item in context_links
        if item["url"].startswith("/d/bioetl-dq-v2/")
    ]
    assert parse_qs(urlsplit(dq_link).query) == {
        "var-workflow": ["$__all"],
        "var-pipeline": ["${__data.fields.pipeline:percentencode}"],
        "var-run_type": ["${__data.fields.run_type:percentencode}"],
        "var-run_id": ["-"],
    }
    assert "${__url_time_range}" in dq_link
    description = panels[2542]["description"]
    assert "8812" not in description
    for row_id, expected in ((8808, {4, 5, 6, 2542}), (8815, {7})):
        row = panels[row_id]
        assert f"{row['title']} ({row_id})" in description
        assert expected <= {item["id"] for item in row["panels"]}
    assert panels[7]["title"] in description
    overrides = panels[9701]["fieldConfig"]["overrides"]
    assert sum(o["matcher"].get("options") == "Published at" for o in overrides) == 1
    for panel_id in (9401, 18940):
        assert panels[panel_id]["datasource"]["type"] == "prometheus"
        (query,) = queries(panels[panel_id])
        assert query["instant"] is True
        assert "bioetl_workflow_scope_priority_by_input" in query["expr"]
