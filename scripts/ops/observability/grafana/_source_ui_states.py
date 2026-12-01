"""Distinct source UI labels for selected-run Grafana panels (F-03 / GD-5).

Canonical payload ``verdict`` may stay ``QUERY ERROR``. Operator-facing Status
cells use SOURCE TIMEOUT / SOURCE ERROR / SOURCE QUEUE, while known run
verdicts (OK/WARN/ERROR/INCOMPLETE/…) remain unchanged.
"""

from __future__ import annotations

SOURCE_TIMEOUT = "SOURCE TIMEOUT"
SOURCE_ERROR = "SOURCE ERROR"
SOURCE_QUEUE = "SOURCE QUEUE"
QUERY_ERROR = "QUERY ERROR"
_QUERY_ERROR = QUERY_ERROR

# Operator copy for selected-run descriptions (Overview / Incident / DQ).
SOURCE_FAILURE_COPY = (
    "SOURCE TIMEOUT is a deadline; SOURCE QUEUE is capacity/queue; "
    "SOURCE ERROR is other source failure; known run verdicts stay "
    "OK/WARN/ERROR/INCOMPLETE/UNKNOWN."
)
# Short trailer shared with _document_required_http_evidence (must match).
SOURCE_FAILURE_BRIEF = (
    "SOURCE TIMEOUT / SOURCE QUEUE / SOURCE ERROR if the source failed."
)

# Value-map entries for Status / Overall verdict / check_result_display.
SOURCE_UI_VALUE_MAP: dict[str, dict[str, str]] = {
    SOURCE_TIMEOUT: {"text": SOURCE_TIMEOUT, "color": "orange"},
    SOURCE_QUEUE: {"text": SOURCE_QUEUE, "color": "orange"},
    SOURCE_ERROR: {"text": SOURCE_ERROR, "color": "red"},
    # Legacy raw cells before presentation projection.
    _QUERY_ERROR: {"text": SOURCE_ERROR, "color": "red"},
    "Source unavailable": {"text": SOURCE_ERROR, "color": "red"},
}


def stamp_source_ui_value_map(options: dict[str, object]) -> None:
    """Merge F-03 source UI mappings into a Grafana value-map options dict."""
    for key, value in SOURCE_UI_VALUE_MAP.items():
        options[key] = dict(value)


def jsonata_status_display_expr(verdict_expr: str = "$d.verdict") -> str:
    """JSONata fragment: prefer payload status_display, else reason→label."""
    return (
        f"($exists($d.status_display) and $d.status_display != null "
        f"and $d.status_display != '' ? $d.status_display : "
        f"({verdict_expr} = 'QUERY ERROR' ? "
        f"($d.reason = 'deadline_exceeded' ? '{SOURCE_TIMEOUT}' : "
        f"($d.reason = 'capacity_exhausted' or $d.reason = 'shutting_down' "
        f"? '{SOURCE_QUEUE}' : '{SOURCE_ERROR}')) : "
        f"(($d.domain = 'Workflow' or $d.domain = 'Provider') and "
        f"{verdict_expr} = 'N/A' ? '—' : {verdict_expr})))"
    )
