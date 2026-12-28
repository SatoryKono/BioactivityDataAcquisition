#!/usr/bin/env python3
"""Detect partial Prometheus rule failures that skip metrics without crashing.

Prometheus stays healthy when individual rules fail evaluation or groups miss
iterations — recording series simply stop updating (silent gaps). This checker
queries the live Rules API and evaluation metrics so operators fail closed.

Usage::

    python scripts/ops/observability/check_prometheus_rules_health.py
    python scripts/ops/observability/check_prometheus_rules_health.py \\
        --prometheus-url http://127.0.0.1:9090 --json
    python scripts/ops/observability/check_prometheus_rules_health.py \\
        --expr-parity --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from scripts.engineering.common.repo_paths import REPO_ROOT

DEFAULT_PROMETHEUS_URL = "http://127.0.0.1:9090"
BIOETL_RULE_FILE_HINT = "bioetl"
_RULE_FILE_GLOB = "*.yml"
DEFAULT_RULES_DIR = REPO_ROOT / "grafana" / "prometheus-rules"
EXPR_PARITY_SENTINELS = (
    "bioetl_provider_current_status",
    "bioetl_provider_current_status_info",
    "bioetl_control_plane_telemetry_missing_5m",
    "bioetl_control_plane_current_status_trusted",
    "bioetl_dq_current_status",
    "bioetl_l0_status",
)
NAN_FALLBACK_NEEDLE = "* 0 + 3"
NAN_DIVISION_NEEDLE = "/"


STABILITY_SECONDS = 7200
_RULE_OBSERVATIONS = {
    "iterations": "prometheus_rule_group_iterations_total",
    "missed": "prometheus_rule_group_iterations_missed_total",
    "failures": "prometheus_rule_evaluation_failures_total",
    "evaluation": "prometheus_rule_group_last_evaluation_timestamp_seconds",
    "duration": "prometheus_rule_group_last_duration_seconds",
    "interval": "prometheus_rule_group_interval_seconds",
}
_NOTIFIER_OBSERVATIONS = {
    "sent": "prometheus_notifications_sent_total",
    "errors": "prometheus_notifications_errors_total",
    "dropped": "prometheus_notifications_dropped_total",
    "queue": "prometheus_notifications_queue_length",
    "capacity": "prometheus_notifications_queue_capacity",
    "discovered": "prometheus_notifications_alertmanagers_discovered",
    "started": "process_start_time_seconds",
    "reloaded": "prometheus_config_last_reload_success_timestamp_seconds",
}
type Samples = list[tuple[float, float]]


class ObservationError(ValueError):
    """Static diagnosis safe to display without raw API data."""


def _seconds(value: str) -> int:
    interval = int(value.removesuffix("s"))
    if not value.endswith("s") or interval < 1 or STABILITY_SECONDS % interval:
        raise ObservationError("Unsupported sampling interval")
    return interval


def _expected(root: Path) -> tuple[dict[str, int], dict[str, int]]:
    import yaml

    config = yaml.safe_load((root / "prometheus.yml").read_bytes())
    defaults = config["global"]
    jobs = {
        item["job_name"]: _seconds(
            item.get("scrape_interval", defaults["scrape_interval"])
        )
        for item in config["scrape_configs"]
    }
    groups = {}
    for path in sorted((root / "prometheus-rules").glob(_RULE_FILE_GLOB)):
        for group in yaml.safe_load(path.read_bytes())["groups"]:
            key = f"{path.name};{group['name']}"
            if key in groups:
                raise ObservationError("Duplicate configured group")
            groups[key] = _seconds(
                group.get("interval", defaults["evaluation_interval"])
            )
    if not groups or not jobs or len(jobs) != len(config["scrape_configs"]):
        raise ObservationError("Missing or ambiguous sampling inventory")
    return jobs, groups


def _series(rows: list[dict[str, Any]], label: str = "") -> dict[str, Samples]:
    series = {}
    for row in rows:
        key = row["metric"][label] if label else "singleton"
        if label == "rule_group":
            key = key.rsplit("/", 1)[-1]
        if not key or key in series:
            raise ObservationError(
                "Ambiguous series for the configured single-host topology"
            )
        samples = [(float(t), float(v)) for t, v in row["values"]]
        if not all(
            math.isfinite(t) and math.isfinite(v) and v >= 0 for t, v in samples
        ):
            raise ObservationError("Invalid observation")
        series[key] = samples
    return series


def _window(samples: Samples, interval: int, end: int) -> Samples:
    """Keep the last observation before the window for counter deltas."""
    start = end - STABILITY_SECONDS
    before = [point for point in samples if point[0] <= start]
    current = [point for point in samples if start < point[0] <= end]
    if not before or len(current) != STABILITY_SECONDS // interval:
        raise ObservationError(
            f"Incomplete raw samples ({len(current)}/{STABILITY_SECONDS // interval}, "
            f"baseline available={bool(before)})"
        )
    points = [before[-1], *current]
    if start - points[0][0] > interval or end - points[-1][0] >= interval:
        raise ObservationError("Missing window edge")
    if any(not 0 < b[0] - a[0] <= 1.5 * interval for a, b in pairwise(points)):
        raise ObservationError("Gap in raw samples")
    return points


def _aligned(
    raw: dict[str, Samples], interval: int, end: int
) -> dict[str, list[float]]:
    windows = {name: _window(points, interval, end) for name, points in raw.items()}
    if len({tuple(t for t, _ in points) for points in windows.values()}) != 1:
        raise ObservationError("Scrape timestamps do not match")
    return {name: [v for _, v in points] for name, points in windows.items()}


def _delta(values: list[float]) -> int:
    if any(not v.is_integer() for v in values):
        raise ObservationError("Invalid counter sample")
    if any(b < a for a, b in pairwise(values)):
        raise ObservationError("Counter reset inside the window")
    return int(values[-1] - values[0])


def _group_summary(
    values: dict[str, list[float]], interval: int, end: int
) -> dict[str, Any]:
    attempts = _delta(values["iterations"])
    failures = _delta(values["failures"])
    missed = _delta(values["missed"])
    if any(v != interval for v in values["interval"]):
        raise ObservationError("Unexpected evaluation interval")
    # The same evaluation is normally observed by multiple self-scrapes.
    durations = []
    stamps = values["evaluation"]
    for i, (previous, stamp) in enumerate(pairwise(stamps), start=1):
        if stamp < previous or stamp > end:
            raise ObservationError("Invalid evaluation clock")
        if stamp > previous:
            durations.append(values["duration"][i])
    expected = STABILITY_SECONDS // interval
    p95 = sorted(durations)[math.ceil(0.95 * len(durations)) - 1] if durations else None
    maximum = max(durations, default=0.0)
    return {
        "expected": expected,
        "attempts": attempts,
        "observed": len(durations),
        "missed": missed,
        "failures": failures,
        "interval_s": interval,
        "max_s": maximum if durations else None,
        "p95_s": p95,
        "p95_under_30_percent": p95 is not None and p95 < interval * 0.3,
        "ok": attempts == len(durations) == expected
        and missed == failures == 0
        and maximum < interval
        and end - stamps[-1] < 2 * interval,
    }


def _delivery(values: dict[str, list[float]]) -> dict[str, Any]:
    counts = {k: _delta(values[k]) for k in ("errors", "dropped", "sent")}
    healthy = all(
        n == 1 and length < capacity
        for n, length, capacity in zip(
            values["discovered"], values["queue"], values["capacity"], strict=True
        )
    )
    return {
        **counts,
        "delivery_observed": counts["sent"] > 0,
        "max_queue": max(values["queue"]),
        "last_queue": values["queue"][-1],
        "ok": healthy
        and not counts["errors"]
        and not counts["dropped"]
        and values["queue"][-1] == 0
        and all(len(set(values[k])) == 1 for k in ("started", "reloaded")),
    }


def observe_stability(
    root: Path,
    fetch: Callable[[str, float], dict[str, Any]],
    url: str,
    timeout: float,
    end: int,
) -> dict[str, Any]:
    """Evaluate raw series on (end-7200s, end] in one fixed scrape topology."""
    jobs, groups = _expected(root)
    period = jobs["prometheus"]
    lookback = STABILITY_SECONDS + 2 * max(jobs.values())

    def query(metric: str, label: str = "") -> dict[str, Samples]:
        selector = "up" if metric == "up" else metric + '{job="prometheus"}'
        params = urlencode({"query": f"{selector}[{lookback}s]", "time": end})
        result = fetch(f"{url.rstrip('/')}/api/v1/query?{params}", timeout)
        if (
            result["status"] != "success"
            or result.get("warnings")
            or result["data"]["resultType"] != "matrix"
        ):
            raise ObservationError("Cannot confirm the complete Prometheus response")
        return _series(result["data"]["result"], label)

    targets = query("up", "job")
    samples = {
        name: query(metric, "rule_group") for name, metric in _RULE_OBSERVATIONS.items()
    }
    if targets.keys() != jobs.keys() or any(
        rows.keys() != groups.keys() for rows in samples.values()
    ):
        raise ObservationError(
            "Observed groups or jobs differ from the configured inventory"
        )
    up = {}
    for job, interval in jobs.items():
        try:
            values = _window(targets[job], interval, end)[1:]
        except ObservationError as exc:
            raise ObservationError(f"{job} scrape coverage: {exc}") from exc
        up[job] = {"observed": len(values), "up": sum(v == 1 for _, v in values)}
    timings = {
        group: _group_summary(
            _aligned({k: v[group] for k, v in samples.items()}, period, end),
            interval,
            end,
        )
        for group, interval in groups.items()
    }
    notifications = {
        key: query(metric)["singleton"]
        for key, metric in _NOTIFIER_OBSERVATIONS.items()
    }
    delivery = _delivery(_aligned(notifications, period, end))
    return {
        "start_epoch": end - STABILITY_SECONDS,
        "end_epoch": end,
        "targets": up,
        "groups": timings,
        "notifier": delivery,
        "p95_method": "nearest rank per observed evaluation",
        "ok": all(v["up"] == v["observed"] for v in up.values())
        and all(v["ok"] for v in timings.values())
        and delivery["ok"],
    }


@dataclass(frozen=True)
class RuleIssue:
    group: str
    file: str
    rule: str
    kind: str
    health: str
    last_error: str


@dataclass(frozen=True)
class HealthReport:
    ok: bool
    prometheus_url: str
    bioetl_groups: int
    bioetl_rules: int
    issues: list[RuleIssue]
    evaluation_failures_10m: float | None
    iterations_missed_10m: float | None
    query_errors: list[str]
    expr_parity_checked: bool = False
    expr_parity_skipped: bool = False
    expr_parity_issues: list[str] = field(default_factory=list)
    skipped_unreachable: bool = False
    tracked_rules_sha256: str | None = None
    release_revision: str | None = None
    release_issues: list[str] = field(default_factory=list)


def _fetch_json(url: str, *, timeout: float) -> Any:
    from scripts.engineering.common.repo_paths import ensure_local_http_url

    safe = ensure_local_http_url(url)
    request = Request(safe, headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:  # NOSONAR - local URL gated
        return json.loads(response.read().decode("utf-8"))


def _instant_query(
    prometheus_url: str, query: str, *, timeout: float
) -> tuple[float | None, str | None]:
    params = urlencode({"query": query})
    url = f"{prometheus_url.rstrip('/')}/api/v1/query?{params}"
    try:
        payload = _fetch_json(url, timeout=timeout)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return None, str(exc)
    if payload.get("status") != "success":
        return None, f"query status={payload.get('status')!r}"
    results = (payload.get("data") or {}).get("result") or []
    if not results:
        return 0.0, None
    try:
        value = float(results[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        return None, f"cannot parse query value: {exc}"
    return value, None


def _is_bioetl_group(file_path: str, group_name: str) -> bool:
    haystack = f"{file_path};{group_name}".lower()
    return BIOETL_RULE_FILE_HINT in haystack


def _group_rows(rules_payload: Mapping[str, Any]) -> list[object]:
    data = rules_payload.get("data")
    rows = data.get("groups") if isinstance(data, Mapping) else None
    return rows if isinstance(rows, list) else []


def _iter_bioetl_groups(
    rules_payload: Mapping[str, Any],
) -> Iterator[tuple[str, str, Mapping[str, Any]]]:
    for group in _group_rows(rules_payload):
        if not isinstance(group, Mapping):
            continue
        file_path = str(group.get("file") or "")
        group_name = str(group.get("name") or "")
        if _is_bioetl_group(file_path, group_name):
            yield file_path, group_name, group


def _iter_mapping_rules(group: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    rules = group.get("rules")
    if not isinstance(rules, list):
        return
    yield from (rule for rule in rules if isinstance(rule, Mapping))


def collect_rule_issues(
    rules_payload: Mapping[str, Any],
) -> tuple[list[RuleIssue], int, int]:
    """Return (issues, bioetl_group_count, bioetl_rule_count)."""
    issues: list[RuleIssue] = []
    groups = 0
    rules_n = 0
    for file_path, group_name, group in _iter_bioetl_groups(rules_payload):
        groups += 1
        for rule in _iter_mapping_rules(group):
            rules_n += 1
            issue = _rule_issue_from_payload(
                rule, group_name=group_name, file_path=file_path
            )
            if issue is not None:
                issues.append(issue)
    return issues, groups, rules_n


def _rule_issue_from_payload(
    rule: Mapping[str, Any], *, group_name: str, file_path: str
) -> RuleIssue | None:
    name = str(rule.get("name") or rule.get("alert") or rule.get("record") or "?")
    kind = str(rule.get("type") or ("alerting" if "alert" in rule else "recording"))
    health = str(rule.get("health") or "unknown")
    last_error = str(rule.get("lastError") or "").strip()
    if health.lower() not in {"err", "error"} and not last_error:
        return None
    return RuleIssue(
        group=group_name,
        file=file_path,
        rule=name,
        kind=kind,
        health=health,
        last_error=last_error or health,
    )


def normalize_promql(expr: str) -> str:
    """Compare lexical tokens, ignoring layout/comments but preserving strings.

    This is not algebraic equivalence or syntax validation; promtool retains
    responsibility for syntax. Quoted and raw strings must keep their whitespace
    and hash characters because they can change label matching.
    """
    tokens = re.findall(
        r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`"""
        r"|#[^\r\n]*|\s+|[A-Za-z_][A-Za-z_0-9]*"
        r"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
        r"|==|!=|=~|!~|>=|<=|\S",
        expr,
    )
    return " ".join(
        token for token in tokens if not token.isspace() and not token.startswith("#")
    )


