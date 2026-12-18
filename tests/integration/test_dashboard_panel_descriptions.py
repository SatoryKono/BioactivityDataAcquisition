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
"""Integration tests for Grafana dashboard panel descriptions."""

import pytest

from scripts.engineering.qa.report_dashboard_inventory import provisioned_service_paths
from scripts.engineering.qa.validate_dashboard_content_contract import DASHBOARD_DIR
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration


def test_panels_have_descriptions():
    """All panels should have non-empty descriptions (where applicable)."""
    # Skip navigation bus panels and other text-only panels
    skip_patterns = [
        "Navigation",
        "Scope",
        "Dashboard Navigation",
        "Known",
    ]
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            # Skip navigation/bus panels and known exception panels
            if any(skip in title for skip in skip_patterns):
                continue
            # Skip text panels (navigation bus, etc.)
            if panel.get("type") == "text":
                continue
            # Skip row panels (containers)
            if panel.get("type") == "row":
                continue
            description = panel.get("description", "")
            assert description, (
                f"{dashboard_path.name}:{title} must have non-empty description"
            )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_all_provisioned_service_panels_have_descriptions(profile: str) -> None:
    """Check service content, including collapsed rows, without operator exemptions."""
    counts = {}
    for path in provisioned_service_paths(DASHBOARD_DIR.with_name(profile)):
        dashboard = load_dashboard(path)
        panels = get_dashboard_panels(dashboard)
        counts[dashboard["uid"]] = len(panels)
        for panel in panels:
            description = panel.get("description")
            assert isinstance(description, str) and description.strip(), (
                f"{profile}/{path.name}:{panel['id']} needs a description"
            )
            assert description.strip() != panel["title"].strip()
    assert counts == {"isFoa0z7k": 14, "UDdpyzz7z": 16}
