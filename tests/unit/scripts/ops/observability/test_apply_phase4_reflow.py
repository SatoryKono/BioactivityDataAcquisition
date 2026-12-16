"""Unit coverage for Phase 4.2/4.3 Incident reflow."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest

from scripts.ops.observability.grafana._incident_fleet_rows import FLEET_ROW_THEMES
from scripts.ops.observability.grafana.apply_phase4_reflow import (
    DOMAINS_HEIGHT,
    DOMAINS_PANEL_ID,
    apply_incident,
    incomplete_bands,
)


pytestmark = pytest.mark.unit

INCIDENT = Path("grafana/dashboards/bioetl-incident-v1.json")


def test_every_themed_fleet_row_keeps_the_width_fill_rule() -> None:
    """The shelf is split into themed rows (#14307); each keeps the F-24 rule."""
    data = json.loads(INCIDENT.read_text(encoding="utf-8"))
    for theme in FLEET_ROW_THEMES:
        row = next(p for p in data["panels"] if p.get("id") == theme.row_id)
        assert row["description"] == theme.description, theme.row_id
        bands: dict[int, int] = defaultdict(int)
        for child in row.get("panels") or []:
            grid = child.get("gridPos") or {}
            bands[int(grid.get("y") or 0)] += int(grid.get("w") or 0)
        assert bands, theme.row_id
        assert set(bands.values()) == {24}, (theme.row_id, dict(bands))


def test_incident_domains_height_matches_limit_field_budget() -> None:
    data = json.loads(INCIDENT.read_text(encoding="utf-8"))

    def walk(panels):
        for panel in panels or []:
            yield panel
            yield from walk(panel.get("panels"))

    domains = next(p for p in walk(data["panels"]) if p.get("id") == DOMAINS_PANEL_ID)
    assert domains["gridPos"]["h"] == DOMAINS_HEIGHT
    limits = [t for t in domains.get("transformations") or [] if t.get("id") == "limit"]
    assert limits and limits[0]["options"]["limitField"] == 6


def test_reflow_is_idempotent() -> None:
    data = json.loads(INCIDENT.read_text(encoding="utf-8"))
    row = next(p for p in data["panels"] if p["id"] == 8817)
    blocker = row["panels"][0]
    assert blocker["id"] == 242
    band_y = blocker["gridPos"]["y"]
    blocker["gridPos"]["w"] = 12
    assert incomplete_bands(data) == [(8817, band_y, 12)]

    first = apply_incident(data)
    assert incomplete_bands(data) == []
    assert first["fleet_bands_adjusted"] == 1
    assert first["domains_height_after"] == DOMAINS_HEIGHT
    assert row["description"] == next(
        theme.description for theme in FLEET_ROW_THEMES if theme.row_id == 8817
    )
    assert apply_incident(data)["fleet_bands_adjusted"] == 0