def tracked_rules_bundle_sha256(rules_dir: Path) -> str:
    """Return SHA-256 of tracked Prometheus YAML files in stable path order."""
    digest = hashlib.sha256()
    for path in sorted(rules_dir.glob(_RULE_FILE_GLOB)):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _tracked_file_recording_exprs(path: Path) -> dict[str, list[str]]:
    import yaml

    collected: dict[str, list[str]] = {}
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    groups = payload.get("groups") if isinstance(payload, dict) else None
    if not isinstance(groups, list):
        return collected
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        for rule in _iter_mapping_rules(group):
            name = str(rule.get("record") or "").strip()
            expr = rule.get("expr")
            if not name or not isinstance(expr, str) or not expr.strip():
                continue
            collected.setdefault(name, []).append(normalize_promql(expr))
    return collected


def load_tracked_recording_exprs(rules_dir: Path) -> dict[str, tuple[str, ...]]:
    """Load recording-rule expressions from tracked Prometheus YAML files."""
    collected: dict[str, list[str]] = {}
    for path in sorted(rules_dir.glob(_RULE_FILE_GLOB)):
        for name, expressions in _tracked_file_recording_exprs(path).items():
            collected.setdefault(name, []).extend(expressions)
    return {name: tuple(exprs) for name, exprs in collected.items()}


