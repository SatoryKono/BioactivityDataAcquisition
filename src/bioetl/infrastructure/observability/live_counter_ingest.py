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
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def peer_is_allowed(host: str) -> bool:
    """Allow ingest only from loopback or RFC1918/ULA-equivalent private peers."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in _PRIVATE_NETWORKS)


def apply_live_counter_ingest(
    metrics: MetricsPort | None,
    body: bytes,
) -> tuple[int, str]:
    """Validate payload and increment health counters by a positive delta."""
    if metrics is None:
        return 503, "Service Unavailable"
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return 400, "Bad Request"
    if not isinstance(payload, dict):
        return 400, "Bad Request"
    source_id = payload.get("source_id")
    metric = payload.get("metric")
    labels = payload.get("labels")
    cumulative = payload.get("cumulative")
    if (
        not isinstance(source_id, str)
        or not source_id
        or len(source_id) > 128
        or not isinstance(metric, str)
        or metric not in _ALLOWED_LABELS
        or not isinstance(labels, dict)
        or not isinstance(cumulative, int)
        or isinstance(cumulative, bool)
        or cumulative < 0
    ):
        return 400, "Bad Request"
    expected = _ALLOWED_LABELS[metric]
    if frozenset(labels) != expected:
        return 400, "Bad Request"
    normalized: dict[str, str] = {}
    for key in sorted(expected):
        value = labels.get(key)
        if not isinstance(value, str) or not value or len(value) > 128:
            return 400, "Bad Request"
        normalized[key] = value
    frozen = tuple(sorted(normalized.items()))
    cache_key = (source_id, metric, frozen)
    with _LOCK:
        last = _LAST_CUMULATIVE.get(cache_key, 0)
        if cumulative < last:
            return 409, "Conflict"
        delta = cumulative - last
        if delta:
            metrics.increment_counter(metric, delta, normalized)
            _LAST_CUMULATIVE[cache_key] = cumulative
        if (
            metric == "bioetl_records_processed_total"
            and normalized.get("stage") == "bronze"
        ):
            metrics.increment_counter(
                "bioetl_errors_total",
                0,
                {
                    "pipeline": normalized["pipeline"],
                    "stage": "other",
                    "error_code": "none",
                },
            )
    return 200, "OK"
