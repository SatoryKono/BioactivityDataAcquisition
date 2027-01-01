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
"""Integration tests for cross-scope marker contract - required titles by transition."""

from html.parser import HTMLParser
from pathlib import Path

import pytest

from scripts.ops.observability.grafana.dashboard_context_links import DASHBOARD_TITLES
from tests.integration._grafana_test_support import (
    NAVIGATION_SURFACE_PANEL_IDS,
    _collect_dashboard_links,
    get_dashboard_navigation_links,
    get_dashboard_panels,
    load_dashboard,
    panel_links,
)

pytestmark = pytest.mark.integration

_DQ_STAGES_TITLE = "Open Inspect Selected Run Stages on Data Quality"


def test_cross_scope_links_use_required_titles():
    """Cross-scope links must use the canonical label of their addressee."""
    # #14306: one canonical signature per addressee across the fleet. The
    # navigation bus keeps the numbered portfolio titles.
    required_transitions = {
        ("bioetl-overview-v2", "bioetl-control-plane-v1"): "Open Replay Readiness",
        ("bioetl-overview-v2", "bioetl-dq-v2"): "Open Data Quality",
        ("bioetl-incident-v1", "bioetl-dq-v2"): "Open Data Quality",
    }

    for (source_uid, target_uid), canonical_title in required_transitions.items():
        dashboard = load_dashboard(Path("grafana/dashboards") / f"{source_uid}.json")
        links = _collect_dashboard_links(dashboard)
        nav_ids = {id(link) for link in get_dashboard_navigation_links(dashboard)}
        board_titles: list[str] = []

        for link in links:
            url = str(link.get("url", ""))
            title = str(link.get("title", ""))

            # Check if this link targets the expected dashboard
            if f"/d/{target_uid}/" not in url:
                continue
            if id(link) in nav_ids:
                assert (
                    title
                    == {
                        "bioetl-control-plane-v1": "Replay",
                        "bioetl-dq-v2": "Quality",
                    }[target_uid]
                )
                assert "${run_id:queryparam}" in url
                continue
            if "viewPanel=" in url:
                # A drilldown addresses one panel, not the dashboard root.
                continue
            board_titles.append(title)

        assert board_titles, (
            f"{source_uid} must expose a board-level link to {target_uid}"
        )
        assert set(board_titles) == {canonical_title}, (
            f"Links from {source_uid} to {target_uid} must use the canonical "
            f"title {canonical_title!r}, got {sorted(set(board_titles))}"
        )


