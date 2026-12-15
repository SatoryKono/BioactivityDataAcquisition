#!/usr/bin/env python3
"""Thematic grouping of the Incident fleet shelf (#14307, DES-011).

One collapsed row used to hold 69 child panels behind a single header, so
expanding it moved the operator across roughly 300 grid rows with no
question-driven grouping. The fleet shelf is therefore split into three
thematic rows.

The panel set is unchanged: every child that the generator owns is listed in
exactly one theme below, and the generator refuses to render a shelf whose
children are not all classified.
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
        title="Fleet run accounting and stage progress",
        description=(
            "CURRENT and TIME RANGE fleet signals about run accounting and stage "
            "progress — not this Run ID. Expand for run status, stage progress, "
            "durations, blockers, errors, records, and workflow outcomes. Each "
            "expanded band's gridPos widths sum to 24 (rev7 §4.2 / F-24)."
        ),
        panel_ids=(
            18940,
            9101,
            2460,
            9463,
            238,
            207,
            239,
            2541,
            237,
            16,
            205,
            230,
            9996,
            236,
            9997,
            21,
            256,
            241,
            2542,
            240,
            9991,
            9105,
            243,
            220,
        ),
    ),
    FleetRowTheme(
        row_id=8811,
        title="Fleet evidence chain: manifest, lineage, replay, ledger",
        description=(
            "CURRENT and TIME RANGE evidence chain across manifest, lineage, "
            "replay, checkpoint, and ledger — not this Run ID. Expand to see why "
            "a run cannot be reconstructed or resumed. Each expanded band's "
            "gridPos widths sum to 24 (rev7 §4.2 / F-24)."
        ),
        panel_ids=(
            891,
            892,
            893,
            120,
            130,
            2,
            133,
            121,
            134,
            135,
            8805,
            8807,
            105,
            106,
            1,
            3,
            104,
            132,
            122,
            137,
            138,
            112,
            131,
        ),
    ),
    FleetRowTheme(
        row_id=8812,
        title="Fleet platform and provider signals",
        description=(
            "CURRENT and TIME RANGE platform and provider signals — not this Run "
            "ID. Expand for provider, control-plane, storage, and audit health "
            "across the whole fleet. Each expanded band's gridPos widths sum to "
            "24 (rev7 §4.2 / F-24)."
        ),
        panel_ids=(
            4,
            5,
            6,
            259,
            908,
            7,
            8804,
            136,
            242,
            2461,
            8806,
            209,
            210,
            101,
            102,
            103,
            111,
            107,
            108,
            109,
            110,
            2543,
        ),
    ),
)

FLEET_ROW_IDS: tuple[int, ...] = tuple(theme.row_id for theme in FLEET_ROW_THEMES)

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
