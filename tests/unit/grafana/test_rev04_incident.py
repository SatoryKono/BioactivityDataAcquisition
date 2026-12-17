"""Guard the opt-in Incident Workspace boundary and its provisioned query donors."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PILOT = ROOT / "grafana" / "rev04"


def test_incident_pilot_is_review_only() -> None:
    """The monitoring deployment stays on its existing providers."""
    html = (PILOT / "index.html").read_text(encoding="utf-8")
    script = (PILOT / "incident.mjs").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.monitoring.yml").read_text(encoding="utf-8")
    assert 'src="incident.mjs"' in html
    assert 'href="workspace.css"' in html
    assert "bioetl-rev04" not in compose
    assert "tests/fixtures" not in script
    assert "services.mjs" not in script and "innerHTML" not in script
    for name in ("Inter-400.woff", "Inter-700.woff"):
        assert (PILOT / name).read_bytes().startswith(b"wOFF")
    assert "SIL OPEN FONT LICENSE" in (PILOT / "OFL.txt").read_text(encoding="utf-8")


def test_both_profiles_expose_the_incident_pilot_donors() -> None:
    """Use only the active dashboard queries for the optional presentation."""
    for profile in ("dashboards", "dashboards-adaptive"):
        path = ROOT / "grafana" / profile / "bioetl-incident-v1.json"
        model = json.loads(path.read_text(encoding="utf-8"))
        roots = {panel["id"]: panel for panel in model["panels"]}
        nested = {
            panel["id"] for row in roots.values() for panel in row.get("panels", [])
        }
        assert {22010, 22005, 2006, 2101} <= nested
        for number in (9401, 2010, 2005):
            donor = roots[number]
            targets = donor.get("targets") or donor["options"]["currentView"]["queries"]
            assert targets
            assert all(
                target["instant"] and target["datasource"]["uid"] == "prometheus"
                for target in targets
            )