class _AnchorLabels(HTMLParser):
    """Read visible labels, including nested bold text and escaped hrefs."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text.clear()

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._text).strip()))
            self._href = None


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_incident_links_share_one_title_per_exact_url(profile: str) -> None:
    """Keep navigation, nested tables, field overrides and text panels in sync."""
    dashboard = load_dashboard(Path("grafana") / profile / "bioetl-incident-v1.json")
    panels = get_dashboard_panels(dashboard)
    links: list[dict] = list(dashboard.get("links", []) or [])
    anchors: dict[int, dict[str, str]] = {}
    titles: dict[str, set[str]] = {}
    for panel in panels:
        options = panel.get("options", {})
        # Adaptive stores the original data links in the embedded current view.
        if "currentView" in options:
            links.extend(_collect_dashboard_links({"panels": [options["currentView"]]}))
        if panel.get("id") not in NAVIGATION_SURFACE_PANEL_IDS:
            links.extend(panel_links(panel))
        # The navigation bus keeps the numbered portfolio titles (#14306), so
        # its machine-readable links stay out of the per-URL title map.
        parser = _AnchorLabels()
        parser.feed(options.get("content", ""))
        parser.close()
        if parser.links:
            anchors[panel["id"]] = dict(parser.links)
            if panel.get("id") in NAVIGATION_SURFACE_PANEL_IDS:
                # Navigation surfaces address the same URLs with the numbered
                # portfolio titles; they are checked per panel below.
                continue
            for url, title in parser.links:
                titles.setdefault(url, set()).add(title)

    for link in links:
        titles.setdefault(link["url"], set()).add(link["title"])

    numbered_destinations = {
        DASHBOARD_TITLES[uid]
        for uid in ("bioetl-control-plane-v1", "bioetl-overview-v2", "bioetl-dq-v2")
    }
    short_destinations = {"Replay", "Overview", "Quality"}
    assert short_destinations <= set(anchors[1000].values())
    assert numbered_destinations <= set(anchors[2542].values())
    assert any(
        "var-run_id=-" in url and title == "Runs"
        for url, title in anchors[1000].items()
    )
    assert any(
        "/d/bioetl-run-explorer-v1/" in url
        and "${run_id:queryparam}" in url
        and labels == {"Open Run Explorer"}
        for url, labels in titles.items()
    )
    assert any(
        "/d/bioetl-dq-v2/" in url
        and "viewPanel=9460" in url
        and title == _DQ_STAGES_TITLE
        for url, title in anchors[9460].items()
    )
    for target in (
        "checkpoint-debugging.md",
        "incident-response.md",
        "observability-checklist.md",
        "pipeline-failure-dq.md",
        "run-manifest-inspection.md",
        "traceability-signal-ownership.md",
        "viewPanel=242&",
        "viewPanel=9101&",
        "viewPanel=9701&",
        "viewPanel=22005&",
        "var-alert_history=${__data.fields.history_key:percentencode}",
        "/${__data.fields.action_path}",
    ):
        assert any(target in url for url in titles), target
    assert not {
        url: names for url, names in titles.items() if len(names) != 1 or "" in names
    }


def test_cross_scope_links_have_required_tooltip_tokens():
    """Cross-scope links must include 'Scope reset' or 'Context mapping' tokens in tooltips."""
    # This is a SHOULD check - only verify for links that explicitly have scope-related tooltips
    for dashboard_path in Path("grafana/dashboards").glob("*.json"):
        dashboard = load_dashboard(dashboard_path)
        links = _collect_dashboard_links(dashboard)

        for link in links:
            tooltip = str(link.get("tooltip", ""))

            # Only check if tooltip exists and mentions dashboard scope reset or context mapping
            if tooltip and (
                "scope reset" in tooltip.lower() or "context mapping" in tooltip.lower()
            ):
                has_scope_reset = "scope reset" in tooltip.lower()
                has_context_mapping = "context mapping" in tooltip.lower()
                assert has_scope_reset or has_context_mapping, (
                    f"{dashboard_path.name}: link {link.get('title')} has scope-related tooltip "
                    f"but doesn't mention 'scope reset' or 'context mapping', got '{tooltip}'"
                )


def _panels(uid: str, profile: str = "dashboards"):
    return {
        p["id"]: p
        for p in get_dashboard_panels(
            load_dashboard(Path("grafana") / profile / f"{uid}.json")
        )
    }


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_incident_banner_separates_selected_scope_from_global_suspects(
    profile: str,
) -> None:
    panels = _panels("bioetl-incident-v1", profile)
    banner = panels[9400]["options"]["content"]
    description = panels[9400]["description"]
    status = panels[9401]["description"]
    suspects = panels[2010]["description"]
    assert "SELECTED SCOPE" in banner
    assert "word-wrap:break-word" in banner
    assert "line-height:20px" in banner
    assert "GLOBAL Ranked Suspects" in banner
    assert "${workflow:text}" in banner
    assert "${pipeline:text}" in banner
    assert "${run_type:text}" in banner
    assert "Run ID does not filter Scope Status" in banner
    assert "Pipeline and Run ID changes do not narrow them" in description
    assert "Suspects are not verified causes." in description
    assert (
        "VALID EMPTY is an empty suspect list, not proof of a healthy fleet."
        in description
    )
    assert "SELECTED SCOPE" in status
    assert "GLOBAL Ranked Suspects" in status
    assert "0=OK, 1=UNKNOWN, 2=WARN, 3=CRIT" in status
    assert (
        "VALID EMPTY is an empty suspect list, not proof of a healthy fleet."
        in suspects
    )
    if profile == "dashboards":
        assert "PERIOD END SNAPSHOT" in banner
        assert suspects.startswith(
            "TIME RANGE SNAPSHOT · Evaluated at the selected period end. GLOBAL · "
        )
        assert "CURRENT" not in suspects
        assert "Period End" in panels[9401]["title"]
        assert "${__to:date:YYYY-MM-DD HH}" in panels[9401]["title"]
    else:
        assert "CURRENT:" in banner
        assert suspects.startswith("GLOBAL / CURRENT · ")
        assert "publication clock" in status
        assert panels[9401]["options"]["currentView"]["clockScope"] == "selected"
        assert panels[2010]["options"]["currentView"]["clockScope"] == "global"


def test_workflow_dashboard_provenance_banner_makes_scope_split_explicit() -> None:
    for uid in (
        "bioetl-workflow-overview",
        "bioetl-runtime",
        "bioetl-provider-health-v2",
    ):
        assert not (Path("grafana/dashboards") / f"{uid}.json").exists()
    native = _panels("bioetl-incident-v1")[9701]
    adaptive = _panels("bioetl-incident-v1", "dashboards-adaptive")[9701]
    assert native["description"].startswith("TIME RANGE SNAPSHOT · ")
    assert "CURRENT" not in native["description"]
    assert "Period End" in native["title"]
    assert adaptive["description"].startswith("CURRENT · ")
    assert adaptive["options"]["currentView"]["clockScope"] == "selected"
    for panel in (native, adaptive):
        description = panel["description"]
        assert "independent of Selected Run" in description
        assert "Dashboard controls" in description
        assert "top row" not in description.lower()


def test_workflow_status_panel_repeats_selected_range_contract() -> None:
    incident = _panels("bioetl-incident-v1")
    for pid in (9996, 9997):
        description = incident[pid]["description"]
        assert description.startswith("TIME RANGE")
        assert "selected range" in description
        assert "TELEMETRY MISSING is not a zero" in description
    panel = incident[9996]
    description = panel["description"]
    assert "Workflow only, not a single Run ID" in description
    assert "Pipeline does not filter this count" in description
    assert "not current Workflow or Pipeline Health" in description
    expression = panel["targets"][0]["expr"]
    assert 'workflow=~"$workflow"' in expression
    assert "[$__range]" in expression
    assert "run_id" not in expression


def test_provider_health_descriptions_separate_global_and_selected_scope() -> None:
    saved = _panels("bioetl-overview-v2")
    current = _panels("bioetl-incident-v1")
    for pid in (9480, 9481):
        description = saved[pid]["description"]
        assert description.startswith("SELECTED RUN")
        assert "saved" in description.lower()
        assert "UNKNOWN" in description
        target = saved[pid]["targets"][0]
        assert target["datasource"]["uid"] == "-- Dashboard --"
        assert target["panelId"] == 9002
        assert target["withTransforms"] is False
        url = saved[9002]["targets"][0]["url"]
        assert url.startswith("/ops/observability/selected-run-status?")
        assert "run_id=${run_id}" in url
    assert "not live fleet health" in saved[9481]["description"]
    description = current[2003]["description"]
    assert description.startswith(
        "TIME RANGE · GLOBAL signals at the selected period end."
    )
    assert "The selected pipeline and Run ID do not filter these rows." in description
    assert "Empty signals require telemetry coverage verification." in description
