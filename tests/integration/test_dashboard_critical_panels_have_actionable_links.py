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
"""Integration tests for critical panel actionable links."""

from pathlib import Path

import pytest
import yaml

from scripts.ops.observability.grafana.dashboard_context_links import (
    CANONICAL_LINK_LABELS,
    DASHBOARD_TITLES,
)
from tests.integration._grafana_test_support import (
    collect_cross_dashboard_links,
    dashboard_target_uid,
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration


def _iter_panel_data_links(panel: dict) -> list[dict]:
    """Extract dataLinks from panel options and fieldConfig."""
    result: list[dict] = []
    options = panel.get("options")
    if isinstance(options, dict):
        links = options.get("dataLinks", [])
        if isinstance(links, list):
            result.extend(link for link in links if isinstance(link, dict))

    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    if isinstance(defaults, dict):
        field_links = defaults.get("links", [])
        if isinstance(field_links, list):
            result.extend(link for link in field_links if isinstance(link, dict))
    return result


def test_p1_p2_panels_have_data_links():
    """P1/P2 operator panels should have dataLinks where applicable."""
    # Definition of P1/P2 panels by title/role
    p1_p2_patterns = {
        "Status",
        "Runtime Status",
        "Current Status",
        "Severity Matrix",
        "Runtime Blockers",
        "Blockers",
        "Top Causes",
    }
    # Skip panels that are trend/summary only
    skip_patterns = ["Trend", "Rate", "Overview", "Outcomes", "Events", "Duration"]
    # Skip workflow-overview entirely (different role - selected-range evidence surface)
    skip_dashboards = ["bioetl-workflow-overview.json"]
    for dashboard_path in get_dashboard_files():
        if dashboard_path.name in skip_dashboards:
            continue
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            if title in p1_p2_patterns:
                # Skip trend/summary panels
                if any(skip in title for skip in skip_patterns):
                    continue
                data_links = _iter_panel_data_links(panel)
                assert len(data_links) >= 1, (
                    f"{dashboard_path.name}:{title} must have at least one dataLink"
                )


def test_runbook_links_follow_canonical_format():
    """Runbook links must use canonical GitHub blob pattern."""
    canonical_prefix = "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/05-operations/runbooks/"
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            for link in _iter_panel_data_links(panel):
                url = link.get("url", "")
                title = link.get("title", "")
                if "runbook" in title.lower():
                    assert url.startswith(canonical_prefix), (
                        f"{dashboard_path.name}:{title} runbook link must use "
                        f"canonical GitHub blob pattern, got {url!r}"
                    )


def test_critical_panels_have_open_target_pattern():
    """Critical panel dashboard links should start with 'Open <target>' pattern."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            # Check for critical panels
            if title in {
                "Status",
                "Runtime Status",
                "Current Status",
                "Runtime Blockers",
                "Blockers",
                "Severity Matrix",
                "Top Causes",
            }:
                data_links = _iter_panel_data_links(panel)
                for link in data_links:
                    link_title = link.get("title", "")
                    # Check if it's a dashboard link
                    url = link.get("url", "")
                    if url.startswith("/d/"):
                        # Allow "Open ", "Inspect ", and "Review " patterns
                        assert link_title.startswith(
                            ("Open ", "Inspect ", "Review ")
                        ), (
                            f"{dashboard_path.name}:{title} dashboard link title "
                            f"must start with 'Open ', 'Inspect ', or 'Review ', got {link_title!r}"
                        )


def test_cross_dashboard_links_use_one_canonical_label_per_addressee():
    """#14306: every addressee has exactly one canonical signature."""
    labels_by_target: dict[str, set[str]] = {}
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for link in collect_cross_dashboard_links(dashboard):
            target = dashboard_target_uid(str(link.get("url", "")))
            assert target is not None
            labels_by_target.setdefault(target, set()).add(str(link.get("title", "")))

    assert labels_by_target, "fleet must expose cross-dashboard board links"
    for target, titles in sorted(labels_by_target.items()):
        expected = CANONICAL_LINK_LABELS.get(target)
        assert expected is not None, f"unknown dashboard addressee {target!r}"
        assert titles == {expected}, (
            f"{target} must use only the canonical label {expected!r}, "
            f"got {sorted(titles)}"
        )


def test_navigation_contract_declares_the_canonical_labels():
    """The shipped contract must publish the canonical label dictionary."""
    contract = yaml.safe_load(
        Path("docs/03-guides/dashboards/contracts/navigation-links.yaml").read_text(
            encoding="utf-8"
        )
    )
    declared = contract["canonical_dashboard_link_labels"]
    assert declared == dict(CANONICAL_LINK_LABELS)
    for uid, title in DASHBOARD_TITLES.items():
        assert CANONICAL_LINK_LABELS[uid] == "Open " + title.partition(". ")[2]