def collect_live_recording_exprs(
    rules_payload: Mapping[str, Any],
) -> dict[str, tuple[str, ...]]:
    """Collect live recording-rule expressions from /api/v1/rules."""
    collected: dict[str, list[str]] = {}
    for _file_path, _group_name, group in _iter_bioetl_groups(rules_payload):
        for rule in _iter_mapping_rules(group):
            name = str(rule.get("name") or rule.get("record") or "").strip()
            expr = rule.get("query") or rule.get("expr")
            if not name or not isinstance(expr, str) or not expr.strip():
                continue
            collected.setdefault(name, []).append(normalize_promql(expr))
    return {name: tuple(exprs) for name, exprs in collected.items()}


def compare_expr_parity(
    *,
    tracked: Mapping[str, tuple[str, ...]],
    live: Mapping[str, tuple[str, ...]],
    sentinels: tuple[str, ...] = EXPR_PARITY_SENTINELS,
) -> list[str]:
    """Return human-readable mismatches for the sentinel recording suite."""
    issues: list[str] = []
    for name in sentinels:
        tracked_exprs = tuple(sorted(tracked.get(name, ())))
        live_exprs = tuple(sorted(live.get(name, ())))
        if not tracked_exprs:
            issues.append(f"{name}: missing from tracked grafana/prometheus-rules")
            continue
        if not live_exprs:
            issues.append(f"{name}: missing from live /api/v1/rules")
            continue
        if tracked_exprs != live_exprs:
            issues.append(
                f"{name}: live expr drift vs git "
                f"tracked={tracked_exprs!r} live={live_exprs!r}"
            )
        if name == "bioetl_provider_current_status":
            issues.extend(_provider_status_expr_issues(name, live_exprs))
    return issues


