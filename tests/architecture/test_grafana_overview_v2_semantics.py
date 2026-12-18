# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
import pytest

import json
from pathlib import Path


pytestmark = pytest.mark.architecture


def _panels(d):
    out = []
    for p in d.get("panels", []):
        out.append(p)
        if p.get("type") == "row":
            out.extend(p.get("panels", []))
    return out


def test_overview_v2_semantics_contract():
    d = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    panels = _panels(d)
    titles = [p.get("title") for p in panels]
    assert titles.count("Monitor Scope Health") == 0
    assert titles.count("Review First Action") == 0
    assert titles.count("Review Run Domains") == 1
    by_id = {p["id"]: p for p in panels}
    assert by_id[9300]["title"] == "Review Run Identity"
    assert by_id[9460]["title"] == "Review Selected Run Stages"
    assert by_id[9480]["title"] == "Review Provider Evidence"
    # Phase 2.5: 9002 is the SRS donor; consumers reuse it via Dashboard DS.
    donor_urls = [target.get("url", "") for target in by_id[9002].get("targets", [])]
    assert donor_urls and all(
        ("run_id=${selected_run_id" in url) or ("run_id=${run_id" in url)
        for url in donor_urls
    )
    assert all("/ops/observability/" in url for url in donor_urls)
    for panel_id in (9300, 9480):
        targets = by_id[panel_id].get("targets", [])
        assert targets and targets[0].get("panelId") == 9002
        assert (targets[0].get("datasource") or {}).get("uid") == "-- Dashboard --"
    stages = by_id[9460].get("targets", [])
    assert len(stages) == 1
    assert stages[0].get("panelId") == 9002
    assert (stages[0].get("datasource") or {}).get("uid") == "-- Dashboard --"
    assert (by_id[9460].get("datasource") or {}).get("uid") == "-- Dashboard --"
    donor_selector = by_id[9002]["targets"][0]["root_selector"]
    assert "stage_diagnostics" in donor_selector
    assert "quality_evidence.funnel" in donor_selector
    assert "excluded_pct" in donor_selector

    nav_links = list(d.get("links", []))
    links_blob = ""
    for panel in panels:
        if panel.get("id") == 1000:
            nav_links.extend(panel.get("links", []))
            links_blob = str(panel.get("options", {}).get("content", ""))
    links = " ".join(link.get("title", "") for link in nav_links) + links_blob
    # ADR-053: the five-dashboard portfolio preserves selected-run handoffs.
    for token in [
        "Replay Readiness",
        "Run Overview",
        "Incident Workspace",
        "Run Explorer",
    ]:
        assert token in links

    # Phase 2 §2.1: Data Quality remains reachable from Overview (nav bus + panel links).
    dq_links = [
        link
        for link in by_id[9002].get("links", [])
        if link.get("url", "").startswith("/d/bioetl-dq-v2/")
    ]
    assert len(dq_links) >= 1
    assert "${run_id:queryparam}" in dq_links[0]["url"]
    assert "${pipeline:queryparam}" in dq_links[0]["url"]
    assert "${__url_time_range}" in dq_links[0]["url"]
    nav = by_id[1000]
    nav_content = str((nav.get("options") or {}).get("content") or "")
    assert "Data Quality" in nav_content
    assert "flex:1 1 9.5rem" in nav_content
    assert "flex-wrap:wrap" in nav_content
    assert 1001 not in by_id
    assert "Saved run and fleet status differ." not in nav_content
    assert "Choose a Run ID to inspect its saved assessment." in nav["description"]
    fleet = by_id[9605]
    assert "selected period end" in fleet["description"]
    assert all("run_id" not in query["expr"] for query in fleet["targets"])

    for current_title in [
        "Monitor Scope Health",
        "Review First Action",
        "Review Control Plane Status",
        "Review Runtime Status",
        "Review Data Quality Status",
        "Review Data Validation Status",
        "Review Workflow Status",
    ]:
        assert current_title not in titles

    status = by_id[9603]
    selector = by_id[9002]["targets"][0]["root_selector"]
    assert "run_status_card" in selector
    assert "Overall verdict" in selector
    assert "Parent workflow" in selector
    assert "colspan=2" in selector
    hidden = {
        override["matcher"]["options"]
        for override in status["fieldConfig"]["overrides"]
        if any(
            prop.get("id") == "custom.hidden" and prop.get("value") is True
            for prop in override.get("properties", [])
        )
    }
    assert {
        "Processing",
        "Parent workflow",
        "Trust",
        "Overall verdict",
        "Reason",
    } <= hidden
    assert status["targets"][0]["panelId"] == 9002
    assert status["datasource"]["uid"] == "-- Dashboard --"
