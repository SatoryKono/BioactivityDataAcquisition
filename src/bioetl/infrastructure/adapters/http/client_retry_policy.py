"""Shared policy helpers for HTTP client retry orchestration."""

from __future__ import annotations

import math
from email.utils import parsedate_to_datetime

import httpx

from bioetl.domain.exceptions import RecoverableError
from bioetl.domain.exceptions.network import is_dns_resolution_failure
from bioetl.domain.ports import MetricsPort
from bioetl.domain.resilience import RetryConfig
from bioetl.infrastructure.time.system_clock import SystemClock

__all__ = ["can_retry", "parse_retry_after"]


def parse_retry_after(value: str, *, now: float | None = None) -> float | None:
    """Parse a Retry-After delay-seconds or HTTP-date value."""
    normalized = value.strip()
    if not normalized:
        return None

    try:
        delay = float(normalized)
    except ValueError:
        delay = None
    if delay is not None and math.isfinite(delay) and delay >= 0:
        return delay

    try:
        retry_at = parsedate_to_datetime(normalized)
        if retry_at.tzinfo is None:
            return None
        clock_now = SystemClock().now().timestamp() if now is None else now
        return max(0.0, retry_at.timestamp() - clock_now)
    except (OverflowError, TypeError, ValueError):
        return None


def check_circuit_on_exhaustion(provider: str) -> bool:
    """ChEMBL may split exhausted batches, so report blocked admission first."""
    return provider == "chembl"


def can_retry(
    retry_config: RetryConfig,
    attempt: int,
    retries_used: int,
) -> bool:
    """Return True when another retry attempt is allowed."""
    if retry_config.is_last_attempt(attempt):
        return False
    return bool(retries_used < retry_config.effective_retry_budget())


def _record_request_metrics(
    metrics: MetricsPort | None,
    provider: str,
    method: str,
    duration: float,
    status_code: int,
    retries: int,
    last_error: Exception | None,
) -> None:
    """Record request duration, retry, and error metrics."""
    if metrics is None:
        return
    labels = {
        "provider": provider,
        "method": method.upper(),
        "status": str(status_code) if status_code else "error",
    }
    metrics.observe_histogram("bioetl_http_request_duration_seconds", duration, labels)
    if retries > 0:
        metrics.increment_counter(
            "bioetl_http_retries_total",
            retries,
            {"provider": provider, "method": method.upper()},
        )
    if last_error is not None or status_code >= 400:
        error_type = type(last_error).__name__ if last_error else f"http_{status_code}"
        metrics.increment_counter(
            "bioetl_http_request_errors_total",
            1,
            {
                "provider": provider,
                "method": method.upper(),
                "error_type": error_type,
            },
        )


def _status_code_from_error(exc: Exception) -> int:
    """Extract HTTP status code from retryable errors when available."""
    if isinstance(exc, httpx.HTTPStatusError):
        return int(exc.response.status_code)
    return 0


def _is_retryable_error(
    retry_config: RetryConfig,
    exc: Exception,
) -> bool:
    """Return True when exception is retryable by policy."""
    if is_dns_resolution_failure(exc):
        return False
    if isinstance(
        exc,
        httpx.TimeoutException
        | httpx.NetworkError
        | httpx.ProtocolError
        | httpx.ProxyError,
    ):
        return True
    if isinstance(exc, RecoverableError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return bool(retry_config.is_retryable_status(exc.response.status_code))
    return bool(retry_config.is_retryable_exception(exc))