def _provider_status_expr_issues(name: str, live_exprs: tuple[str, ...]) -> list[str]:
    joined = " | ".join(live_exprs)
    issues: list[str] = []
    if NAN_FALLBACK_NEEDLE not in joined:
        issues.append(
            f"{name}: live expr missing finite UNKNOWN fallback {NAN_FALLBACK_NEEDLE!r}"
        )
    if NAN_DIVISION_NEEDLE in joined:
        issues.append(
            f"{name}: live expr still contains division "
            "(NaN fallback x*0/x*0 is forbidden)"
        )
    return issues


def _fetch_rule_health(
    prometheus_url: str, *, timeout: float, query_errors: list[str]
) -> tuple[Mapping[str, Any] | None, list[RuleIssue], int, int]:
    try:
        payload = _fetch_json(
            f"{prometheus_url.rstrip('/')}/api/v1/rules", timeout=timeout
        )
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        query_errors.append(f"rules API: {exc}")
        return None, [], 0, 0
    if payload.get("status") != "success":
        query_errors.append(f"rules API status={payload.get('status')!r}")
        return None, [], 0, 0
    issues, groups, rules_n = collect_rule_issues(payload)
    return payload, issues, groups, rules_n


def _evaluation_signals(
    prometheus_url: str, *, timeout: float, query_errors: list[str]
) -> tuple[float | None, float | None]:
    queries = (
        (
            "evaluation_failures",
            "sum(increase(prometheus_rule_evaluation_failures_total"
            '{rule_group=~".*bioetl.*[.]yml;.*"}[10m])) or vector(0)',
        ),
        (
            "iterations_missed",
            "sum(increase(prometheus_rule_group_iterations_missed_total"
            '{rule_group=~".*bioetl.*[.]yml;.*"}[10m])) or vector(0)',
        ),
    )
    values: list[float | None] = []
    for label, query in queries:
        value, error = _instant_query(prometheus_url, query, timeout=timeout)
        values.append(value)
        if error:
            query_errors.append(f"{label} query: {error}")
    return values[0], values[1]


