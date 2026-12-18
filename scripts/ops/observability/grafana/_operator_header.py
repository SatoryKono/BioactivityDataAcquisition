"""Shared operator-header geometry and visible navigation labels (#14698/#14699)."""

from __future__ import annotations

from typing import Any

# Visible bus order is two rows, independent of the numbered portfolio titles.
VISIBLE_NAV_ROWS: tuple[tuple[str, ...], ...] = (
    ("bioetl-run-explorer-v1", "bioetl-overview-v2"),
    (
        "bioetl-control-plane-v1",
        "bioetl-dq-v2",
        "bioetl-incident-v1",
    ),
)
VISIBLE_NAV_LABELS: dict[str, str] = {
    "bioetl-run-explorer-v1": "Runs",
    "bioetl-overview-v2": "Overview",
    "bioetl-control-plane-v1": "Replay",
    "bioetl-dq-v2": "Quality",
    "bioetl-incident-v1": "Incidents",
}

# (x, y, w, h) for the shared header band. Explorer keeps the guide in the
# right rail; the other boards park navigation under the primary answer.
HEADER_GEOMETRY: dict[str, dict[int, tuple[int, int, int, int]]] = {
    "bioetl-run-explorer-v1": {
        1000: (0, 0, 14, 4),
        1: (14, 0, 10, 4),
        3010: (0, 4, 24, 30),
    },
    "bioetl-control-plane-v1": {
        9422: (0, 0, 14, 4),
        1000: (0, 4, 14, 3),
        9400: (14, 0, 10, 7),
    },
    "bioetl-overview-v2": {
        9603: (0, 0, 14, 4),
        1000: (0, 4, 14, 3),
        9604: (14, 0, 10, 7),
    },
    "bioetl-dq-v2": {
        9400: (0, 0, 14, 4),
        1000: (0, 4, 14, 3),
        9402: (14, 0, 10, 7),
    },
    "bioetl-incident-v1": {
        9401: (0, 0, 14, 4),
        1000: (0, 4, 14, 3),
        9400: (14, 0, 10, 7),
    },
}

OPERATOR_HEADER_UIDS = frozenset(HEADER_GEOMETRY)


def visible_nav_label(uid: str, *, fallback: str | None = None) -> str:
    """Return the short visible chip label for a bus destination."""
    if uid in VISIBLE_NAV_LABELS:
        return VISIBLE_NAV_LABELS[uid]
    if fallback:
        return fallback
    raise KeyError(uid)


def header_bottom(uid: str) -> int:
    """Return the first y after the shared header band."""
    return max(y + height for _, y, _, height in HEADER_GEOMETRY[uid].values())


def apply_header_geometry(panels: list[object], *, uid: str) -> None:
    """Stamp the approved header grid without shifting unrelated panels."""
    spec = HEADER_GEOMETRY.get(uid)
    if spec is None:
        return
    by_id = {
        panel.get("id"): panel
        for panel in panels
        if isinstance(panel, dict) and panel.get("id") in spec
    }
    missing = set(spec) - set(by_id)
    if missing:
        raise SystemExit(f"{uid}: missing header panels {sorted(missing)}")
    for panel_id, (x, y, width, height) in spec.items():
        grid = by_id[panel_id].setdefault("gridPos", {})
        if not isinstance(grid, dict):
            raise SystemExit(f"{uid}: panel id={panel_id} missing gridPos")
        grid.update({"x": x, "y": y, "w": width, "h": height})


def shift_root_panels_from(
    panels: list[object],
    *,
    start_y: int,
    delta: int,
    protected_ids: set[int],
) -> None:
    """Move root panels at or below start_y, including nested row children."""
    if not delta:
        return

    def _shift(panel: dict[str, Any]) -> None:
        grid = panel.get("gridPos")
        if isinstance(grid, dict) and isinstance(grid.get("y"), int):
            grid["y"] = int(grid["y"]) + delta
        children = panel.get("panels")
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    _shift(child)

    for panel in panels:
        if not isinstance(panel, dict) or panel.get("id") in protected_ids:
            continue
        grid = panel.get("gridPos")
        if (
            isinstance(grid, dict)
            and isinstance(grid.get("y"), int)
            and int(grid["y"]) >= start_y
        ):
            _shift(panel)
