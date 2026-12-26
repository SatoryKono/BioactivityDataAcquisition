"""Apply CLI live-counter cumulatives onto the health-server MetricsPort."""

from __future__ import annotations

import ipaddress
import json
import threading

from bioetl.domain.ports import MetricsPort

__all__ = ["apply_live_counter_ingest", "peer_is_allowed"]

_ALLOWED_LABELS = {
    "bioetl_records_processed_total": frozenset({"pipeline", "stage", "run_type"}),
    "bioetl_errors_total": frozenset({"pipeline", "stage", "error_code"}),
}
_LOCK = threading.Lock()
_LAST_CUMULATIVE: dict[tuple[str, str, tuple[tuple[str, str], ...]], int] = {}
_RFC1918_TEN = 10
_RFC1918_TWELVE = 172
_RFC1918_TWELVE_START = 16
_RFC1918_TWELVE_END = 31
_RFC1918_SIXTEEN = 192
_RFC1918_SIXTEEN_SECOND = 168


def _ipv4_is_rfc1918(address: ipaddress.IPv4Address) -> bool:
    """Return whether an IPv4 address is in the RFC1918 private ranges."""
    packed = int(address)
    first = packed >> 24
    second = (packed >> 16) & 0xFF
    if first == _RFC1918_TEN:
        return True
    if (
        first == _RFC1918_TWELVE
        and _RFC1918_TWELVE_START <= second <= _RFC1918_TWELVE_END
    ):
        return True
    return first == _RFC1918_SIXTEEN and second == _RFC1918_SIXTEEN_SECOND


def peer_is_allowed(host: str) -> bool:
    """Allow ingest only from loopback or RFC1918 private peers."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    return isinstance(address, ipaddress.IPv4Address) and _ipv4_is_rfc1918(address)


def _is_valid_token(value: object) -> bool:
    """Return whether a payload identifier/label value is a bounded non-empty str."""
    return isinstance(value, str) and 0 < len(value) <= 128


def _is_non_negative_int(value: object) -> bool:
    """Return whether a payload cumulative value is a non-negative non-bool int."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _normalize_labels(
    metric: str,
    labels: object,
) -> dict[str, str] | None:
    """Validate exact allowlisted label keys and bounded string values."""
    expected = _ALLOWED_LABELS[metric]
    if not isinstance(labels, dict) or frozenset(labels) != expected:
        return None
    normalized: dict[str, str] = {}
    for key in sorted(expected):
        value = labels.get(key)
        if not _is_valid_token(value):
            return None
        normalized[key] = str(value)
    return normalized


def _parse_live_counter_payload(
    body: bytes,
) -> tuple[str, str, dict[str, str], int] | None:
    """Return validated ingest fields, or None when the body is rejected."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    source_id = payload.get("source_id")
    metric = payload.get("metric")
    cumulative = payload.get("cumulative")
    if (
        not _is_valid_token(source_id)
        or not isinstance(metric, str)
        or metric not in _ALLOWED_LABELS
        or not _is_non_negative_int(cumulative)
    ):
        return None
    normalized = _normalize_labels(metric, payload.get("labels"))
    if normalized is None:
        return None
    assert isinstance(source_id, str) and isinstance(cumulative, int)
    return source_id, metric, normalized, cumulative


def _ensure_bronze_error_presence(metrics: MetricsPort, labels: dict[str, str]) -> None:
    """Create the errors presence child after an accepted bronze ingest."""
    if labels.get("stage") != "bronze":
        return
    metrics.increment_counter(
        "bioetl_errors_total",
        0,
        {
            "pipeline": labels["pipeline"],
            "stage": "other",
            "error_code": "none",
        },
    )


def apply_live_counter_ingest(
    metrics: MetricsPort | None,
    body: bytes,
) -> tuple[int, str]:
    """Validate payload and increment health counters by a positive delta."""
    if metrics is None:
        return 503, "Service Unavailable"
    parsed = _parse_live_counter_payload(body)
    if parsed is None:
        return 400, "Bad Request"
    source_id, metric, normalized, cumulative = parsed
    cache_key = (source_id, metric, tuple(sorted(normalized.items())))
    with _LOCK:
        last = _LAST_CUMULATIVE.get(cache_key, 0)
        if cumulative < last:
            return 409, "Conflict"
        delta = cumulative - last
        if delta:
            metrics.increment_counter(metric, delta, normalized)
            _LAST_CUMULATIVE[cache_key] = cumulative
        if metric == "bioetl_records_processed_total":
            _ensure_bronze_error_presence(metrics, normalized)
    return 200, "OK"