def _duration_seconds(value: str) -> int:
    match = re.fullmatch(r"(\d+)([smh])", value)
    if not match:
        raise ValueError("Unexpected release duration")
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]


def _release_groups(
    manifest: bytes, directory: Path
) -> tuple[str, dict[tuple[str, str], Any]]:
    import yaml

    receipt = json.loads(manifest)
    revision = receipt["revision"]
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid release revision")
    expected = {
        Path(key).name: digest
        for key, digest in receipt["files"].items()
        if re.fullmatch(r"grafana/prometheus-rules/[^/]+\.yml", key)
    }
    paths = {p.name: p for p in directory.glob(_RULE_FILE_GLOB)}
    if not expected or expected.keys() != paths.keys():
        raise ValueError("Release rule file inventory mismatch")
    groups = {}
    for name, path in paths.items():
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected[name]:
            raise ValueError("Release rule digest mismatch")
        for group in yaml.safe_load(raw)["groups"]:
            key = name, group["name"]
            if key in groups or not group["rules"]:
                raise ValueError("Duplicate or empty release group")
            groups[key] = group
    if not groups:
        raise ValueError("Empty release")
    return revision, groups


def _recent_evaluation(row: Mapping[str, Any], now: datetime, interval: int) -> bool:
    stamp = datetime.fromisoformat(row["lastEvaluation"])
    return 0 <= (now - stamp).total_seconds() <= 2 * interval


