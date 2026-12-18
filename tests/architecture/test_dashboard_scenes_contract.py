"""Architecture contracts for optional ADR-053 Scenes delivery."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from scripts.engineering.qa.report_dashboard_scenes_parity import build_payload

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "grafana/plugins/bioetl-scenes-app"
ROUTES = PLUGIN / "src/routes/routes.json"
PARITY = PLUGIN / "docs/scenes-parity-ledger.json"
RENDER_ROOT = ROOT / "reports/observability/scenes-baseline"

type JsonObject = dict[str, Any]


def _json(path: Path) -> JsonObject:
    """Load a generated Grafana contract at the dynamic JSON boundary."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return cast(JsonObject, payload)


def test_scenes_package_is_optional_read_only_app_boundary() -> None:
    plugin = _json(PLUGIN / "src/plugin.json")
    contract = _json(ROUTES)

    assert plugin["type"] == "app"
    assert plugin["id"] == "bioetl-scenes-app"
    assert contract["read_only"] is True
    assert contract["hidden_datasources"] == []
    assert contract["write_actions"] == []
    assert not (PLUGIN / "pkg").exists()
    assert not (PLUGIN / "Magefile.go").exists()
    monitoring_compose = (ROOT / "docker-compose.monitoring.yml").read_text(
        encoding="utf-8"
    )
    assert "bioetl-scenes-app" not in monitoring_compose
    provisioner = (ROOT / "grafana/provisioning/dashboards/bioetl.yaml").read_text(
        encoding="utf-8"
    )
    assert "/var/lib/grafana/dashboards" in provisioner


def test_six_routes_keep_five_current_json_fallback_uids() -> None:
    contract = _json(ROUTES)
    routes = contract["routes"]
    assert isinstance(routes, list)
    assert len(routes) == 6
    uids = {
        uid
        for route in routes
        for uid in route["compatibilityUids"]  # type: ignore[index]
    }
    assert uids == {
        "bioetl-control-plane-v1",
        "bioetl-overview-v2",
        "bioetl-dq-v2",
        "bioetl-incident-v1",
        "bioetl-run-explorer-v1",
    }
    shipped = {
        _json(path)["uid"] for path in (ROOT / "grafana/dashboards").glob("*.json")
    }
    assert uids == shipped
    for route in routes:
        assert len(route["decisionObjects"]) <= 5  # type: ignore[index]
        assert route["dominantLocalization"]  # type: ignore[index]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_routes_reference_existing_panels_on_their_own_boards(profile: str) -> None:
    def panel_ids(items: list[JsonObject]) -> set[int]:
        ids = set()
        for item in items:
            ids.add(item["id"])
            ids.update(panel_ids(item.get("panels", [])))
        return ids

    boards = {}
    for path in (ROOT / "grafana" / profile).glob("bioetl-*.json"):
        board = _json(path)
        boards[board["uid"]] = panel_ids(board["panels"])
    for route in _json(ROUTES)["routes"]:
        available = set().union(*(boards[uid] for uid in route["compatibilityUids"]))
        assert route["primaryPanelIds"]
        assert set(route["primaryPanelIds"]) <= available, route["slug"]


def test_committed_scenes_parity_ledger_matches_live_dashboards() -> None:
    assert _json(PARITY) == build_payload()
    summary = _json(PARITY)["summary"]
    assert summary["parity_status"] == "pass"  # type: ignore[index]
    assert summary["run_id_prometheus_violations"] == []  # type: ignore[index]
    assert summary["hidden_datasources"] == []  # type: ignore[index]
    assert summary["write_actions"] == []  # type: ignore[index]
    assert summary["route_primary_binding_count"] == 17  # type: ignore[index]
    assert summary["route_primary_route_count"] == 6  # type: ignore[index]
    assert summary["missing_route_primary_bindings"] == []  # type: ignore[index]
    assert "timezone" in _json(PARITY)["context_contract"]["allow_list"]  # type: ignore[index]


@pytest.mark.generated_artifact
@pytest.mark.parametrize(
    ("group", "theme", "width", "height"),
    [
        ("1024-dark", "dark", 1024, 768),
        ("1024-light", "light", 1024, 768),
        ("1600-dark", "dark", 1600, 900),
        ("1600-light", "light", 1600, 900),
    ],
)
def test_historical_seven_uid_fallback_capture_is_terminal_and_responsive(
    group: str,
    theme: str,
    width: int,
    height: int,
) -> None:
    manifest_path = RENDER_ROOT / group / "render-manifest.json"
    if not manifest_path.exists():
        pytest.skip(
            "Historical live-render artifact is unavailable; browser acceptance is not proven"
        )
    manifest = _json(manifest_path)
    requested = manifest["requested"]
    terminal = manifest["terminal_state_validation"]
    dashboards = manifest["dashboards"]

    assert requested["theme"] == theme  # type: ignore[index]
    assert requested["viewport"] == {  # type: ignore[index]
        "width": width,
        "height": height,
    }
    assert requested["capture_surface"] == "full"  # type: ignore[index]
    assert manifest["expand_collapsed_rows"] is True
    assert terminal["status"] == "ok"  # type: ignore[index]
    # Immutable pre-cutover capture validates its original scope, not current deployment.
    assert len(dashboards) == 7  # type: ignore[arg-type]
    assert all(  # type: ignore[union-attr]
        value == "ok"
        for value in terminal["dashboards"].values()  # type: ignore[index]
    )
