#!/usr/bin/env python3
"""Question-driven Incident detail groups with stable panel IDs.

The generator assigns every fleet panel to exactly one collapsed topic.
Each topic can load independently of the other fleet panels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FLEET_PARENT_ROW_ID = 8808


@dataclass(frozen=True)
class FleetRowTheme:
    """One themed shelf of the Incident fleet."""

    row_id: int
    title: str
    description: str
    panel_ids: tuple[int, ...]


FLEET_ROW_THEMES: tuple[FleetRowTheme, ...] = (
    FleetRowTheme(
        row_id=8808,
        title="Inspect Fleet Outcomes & Provider Alerts",
        description=(
            "Fleet run and workflow outcomes, accounting, and provider, data-quality, "
            "and control-plane alert conditions across the selected scope."
        ),
        panel_ids=(
            18940,
            9101,
            9463,
            207,
            239,
            205,
            230,
            9996,
            236,
            9997,
            241,
            2542,
            240,
            9991,
            4,
            5,
            6,
            259,
            908,
        ),
    ),
    FleetRowTheme(
        row_id=8813,
        title="Inspect Fleet Stages, Errors & Blockers",
        description=(
            "Runtime blocker diagnostics, stage progress, backlog, expectedness, "
            "and runtime errors across the selected scope."
        ),
        panel_ids=(242, 2460, 238, 2541, 237, 16, 21, 256, 9105, 243, 220),
    ),
    FleetRowTheme(
        row_id=8811,
        title="Inspect Fleet Replay, Manifests & Lineage",
        description=(
            "Manifest persistence, compatibility, lineage, replay blockers, "
            "checkpoint outcomes, and ledger signals for the fleet."
        ),
        panel_ids=(
            122,
            137,
            1,
            3,
            104,
            138,
            120,
            132,
            131,
            112,
            891,
            892,
            893,
            2,
            130,
            133,
            121,
            134,
            135,
            8805,
            8807,
            105,
            106,
        ),
    ),
    FleetRowTheme(
        row_id=8815,
        title="Inspect Fleet Storage, Process & Audit",
        description=(
            "Data age, storage operations, process signals, and audit writes/reads "
            "by outcome and latency across the fleet."
        ),
        panel_ids=(
            7,
            8804,
            136,
            2461,
            2543,
            8806,
            209,
            101,
            210,
            102,
            103,
            111,
            107,
            108,
            109,
            110,
        ),
    ),
)

FLEET_ROW_IDS: tuple[int, ...] = tuple(theme.row_id for theme in FLEET_ROW_THEMES)
RETIRED_FLEET_ROW_IDS: tuple[int, ...] = (8812, 8814, 8816, 8817)

_THEME_BY_PANEL_ID: dict[int, int] = {
    panel_id: theme.row_id for theme in FLEET_ROW_THEMES for panel_id in theme.panel_ids
}


def fleet_theme_for_panel(panel_id: int) -> FleetRowTheme | None:
    """Return the theme that owns a panel id, if the fleet owns it."""
    row_id = _THEME_BY_PANEL_ID.get(panel_id)
    if row_id is None:
        return None
    return next(theme for theme in FLEET_ROW_THEMES if theme.row_id == row_id)


def partition_fleet_children(
    children: list[object],
) -> dict[int, list[dict[str, Any]]]:
    """Split fleet children into their themed rows, preserving panel order."""
    buckets: dict[int, list[dict[str, Any]]] = {
        theme.row_id: [] for theme in FLEET_ROW_THEMES
    }
    unassigned: list[int] = []
    for child in children:
        if not isinstance(child, dict):
            continue
        panel_id = child.get("id")
        row_id = _THEME_BY_PANEL_ID.get(panel_id) if isinstance(panel_id, int) else None
        if row_id is None:
            unassigned.append(panel_id if isinstance(panel_id, int) else -1)
            continue
        buckets[row_id].append(child)
    if unassigned:
        raise SystemExit(
            "bioetl-runtime: unclassified fleet panels "
            f"{sorted(unassigned)} — add them to a theme in _incident_fleet_rows.py"
        )
    return buckets