def _expression_matches(
    expr: str, query: str, prometheus_url: str, timeout: float
) -> bool:
    # Prometheus sorts label matchers and prints e.g. 90s as 1m30s.
    # Use its parser only on differences. Formatting never executes a query.
    if not expr.strip() or not query.strip():
        return False
    if normalize_promql(expr) == normalize_promql(query):
        return True
    result = _fetch_json(
        f"{prometheus_url.rstrip('/')}/api/v1/format_query?{urlencode({'query': expr})}",
        timeout=timeout,
    )
    return result["status"] == "success" and normalize_promql(
        result["data"]
    ) == normalize_promql(query)


def _rule_matches(rule: Mapping[str, Any], live: Mapping[str, Any]) -> bool:
    alert = "alert" in rule
    if alert and (
        live["duration"] != _duration_seconds(rule.get("for", "0s"))
        or live["keepFiringFor"] != _duration_seconds(rule.get("keep_firing_for", "0s"))
        or live["annotations"] != rule.get("annotations", {})
    ):
        return False
    return (
        live["type"] == ("alerting" if alert else "recording")
        and live["name"] == rule["alert" if alert else "record"]
        and live.get("labels", {}) == rule.get("labels", {})
        and live["health"] == "ok"
        and not live.get("lastError")
    )


def _compare_release_group(
    expected: Mapping[str, Any],
    live: Mapping[str, Any],
    now: datetime,
    prometheus_url: str,
    timeout: float,
) -> list[str]:
    name = expected["name"]
    interval = _duration_seconds(expected["interval"])
    if (
        not interval
        or live["interval"] != interval
        or live["limit"] != expected.get("limit", 0)
        or not _recent_evaluation(live, now, interval)
    ):
        return [f"{name}: group settings or last evaluation mismatch"]
    if len(expected["rules"]) != len(live["rules"]):
        return [f"{name}: rule count mismatch"]
    issues = []
    for index, (rule, row) in enumerate(
        zip(expected["rules"], live["rules"], strict=True)
    ):
        if not (
            _rule_matches(rule, row)
            and _recent_evaluation(row, now, interval)
            and _expression_matches(
                str(rule["expr"]), row["query"], prometheus_url, timeout
            )
        ):
            issues.append(
                f"{name}[{index}]: {rule.get('record') or rule.get('alert')} mismatch"
            )
    return issues


