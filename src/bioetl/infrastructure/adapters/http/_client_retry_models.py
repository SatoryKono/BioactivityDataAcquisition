"""Internal request and retry-state models for HTTP client orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict

import httpx
from httpx._client import UseClientDefault
from httpx._types import (
    AuthTypes,
    CookieTypes,
    HeaderTypes,
    QueryParamTypes,
    RequestContent,
    RequestData,
    RequestExtensions,
    RequestFiles,
    TimeoutTypes,
)

from bioetl.domain.exceptions import CircuitBreakerOpenError, RetryExhaustedError
from bioetl.domain.exceptions.network.service import ProviderRequestFailure
from bioetl.infrastructure.adapters.http.client_retry_policy import parse_retry_after

if TYPE_CHECKING:
    from bioetl.domain.exceptions.network.service import (
        RequestAttemptOutcome,
        RequestFailureReason,
    )
    from bioetl.domain.ports import LoggerPort, TracingPort
    from bioetl.domain.resilience import RetryConfig
    from bioetl.domain.types import JsonDict, RunID
    from bioetl.infrastructure.adapters.http.client_retry_observability import SpanLike


class HTTPRequestKwargs(TypedDict, total=False):
    """Keyword contract of the HTTPX request forwarded by the timing wrapper."""

    content: RequestContent | None
    data: RequestData | None
    files: RequestFiles | None
    json: object
    params: QueryParamTypes | None
    headers: HeaderTypes | None
    cookies: CookieTypes | None
    auth: AuthTypes | UseClientDefault | None
    timeout: TimeoutTypes | UseClientDefault
    extensions: RequestExtensions | None


@dataclass(frozen=True, slots=True)
class _RequestAttemptOutcome:
    """Retry-stage outcome for a single request attempt."""

    should_retry: bool
    status_code: int
    retries_increment: int
    last_error: Exception | None
    exhausted_budget: Literal["attempts", "wait"] | None = None


@dataclass(slots=True)
class _RetryRequestState:
    """Mutable request-level retry state for the main retry loop."""

    status_code: int = 0
    retries: int = 0
    attempts_made: int = 0
    last_error: Exception | None = None

    requests_sent: int = 0
    last_http_status: int | None = None
    last_attempt_outcome: RequestAttemptOutcome | None = None
    provider_retry_after_seconds: float | None = None

    def record_dispatch(self) -> None:
        """Count a physical send after request construction and local admission."""
        self.requests_sent += 1
        self.last_attempt_outcome = None

    def record_headers(self, response: httpx.Response) -> None:
        """Remember the last headers for this request even when body reading fails."""
        self.last_attempt_outcome = "http_response"
        self.last_http_status = response.status_code
        self.provider_retry_after_seconds = parse_retry_after(
            response.headers.get("Retry-After", "")
        )

    def record_transport_error(self, error: Exception) -> None:
        """Keep only bounded categories, including for failures after headers."""
        if isinstance(error, httpx.RemoteProtocolError):
            self.last_attempt_outcome = "remote_protocol_error"
        elif isinstance(error, (httpx.TimeoutException, TimeoutError)):
            self.last_attempt_outcome = "timeout"
        elif isinstance(error, (httpx.NetworkError, ConnectionError)):
            self.last_attempt_outcome = "network_error"
        else:
            self.last_attempt_outcome = "transport_error"

    def failure(self, error: Exception) -> ProviderRequestFailure:
        """Build public evidence without carrying request material or a response body."""
        reason: RequestFailureReason
        circuit_state = None
        cooldown = None
        if isinstance(error, CircuitBreakerOpenError):
            reason = (
                "recovery_in_progress" if error.recovery_in_progress else "circuit_open"
            )
            circuit_state = error.state.value
            cooldown = error.retry_after
        elif isinstance(error, RetryExhaustedError):
            reason = "retry_exhausted"
        elif isinstance(error, httpx.HTTPStatusError):
            reason = "http_error"
        else:
            reason = "transport_error"
        return ProviderRequestFailure(
            terminal_reason=reason,
            requests_sent=self.requests_sent,
            retries_scheduled=self.retries,
            last_http_status=self.last_http_status,
            last_attempt_outcome=self.last_attempt_outcome,
            provider_retry_after_seconds=self.provider_retry_after_seconds,
            circuit_state=circuit_state,
            circuit_cooldown_seconds=cooldown,
        )

    def record_attempt(self, attempt: int) -> None:
        """Track the most recent attempt index as a 1-based count."""
        self.attempts_made = attempt + 1

    def apply_attempt_outcome(self, outcome: _RequestAttemptOutcome) -> bool:
        """Apply one retry outcome and report whether the loop should continue."""
        self.status_code = outcome.status_code
        self.retries += outcome.retries_increment
        self.last_error = outcome.last_error
        return outcome.should_retry


class _HTTPClientRetryHost(Protocol):
    """Concrete host requirements shared by retry flow and policy orchestration."""

    provider: str
    run_id: RunID | None
    logger: LoggerPort | None
    retry_config: RetryConfig
    _tracer: TracingPort | None

    def _get_client(self) -> httpx.AsyncClient: ...

    def _observability_run_id(self) -> str: ...

    def _can_retry(self, attempt: int, retries_used: int) -> bool: ...

    async def _handle_retry_delay(
        self,
        attempt: int,
        url: str = "",
        response: httpx.Response | None = None,
    ) -> float: ...

    def _log_retry(
        self,
        url: str,
        method: str,
        attempt: int,
        wait_seconds: float,
        *,
        status_code: int | None = None,
        reason: str | None = None,
    ) -> None: ...

    def _record_request_metrics(
        self,
        method: str,
        duration: float,
        status_code: int,
        retries: int,
        last_error: Exception | None,
    ) -> None: ...

    def _record_retry_budget_exhausted(self, method: str, url: str) -> None: ...

    async def _execute_single_attempt(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        attempt_number: int = 1,
        retry_state: _RetryRequestState | None = None,
        **kwargs: object,
    ) -> httpx.Response: ...

    def _should_continue_retry(
        self,
        result: httpx.Response | _RequestAttemptOutcome,
        retry_state: _RetryRequestState,
    ) -> bool: ...

    def _is_retryable_error(self, exc: Exception) -> bool: ...

    async def _attempt_request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        attempt: int,
        retries_used: int,
        span: SpanLike,
        kwargs: JsonDict,
        retry_state: _RetryRequestState | None = None,
    ) -> httpx.Response | _RequestAttemptOutcome: ...

    async def _handle_response_attempt(
        self,
        response: httpx.Response,
        *,
        method: str,
        url: str,
        attempt: int,
        retries_used: int,
        span: SpanLike,
        allow_redirect_response: bool = False,
    ) -> httpx.Response | _RequestAttemptOutcome: ...

    async def _handle_request_exception(
        self,
        exc: Exception,
        *,
        method: str,
        url: str,
        attempt: int,
        retries_used: int,
        span: SpanLike,
    ) -> _RequestAttemptOutcome | None: ...


# Both retry flows share the complete host contract.
_RetryRequestHost = _HTTPClientRetryHost
