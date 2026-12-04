"""Bounded evidence collected while reading one page from a provider."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

type RequestFailureReason = Literal[
    "adapter_unhealthy",
    "circuit_open",
    "recovery_in_progress",
    "retry_exhausted",
    "http_error",
    "transport_error",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderRequestFailure:
    """Distinguish upstream responses, physical sends and local admission failures."""

    terminal_reason: RequestFailureReason
    requests_sent: int
    retries_scheduled: int
    last_http_status: int | None = None
    page_offset: int | None = None
    circuit_state: str | None = None
    provider_retry_after_seconds: float | None = None
    circuit_cooldown_seconds: float | None = None