def _release_parity(
    manifest: bytes,
    directory: Path,
    payload: Mapping[str, Any] | None,
    prometheus_url: str,
    timeout: float,
) -> tuple[str | None, list[str]]:
    import yaml

    now = datetime.now(UTC)
    try:
        revision, expected = _release_groups(manifest, directory)
        live = {}
        for row in _group_rows(payload or {}):
            key = Path(row["file"]).name, row["name"]
            if key in live:
                return revision, ["Duplicate live rule group"]
            live[key] = row
        if live.keys() != expected.keys():
            return revision, ["Live rule groups differ from release manifest"]
        issues = []
        for key, group in expected.items():
            issues.extend(
                _compare_release_group(group, live[key], now, prometheus_url, timeout)
            )
        return revision, issues
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        yaml.YAMLError,
    ) as exc:
        return None, [f"Cannot verify release rule manifest ({type(exc).__name__})"]


def _expr_parity_result(
    *,
    enabled: bool,
    unreachable: bool,
    rules_payload: Mapping[str, Any] | None,
    rules_dir: Path | None,
) -> tuple[bool, bool, list[str], str | None]:
    if not enabled:
        return False, False, [], None
    if unreachable:
        return False, True, [], None
    rules_root = rules_dir or DEFAULT_RULES_DIR
    tracked_sha = tracked_rules_bundle_sha256(rules_root)
    tracked = load_tracked_recording_exprs(rules_root)
    live = collect_live_recording_exprs(rules_payload or {})
    return True, False, compare_expr_parity(tracked=tracked, live=live), tracked_sha


def check_rules_health(
    *,
    prometheus_url: str = DEFAULT_PROMETHEUS_URL,
    timeout: float = 10.0,
    fail_on_metric_signals: bool = True,
    expr_parity: bool = False,
    rules_dir: Path | None = None,
    skip_if_unreachable: bool = False,
    release_manifest: bytes | None = None,
) -> HealthReport:
    """Inspect /api/v1/rules + evaluation counters for silent partial failures."""
    query_errors: list[str] = []
    rules_payload, issues, groups, rules_n = _fetch_rule_health(
        prometheus_url, timeout=timeout, query_errors=query_errors
    )
    failures, missed = _evaluation_signals(
        prometheus_url, timeout=timeout, query_errors=query_errors
    )

    metric_bad = fail_on_metric_signals and (
        (failures is not None and failures > 0) or (missed is not None and missed > 0)
    )
    unreachable = any(item.startswith("rules API") for item in query_errors)
    skipped_unreachable = bool(
        skip_if_unreachable and unreachable and release_manifest is None
    )
    revision = None
    release_issues: list[str] = []
    if release_manifest is not None:
        revision, release_issues = _release_parity(
            release_manifest,
            rules_dir or DEFAULT_RULES_DIR,
            rules_payload,
            prometheus_url,
            timeout,
        )
    expr_parity_checked, expr_parity_skipped, expr_parity_issues, tracked_sha = (
        _expr_parity_result(
            enabled=expr_parity,
            unreachable=unreachable,
            rules_payload=rules_payload,
            rules_dir=rules_dir,
        )
    )
    ok = skipped_unreachable or (
        (not issues)
        and (not query_errors)
        and (not metric_bad)
        and (not expr_parity_issues)
        and not release_issues
    )
    return HealthReport(
        ok=ok,
        prometheus_url=prometheus_url,
        bioetl_groups=groups,
        bioetl_rules=rules_n,
        issues=issues,
        evaluation_failures_10m=failures,
        iterations_missed_10m=missed,
        query_errors=query_errors,
        expr_parity_checked=expr_parity_checked,
        expr_parity_skipped=expr_parity_skipped,
        expr_parity_issues=expr_parity_issues,
        skipped_unreachable=skipped_unreachable,
        tracked_rules_sha256=tracked_sha,
        release_revision=revision,
        release_issues=release_issues,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prometheus-url",
        default=DEFAULT_PROMETHEUS_URL,
        help="Prometheus base URL (default 127.0.0.1:9090)",
    )
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument(
        "--allow-metric-signals",
        action="store_true",
        help="Do not fail on evaluation_failures/iterations_missed counters "
        "(still fails on /api/v1/rules lastError)",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--expr-parity",
        action="store_true",
        help="Compare live /api/v1/rules expressions against tracked YAML sentinels",
    )
    parser.add_argument(
        "--release-manifest-stdin",
        action="store_true",
        help="Require all groups and rules to match a release receipt read from stdin",
    )
    parser.add_argument(
        "--rules-dir",
        default=str(DEFAULT_RULES_DIR),
        help="Tracked Prometheus rules directory (default grafana/prometheus-rules)",
    )
    parser.add_argument(
        "--skip-if-unreachable",
        action="store_true",
        help="Exit 0 when Prometheus is unreachable (ADR-010 optional monitoring)",
    )
    return parser


