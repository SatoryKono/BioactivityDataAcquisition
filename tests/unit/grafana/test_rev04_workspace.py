"""Test the optional Grafana application's model coverage and install boundary."""

import csv
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3] / "grafana"
SITE = ROOT / "rev04"


def test_native_destinations() -> None:
    """Check every panel and row against both full profiles, including hidden panels."""
    actual = set()
    for label, folder in (
        ("Native", "dashboards"),
        ("Adaptive", "dashboards-adaptive"),
    ):
        source = ROOT / folder
        paths = [*source.glob("bioetl-*.json"), *(source / "service").glob("*.json")]
        assert len(paths) == 7
        for path in paths:
            dashboard = json.loads(path.read_text(encoding="utf-8"))
            uid = dashboard["uid"]
            for parent in dashboard["panels"]:
                for panel in (parent, *parent.get("panels", [])):
                    row = "" if panel is parent else str(parent["id"])
                    kind = panel["type"]
                    key = str(panel["id"])
                    link = f"/d/{uid}/"
                    if kind != "row":
                        link += f"?viewPanel={key}"
                    actual.add((label, uid, key, kind, row, link))
    with (SITE / "routes.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))[1:]
    assert len(rows) == len(actual) == 342
    assert set(map(tuple, rows)) == actual


def test_static_entry_and_data_boundary() -> None:
    """Fail on disconnected entry points or accidental design-fixture imports."""
    html = (SITE / "index.html").read_text(encoding="utf-8")
    assert 'src="incident.mjs"' in html
    assert 'href="workspace.css"' in html
    assert html.count("data-route=") >= 7
    css = (SITE / "workspace.css").read_text(encoding="utf-8")
    for weight in (400, 700):
        font = f"Inter-{weight}.woff"
        assert font in css
        assert (SITE / font).read_bytes().startswith(b"wOFF")
    assert "SIL OPEN FONT LICENSE" in (SITE / "OFL.txt").read_text(encoding="utf-8")
    for filename in ("incident.mjs", "views.mjs", "data.mjs", "services.mjs"):
        script = (SITE / filename).read_text(encoding="utf-8")
        assert "innerHTML" not in script
        assert "tests/fixtures" not in script
        assert "BioETL_Grafana_rev04.html" not in script


def test_rev04_http_5xx_percent_is_labeled_for_screen_6() -> None:
    """Pilot screen 6 must show HTTP 5xx as a percent, not a bare share (#14602)."""
    data = (SITE / "data.mjs").read_text(encoding="utf-8")
    services = (SITE / "services.mjs").read_text(encoding="utf-8")
    assert "export function formatHttp5xxPercent" in data
    assert "return number.toFixed(1) + '%'" in data
    assert "return 'N/A'" in data
    assert "formatHttp5xxPercent" in services
    assert "HTTP 5xx %" in services
