"""Prepare the existing Prometheus 2.0 Stats plugin dashboard."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

_UID = "UDdpyzz7z"
_P95 = "max by (job) (quantile_over_time(0.95, scrape_duration_seconds[5m]))"
_RELOAD = 'prometheus_config_last_reload_success_timestamp_seconds{job="prometheus"}'
_POOL_METRIC = "prometheus_target_scrape_pool_targets"
_STATES = {4: "DOWN", 3: "MISSING DATA", 2: "SLOW", 1: "EMPTY GROUP", 0: "UP"}


def _pool_counts(selector: str) -> str:
    """Use the scrape-pool label as the job identity."""
    return (
        f"sum by (job) (label_replace({_POOL_METRIC}{{{selector}}},"
        '"job","$1","scrape_job","(.+)"))'
    )


_POOL = _pool_counts('job="prometheus"')


def _timeout_expression(
    verified_timeouts: Mapping[str, float], reload_time: float
) -> str:
    """Prefer the exported timeout and expire fallback when the config changes."""
    observed = "max by (job) (scrape_timeout_seconds > 0)"
    if not verified_timeouts:
        return observed
    if not math.isfinite(reload_time) or reload_time <= 0:
        raise ValueError("Expected the successful Prometheus config reload timestamp")
    groups: dict[float, list[str]] = {}
    for job, value in sorted(verified_timeouts.items()):
        if not job or not math.isfinite(value) or value <= 0:
            raise ValueError("Expected a job name and a positive verified timeout")
        groups.setdefault(value, []).append(re.escape(job))
    terms = []
    for seconds, jobs in sorted(groups.items()):
        matcher = json.dumps("|".join(jobs))
        counts = _pool_counts(f'job="prometheus",scrape_job=~{matcher}')
        terms.append(f"(0 * {counts} + {seconds})")
    fallback = " or ".join(terms)
    guard = (
        f"(min({_RELOAD}) == {reload_time}) and on() "
        f"(max({_RELOAD}) == {reload_time}) and on() "
        '(min(prometheus_config_last_reload_successful{job="prometheus"}) == 1)'
    )
    return f"({observed} or (({fallback}) and on() ({guard})))"


def configure_provisioned_scrapes(dashboard: dict[str, Any]) -> None:
    """Use only observed job limits in the two provisioned scrape panels."""
    if dashboard.get("uid") != _UID:
        raise ValueError("Expected the provisioned Prometheus 2.0 Stats dashboard")
    by_id = {p["id"]: p for p in dashboard["panels"]}
    table, graph = by_id[40], by_id[14]
    observed = _timeout_expression({}, 0)
    # A job-level reference is valid only for a single positive limit.
    # Never use the largest instance's limit to classify another instance.
    timeout = (
        f"(({observed} == min by (job) (scrape_timeout_seconds)) "
        "unless on (job) (count by (job) (up unless on (job, instance) "
        "(scrape_timeout_seconds > 0))))"
    )
    _configure_table(table, timeout)
    table["description"] += (
        " Timeout (s) comes from Prometheus scrapes. Missing or inconsistent "
        "instance limits have no reference. Check the target inventory below."
    )
    _configure_history(graph, timeout, provisioned=True)


def repair_dashboard(
    source: dict[str, Any],
    *,
    verified_timeouts: Mapping[str, float],
    reload_time: float,
) -> dict[str, Any]:
    """Keep plugin ownership and update only the scrape presentation."""
    if source.get("apiVersion") != "dashboard.grafana.app/v1":
        raise ValueError("Expected a native v1 Grafana resource")
    metadata = source["metadata"]
    annotations = metadata.get("annotations", {})
    if (
        metadata.get("name") != _UID
        or not metadata.get("resourceVersion")
        or annotations.get("grafana.app/managedBy") != "plugin"
        or annotations.get("grafana.app/managerId") != "prometheus"
    ):
        raise ValueError(
            "Expected the current plugin/prometheus Prometheus 2.0 Stats resource"
        )

    dashboard = deepcopy(source)
    panels = dashboard["spec"]["panels"]
    by_id = {panel["id"]: panel for panel in panels}
    expected = {40: "table", 14: "timeseries", 37: "stat"}
    if any(
        by_id.get(panel_id, {}).get("type") != kind
        for panel_id, kind in expected.items()
    ):
        raise ValueError("Prometheus 2.0 Stats layout has changed")
    timeout = _timeout_expression(verified_timeouts, reload_time)
    _configure_table(by_id[40], timeout)
    _configure_history(by_id[14], timeout)
    _make_table_rows_visible(panels, by_id[40], by_id[14])
    return dashboard


def _configure_table(panel: dict[str, Any], timeout: str) -> None:
    """Rank failures ahead of unknown, slow, empty and healthy scrape pools."""
    complete = (
        f"(count by (job) (group by (job, instance) (up)) == {_POOL}) and "
        f"(count by (job) (group by (job, instance) (scrape_duration_seconds)) == {_POOL}) and "
        "(count by (job) (group by (job, instance) (up) and on (job, instance) "
        f"group by (job, instance) (scrape_duration_seconds)) == {_POOL}) and {timeout}"
    )
    down = "(min by (job) (up) == 0)"
    missing = (
        f"((({_POOL} > 0) unless ({complete})) or (count by (job) (up) unless {_POOL}))"
    )
    slow = f"({_P95} >= (0.8 * {timeout}))"
    empty = f"({_POOL} == 0)"
    healthy = "(min by (job) (up) == 1)"
    state = " or ".join(
        f"({condition} * 0 + {rank})"
        for rank, condition in zip(
            _STATES, (down, missing, slow, empty, healthy), strict=True
        )
    )
    targets = {target["refId"]: target for target in panel["targets"]}
    targets["A"]["expr"] = state
    targets["B"]["expr"] = _POOL
    targets["C"]["expr"] = _P95
    targets["D"]["expr"] = timeout
    state_properties = next(
        override["properties"]
        for override in panel["fieldConfig"]["overrides"]
        if override["matcher"]["options"] == "State"
    )
    next(prop for prop in state_properties if prop["id"] == "mappings")["value"] = [
        {
            "type": "value",
            "options": {
                str(number): {"text": text} for number, text in _STATES.items()
            },
        }
    ]
    panel["transformations"] = [
        transform
        for transform in panel["transformations"]
        if transform["id"] != "sortBy"
    ] + [{"id": "sortBy", "options": {"sort": [{"field": "State", "desc": True}]}}]
    panel["options"]["sortBy"] = [{"displayName": "State", "desc": True}]
    panel["description"] = (
        "DOWN takes priority. MISSING DATA marks an incomplete observation. "
        "SLOW means p95 reaches 80% of that job's timeout over 5 minutes. "
        "An absent timeout is distinct from a measured zero target count."
    )


def _configure_history(
    panel: dict[str, Any], timeout: str, *, provisioned: bool = False
) -> None:
    """Keep absolute p95 in seconds; add % series only when known limits differ."""
    differing = f"(max({timeout}) > min({timeout}))"
    all_jobs = f"({timeout} or {_POOL} or count by (job) (up) or {_P95})"
    common = (
        f"(max({timeout}) == min({timeout})) and on() "
        f"(count({timeout}) == count({all_jobs}))"
    )
    first = panel["targets"][0]
    # Absolute p95 must stay for every job key, including unknown limits.
    # `unless on() {differing}` dropped the whole left side whenever any
    # known timeouts differed, so jobs without a denominator vanished.
    series = (
        ("A", _P95, "{{job}} p95"),
        ("B", common, "Common timeout"),
        (
            "C",
            f"(100 * {_P95} / {timeout}) and on() {differing}",
            "{{job}} % of timeout",
        ),
        ("D", f"80 * group({differing})", "Slow at 80%"),
    )
    panel["targets"] = [
        {**first, "refId": ref, "expr": expression, "legendFormat": label}
        for ref, expression, label in series
    ]
    if not provisioned:
        panel["title"] = "Scrape p95 and timeout · 5m"
    panel["description"] = (
        "Maximum five-minute per-target p95 by job in seconds is always kept. "
        "Equal, known timeouts appear as one reference in seconds. When known "
        "limits differ, jobs with a known timeout also appear as a percentage "
        "of that timeout on the right axis, with an 80% reference. Jobs without "
        "a known limit stay as absolute seconds only. "
    )
    panel["description"] += (
        "Only observed limits are shown. Check Scrape health for missing values."
        if provisioned
        else "Verified config values expire on reload."
    )
    defaults = panel["fieldConfig"].setdefault("defaults", {})
    defaults["unit"] = "suffix: s"
    custom = defaults.setdefault("custom", {})
    custom["axisLabel"] = "Time (s)"
    panel["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byRegexp", "options": "/(% of timeout|Slow at 80%)/"},
            "properties": [
                {"id": "unit", "value": "percent"},
                {"id": "custom.axisPlacement", "value": "right"},
                {"id": "custom.axisLabel", "value": "Timeout used (%)"},
            ],
        },
        {
            "matcher": {
                "id": "byRegexp",
                "options": "/^(Common timeout|Slow at 80%)$/",
            },
            "properties": [
                {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [8, 5]}},
            ],
        },
    ]


def _make_table_rows_visible(
    panels: list[dict[str, Any]], table: dict, history: dict
) -> None:
    """Give the first row enough room for five targets while preserving lower panels."""
    grid = table["gridPos"]
    extra = max(0, 8 - grid["h"])
    below = grid["y"] + grid["h"]
    for panel in panels:
        if panel["gridPos"]["y"] >= below:
            panel["gridPos"]["y"] += extra
    grid["h"] += extra
    history["gridPos"]["h"] = grid["h"]
