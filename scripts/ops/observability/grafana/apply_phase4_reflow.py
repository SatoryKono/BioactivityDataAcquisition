#!/usr/bin/env python3
"""Apply Grafana Phase 4.2–4.3 layout reflow (rev7 §4.2 / §4.3).

- Incident collapsed fleet rows: fill each y-band so panel widths sum to 24
  (F-24), preserving the groupings and operator-facing descriptions.
- Incident panel 9451: use height 8 at limitField 6 (F-30 / residual №10).

Does not start Docker, touch ``.env``, or inflate tech-debt budgets.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from scripts.ops.observability.grafana._incident_fleet_rows import FLEET_ROW_IDS

ROOT = Path(__file__).resolve().parents[4]
DASH = ROOT / "grafana" / "dashboards"
INCIDENT = DASH / "bioetl-incident-v1.json"
DOMAINS_PANEL_ID = 9451
TARGET_WIDTH = 24
DOMAINS_HEIGHT = 8


def _walk(panels: list[Any] | None):
    for panel in panels or []:
        if isinstance(panel, dict):
            yield panel
            nested = panel.get("panels")
            if isinstance(nested, list):
                yield from _walk(nested)


def _by_id(data: dict[str, Any], panel_id: int) -> dict[str, Any]:
    for panel in _walk(data.get("panels")):
        if panel.get("id") == panel_id:
            return panel
    raise KeyError(panel_id)


def _ordered_band(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[int]]:
    ordered = sorted(items, key=lambda p: int((p.get("gridPos") or {}).get("x") or 0))
    widths = [max(1, int((p.get("gridPos") or {}).get("w") or 1)) for p in ordered]
    return ordered, widths


def _apply_widths(ordered: list[dict[str, Any]], widths: list[int]) -> bool:
    """Write packed ``x``/``w`` values; return whether any panel changed."""
    changed = False
    cursor = 0
    for panel, width in zip(ordered, widths, strict=True):
        gp = panel.setdefault("gridPos", {})
        if gp.get("x") != cursor or gp.get("w") != width:
            gp["x"] = cursor
            gp["w"] = width
            changed = True
        cursor += width
    return changed


def _scaled_widths(widths: list[int]) -> list[int]:
    """Proportionally expand ``widths`` so they sum to ``TARGET_WIDTH``."""
    if len(widths) == 1:
        return [TARGET_WIDTH]
    total = sum(widths)
    scaled = [max(1, round(width * TARGET_WIDTH / total)) for width in widths]
    drift = TARGET_WIDTH - sum(scaled)
    scaled[-1] = max(1, scaled[-1] + drift)
    while sum(scaled) > TARGET_WIDTH and scaled[-1] > 1:
        scaled[-1] -= 1
    while sum(scaled) < TARGET_WIDTH:
        scaled[-1] += 1
    return scaled


def _redistribute_widths(items: list[dict[str, Any]]) -> bool:
    """Scale/fill ``gridPos.w`` so the band sums to 24. Returns True if changed."""
    if not items:
        return False
    ordered, widths = _ordered_band(items)
    if sum(widths) == TARGET_WIDTH:
        return _apply_widths(ordered, widths)
    return _apply_widths(ordered, _scaled_widths(widths))


def reflow_fleet_row(row: dict[str, Any], *, description: str | None = None) -> int:
    """Reflow collapsed fleet children; return number of y-bands adjusted.

    The fleet shelf is split into themed rows (#14307), so each row keeps
    its own description while the width-fill rule stays documented.
    """
    children = [p for p in (row.get("panels") or []) if isinstance(p, dict)]
    by_y: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for panel in children:
        y = int((panel.get("gridPos") or {}).get("y") or 0)
        by_y[y].append(panel)
    adjusted = 0
    for y in sorted(by_y):
        if _redistribute_widths(by_y[y]):
            adjusted += 1
    if description is not None:
        row["description"] = description
    return adjusted


def _fleet_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [panel for panel in data["panels"] if panel.get("id") in FLEET_ROW_IDS]


def apply_incident(data: dict[str, Any]) -> dict[str, int]:
    saved = next(
        (
            panel
            for panel in data["panels"]
            if panel.get("id") in {9450, 2100}
            and any(c.get("id") == DOMAINS_PANEL_ID for c in panel.get("panels", []))
        ),
        None,
    )
    domains = (
        next(
            (
                panel
                for panel in saved.get("panels", [])
                if panel.get("id") == DOMAINS_PANEL_ID
            ),
            None,
        )
        if saved is not None
        else None
    )
    if domains is None:
        raise ValueError(f"panel {DOMAINS_PANEL_ID} missing from row 9450/2100")
    bands = sum(reflow_fleet_row(row) for row in _fleet_rows(data))
    height_before = int((domains.get("gridPos") or {}).get("h") or 0)
    domains.setdefault("gridPos", {})["h"] = DOMAINS_HEIGHT
    return {
        "fleet_bands_adjusted": bands,
        "domains_height_before": height_before,
        "domains_height_after": DOMAINS_HEIGHT,
    }


def incomplete_bands(data: dict[str, Any]) -> list[tuple[int, int, int]]:
    """Return row IDs, y coordinates, and widths for underfilled or overfilled bands."""
    out: list[tuple[int, int, int]] = []
    for row in _fleet_rows(data):
        widths_by_y: dict[int, int] = defaultdict(int)
        for panel in row.get("panels") or []:
            if isinstance(panel, dict):
                grid = panel.get("gridPos") or {}
                widths_by_y[int(grid.get("y") or 0)] += int(grid.get("w") or 0)
        out.extend(
            (row["id"], y, width)
            for y, width in sorted(widths_by_y.items())
            if width != TARGET_WIDTH
        )
    return out


def main() -> int:
    data = json.loads(INCIDENT.read_text(encoding="utf-8"))
    before = incomplete_bands(data)
    stats = apply_incident(data)
    after = incomplete_bands(data)
    INCIDENT.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("Phase 4.2/4.3 Incident reflow")
    print(f"  incomplete bands before: {len(before)} {before[:8]}...")
    print(f"  stats: {stats}")
    print(f"  incomplete bands after: {len(after)} {after}")
    return 0 if not after else 1


if __name__ == "__main__":
    raise SystemExit(main())