def _report_payload(report: HealthReport) -> dict[str, object]:
    return {
        "schema_version": "bioetl-prometheus-rules-health-v1",
        "ok": report.ok,
        "prometheus_url": report.prometheus_url,
        "bioetl_groups": report.bioetl_groups,
        "bioetl_rules": report.bioetl_rules,
        "evaluation_failures_10m": report.evaluation_failures_10m,
        "iterations_missed_10m": report.iterations_missed_10m,
        "query_errors": report.query_errors,
        "issues": [asdict(issue) for issue in report.issues],
        "expr_parity_checked": report.expr_parity_checked,
        "expr_parity_skipped": report.expr_parity_skipped,
        "expr_parity_issues": report.expr_parity_issues,
        "skipped_unreachable": report.skipped_unreachable,
        "tracked_rules_sha256": report.tracked_rules_sha256,
        "release_revision": report.release_revision,
        "release_issues": report.release_issues,
    }


def _print_text_report(report: HealthReport) -> None:
    print(
        f"=== Prometheus rules health ({report.prometheus_url}) ===\n"
        f"bioetl groups={report.bioetl_groups} rules={report.bioetl_rules}\n"
        f"evaluation_failures_10m={report.evaluation_failures_10m}\n"
        f"iterations_missed_10m={report.iterations_missed_10m}"
    )
    for issue in report.issues:
        print(
            f"[FAIL] {issue.kind} {issue.rule!r} "
            f"group={issue.group!r} health={issue.health} "
            f"lastError={issue.last_error!r}"
        )
    for error in report.query_errors:
        print(f"[FAIL] {error}")
    for error in report.release_issues:
        print(f"[FAIL] release {error}")
    for error in report.expr_parity_issues:
        print(f"[FAIL] expr-parity {error}")
    if report.expr_parity_skipped or report.skipped_unreachable:
        print("[SKIP] Prometheus unreachable (ADR-010 optional monitoring)")
    if report.ok:
        print("\nOK: no partial BioETL rule errors detected.")
    else:
        print(
            "\nFAIL: partial rule errors cause silent metric gaps "
            "(Prometheus may still be /-/healthy)."
        )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    skip_if_unreachable = args.skip_if_unreachable or args.expr_parity
    report = check_rules_health(
        prometheus_url=args.prometheus_url,
        timeout=args.timeout,
        fail_on_metric_signals=not args.allow_metric_signals,
        expr_parity=args.expr_parity,
        rules_dir=Path(args.rules_dir),
        release_manifest=sys.stdin.buffer.read()
        if args.release_manifest_stdin
        else None,
        skip_if_unreachable=skip_if_unreachable,
    )
    if args.json:
        print(json.dumps(_report_payload(report), indent=2, sort_keys=True))
    else:
        _print_text_report(report)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
