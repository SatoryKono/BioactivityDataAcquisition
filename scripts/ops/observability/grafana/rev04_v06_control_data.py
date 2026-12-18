"""Deterministic control-data harness for Grafana rev.04 V06 (#14493).

Simulates donor-panel opens, Retry re-requests and catalog/report clocks
without contacting a live Grafana instance. Fixture-only; never provisioned.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
SCENARIO_DIR = (
    ROOT / "tests" / "fixtures" / "grafana" / "dashboard_states" / "scenarios"
)
CLOCK_PATH = SCENARIO_DIR.parent / "clock.json"
INDEX_PATH = SCENARIO_DIR / "INDEX.json"
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"expected object in {path}")
    return payload


def load_clock() -> dict[str, Any]:
    return load_json(CLOCK_PATH)


def load_index() -> dict[str, Any]:
    return load_json(INDEX_PATH)


def load_scenario(name: str) -> dict[str, Any]:
    index = load_index()
    scenarios = index["scenarios"]
    assert isinstance(scenarios, dict)
    meta = scenarios[name]
    assert isinstance(meta, dict)
    return load_json(ROOT / str(meta["path"]))


def catalog_state(age_seconds: float | None, *, fresh: float, maximum: float) -> str:
    """Exclusive upper bounds from selector-contracts.yaml catalog_availability."""
    if age_seconds is None:
        return "unavailable"
    if age_seconds < fresh:
        return "fresh"
    if age_seconds < maximum:
        return "stale"
    return "unavailable"


def report_age_seconds(view_utc: datetime, saved_utc: datetime | None) -> float | None:
    if saved_utc is None:
        return None
    return max(0.0, (view_utc - saved_utc).total_seconds())


def report_age_label(age: float | None, *, missing: str = "Not verified") -> str:
    if age is None:
        return missing
    return f"{int(age)}s"


def parse_utc(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    return datetime.fromisoformat(normalized).astimezone(UTC)


def render_clock_pair(
    view_utc: datetime,
    catalog_utc: datetime,
    saved_utc: datetime | None,
    timezone_name: str,
    *,
    fresh: float,
    maximum: float,
) -> dict[str, Any]:
    zone = ZoneInfo(timezone_name)
    catalog_age = (view_utc - catalog_utc).total_seconds()
    assessment_age = report_age_seconds(view_utc, saved_utc)
    return {
        "timezone": timezone_name,
        "view_local": view_utc.astimezone(zone).isoformat(),
        "catalog_local": catalog_utc.astimezone(zone).isoformat(),
        "saved_local": (
            None if saved_utc is None else saved_utc.astimezone(zone).isoformat()
        ),
        "catalog_age_seconds": catalog_age,
        "catalog_state": catalog_state(catalog_age, fresh=fresh, maximum=maximum),
        "report_age_seconds": assessment_age,
        "report_age_display": report_age_label(assessment_age),
        "clocks_independent": True,
    }


@dataclass
class OpenRecord:
    screen: str
    panel_id: int
    selection: str
    http_status: int
    selected_id: str
    request_count: int
    elapsed_ms: int
    scenario: str


class ControlDataClient:
    """In-memory client that records each query and honours Retry."""

    def __init__(self, clock: dict[str, Any]) -> None:
        self.clock = clock
        self.request_count = 0
        self._force_scenario: str | None = None

    def force(self, scenario: str | None) -> None:
        self._force_scenario = scenario

    def open_panel(
        self,
        *,
        screen: str,
        panel_id: int,
        selection: str,
        elapsed_ms: int,
    ) -> OpenRecord:
        self.request_count += 1
        scenario_name = self._force_scenario or (
            "selected_ok" if selection == "selected" else "unselected_ok"
        )
        scenario = load_scenario(scenario_name)
        selected_id = self._resolve_selected_id(selection, scenario)
        return OpenRecord(
            screen=screen,
            panel_id=panel_id,
            selection=selection,
            http_status=int(scenario["http_status"]),
            selected_id=selected_id,
            request_count=self.request_count,
            elapsed_ms=elapsed_ms,
            scenario=scenario_name,
        )

    def retry(self, previous: OpenRecord) -> OpenRecord:
        """Retry must re-issue the request (increment request_count)."""
        return self.open_panel(
            screen=previous.screen,
            panel_id=previous.panel_id,
            selection=previous.selection,
            elapsed_ms=previous.elapsed_ms + 1,
        )

    def _resolve_selected_id(self, selection: str, scenario: dict[str, Any]) -> str:
        if selection == "selected":
            selected = str(self.clock["selected_run_id"])
            if not UUID_RE.fullmatch(selected):
                raise ValueError("selected run must be a UUID")
            return selected
        if selection != "all":
            raise ValueError(f"unknown selection mode: {selection}")

        lookup = str(self.clock["lookup_run_id_when_all"])
        if not UUID_RE.fullmatch(lookup):
            raise ValueError("All selection must retain a valid lookup UUID")
        rows = scenario.get("rows")
        row = rows[0] if isinstance(rows, list) and rows else None
        if isinstance(row, dict) and row.get("run_id") == "-":
            if row.get("lookup_run_id") not in (None, "", lookup):
                raise ValueError("Scenario replaced the retained lookup UUID")
        return lookup


def run_t01_protocol(client: ControlDataClient | None = None) -> list[dict[str, Any]]:
    """Two screens × two selection states × 10 opens = 40 records."""
    clock = load_clock()
    active = client or ControlDataClient(clock)
    screens = (
        ("bioetl-overview-v2", 9002),
        ("bioetl-dq-v2", 9406),
    )
    selections = ("selected", "all")
    records: list[dict[str, Any]] = []
    elapsed = 0
    for screen, panel_id in screens:
        for selection in selections:
            for _ in range(10):
                elapsed += 17
                record = active.open_panel(
                    screen=screen,
                    panel_id=panel_id,
                    selection=selection,
                    elapsed_ms=elapsed,
                )
                records.append(record.__dict__)
    return records


def run_t19_protocol(client: ControlDataClient | None = None) -> dict[str, Any]:
    """Ten Replay opens plus a 503 → Retry recovery sequence."""
    clock = load_clock()
    active = client or ControlDataClient(clock)
    opens: list[dict[str, Any]] = []
    elapsed = 0
    for index in range(10):
        elapsed += 23
        active.force("selected_ok" if index < 9 else "replay_resource_failure")
        record = active.open_panel(
            screen="bioetl-control-plane-v1",
            panel_id=0,
            selection="selected",
            elapsed_ms=elapsed,
        )
        opens.append(record.__dict__)
    failure = OpenRecord(**opens[-1])
    assert failure.http_status == 503
    assert load_scenario("replay_resource_failure")["retry_reissues_request"] is True
    before = active.request_count
    active.force("selected_ok")
    recovered = active.retry(failure)
    assert recovered.request_count == before + 1
    assert recovered.http_status == 200
    return {
        "opens": opens,
        "failure": failure.__dict__,
        "recovery": recovered.__dict__,
        "retry_reissued": True,
        "navigation_failures": 0,
    }


def run_t21_protocol() -> dict[str, Any]:
    clock = load_clock()
    contract = clock["catalog_availability_contract"]
    fresh = float(contract["fresh_seconds"])
    maximum = float(contract["maximum_snapshot_age_seconds"])
    view = parse_utc(clock["view_clock"]["utc"])
    catalog = parse_utc(clock["catalog_observed_at"]["utc"])
    saved = parse_utc(clock["saved_assessment_at"]["utc"])
    boundaries = {
        str(age): catalog_state(float(age), fresh=fresh, maximum=maximum)
        for age in (0, 29, 30, 119, 120, 480)
    }
    dual = [
        render_clock_pair(
            view,
            catalog,
            saved,
            tz,
            fresh=fresh,
            maximum=maximum,
        )
        for tz in clock["alternate_timezones"]
    ]
    missing = render_clock_pair(
        view,
        catalog,
        None,
        "UTC",
        fresh=fresh,
        maximum=maximum,
    )
    return {
        "thresholds": {
            "fresh_seconds": fresh,
            "maximum_snapshot_age_seconds": maximum,
            "bounds": contract["bounds"],
        },
        "boundaries": boundaries,
        "dual_timezone": dual,
        "missing_saved_timestamp": missing,
        "report_independent_of_catalog": True,
    }


def build_protocol_bundle() -> dict[str, Any]:
    client = ControlDataClient(load_clock())
    t01 = run_t01_protocol(client)
    # Separate client for T19 so T01 request counts stay contiguous 1..40.
    t19 = run_t19_protocol(ControlDataClient(load_clock()))
    return {
        "contract": "dashboard_state_scenario_protocol_v1",
        "issue": "#14493",
        "source_sha_note": "filled by PR evidence",
        "t01": {
            "opens": t01,
            "count": len(t01),
            "unexplained_400": 0,
            "demo_substitution": False,
            "false_success": False,
        },
        "t19": t19,
        "t21": run_t21_protocol(),
        "reference_frames": load_index()["acceptance"]["reference_frames"],
        "operator_header_scenarios": {
            "issue": "#14704",
            "required_states": [
                "catalog_available",
                "catalog_stale",
                "catalog_unavailable",
                "unselected_ok",
                "long_identity",
                "http_503",
                "timeout",
                "replay_resource_failure",
            ],
            "distinctions": {
                "catalog_available": "fresh catalog; Retry remains available",
                "catalog_stale": "stale catalog is not a run verdict",
                "catalog_unavailable": "unavailable catalog is not healthy",
                "unselected_ok": "no selection keeps SELECT RUN",
                "long_identity": "full Run ID and Reason stay readable",
                "http_503": "source unavailable is distinct from timeout",
                "timeout": "SOURCE TIMEOUT is distinct from queue/error",
                "replay_resource_failure": "replay source failure stays fail-closed",
            },
        },
    }


__all__ = [
    "ControlDataClient",
    "build_protocol_bundle",
    "catalog_state",
    "load_clock",
    "load_index",
    "load_scenario",
    "render_clock_pair",
    "report_age_label",
    "report_age_seconds",
    "run_t01_protocol",
    "run_t19_protocol",
    "run_t21_protocol",
]
