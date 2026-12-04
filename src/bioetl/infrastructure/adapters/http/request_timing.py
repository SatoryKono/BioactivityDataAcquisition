"""Separate local admission waits from HTTP transport and provider cooldown."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any, Protocol, TypedDict, cast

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

from bioetl.domain.ports import CircuitBreakerPort, LoggerPort, RateLimiterPort
from bioetl.domain.types import JsonDict, RunID
from bioetl.infrastructure.adapters.http.client_retry_policy import parse_retry_after
from bioetl.infrastructure.adapters.http.response_body import (
    ResponseBudgetExceeded as ResponseBudgetExceeded,
)
from bioetl.infrastructure.adapters.http.response_body import (
    read_bounded_response,
)


class _RequestKwargs(TypedDict, total=False):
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


class HealthProbeDeadlineExceeded(TimeoutError):
    """The diagnostic transport timer expired; headers may already be available."""

    def __init__(self, response: httpx.Response | None = None) -> None:
        super().__init__("Diagnostic HTTP transport deadline expired")
        self.response = response


class RequestTimingHost(Protocol):
    provider: str
    run_id: RunID | None
    logger: LoggerPort | None
    rate_limiter: RateLimiterPort
    circuit_breaker: CircuitBreakerPort
    _request_not_before: float


async def _dispatch_http_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    httpx_kwargs: dict[
        str, Any
    ],  # Any: httpx request kwargs before cast to _RequestKwargs
    *,
    is_stream: bool,
    request_timeout: float | None,
    diagnostic_probe: bool = False,
    on_dispatch: Callable[[], None] | None = None,
    on_response: Callable[[httpx.Response], None] | None = None,
) -> httpx.Response:
    """Send one HTTPX request and bound the body read by the same deadline."""
    if httpx_kwargs.get("follow_redirects") is True:
        raise ValueError(
            "Automatic redirects are forbidden; validate Location explicitly"
        )
    safe_kwargs = dict(httpx_kwargs)
    safe_kwargs.pop("follow_redirects", None)
    typed_kwargs = cast(_RequestKwargs, safe_kwargs)
    request = client.build_request(method, url, **typed_kwargs)  # type: ignore[misc]  # technical-reason: HTTPX dynamic request kwargs
    if not is_stream:
        request.headers["Accept-Encoding"] = "gzip, deflate"

    deadline = asyncio.timeout(request_timeout)
    response = None
    try:
        async with deadline:
            if on_dispatch is not None:
                on_dispatch()
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                if on_response is not None:
                    on_response(response)
                if is_stream:
                    return response
                return await _read_bounded_response(response)
            finally:
                if not is_stream:
                    await response.aclose()
    except TimeoutError as error:
        if diagnostic_probe and deadline.expired():
            raise HealthProbeDeadlineExceeded(response) from error
        raise


_MAX_RESPONSE_WIRE_BYTES = 16 * 1024 * 1024
_MAX_RESPONSE_DECODED_BYTES = 64 * 1024 * 1024


async def _read_bounded_response(response: httpx.Response) -> httpx.Response:
    """Apply the transport budgets to the dedicated response reader."""
    return await read_bounded_response(
        response,
        wire_limit=_MAX_RESPONSE_WIRE_BYTES,
        decoded_limit=_MAX_RESPONSE_DECODED_BYTES,
    )


def _apply_provider_cooldown(host: RequestTimingHost, response: httpx.Response) -> None:
    """Extend local cooldown when the provider signals Retry-After."""
    if response.status_code not in (429, 503):
        return
    retry_after = parse_retry_after(response.headers.get("Retry-After", ""))
    if retry_after is None:
        return
    host._request_not_before = max(
        host._request_not_before, time.monotonic() + retry_after
    )


def _log_http_attempt(
    host: RequestTimingHost,
    *,
    method: str,
    attempt_number: int,
    phase: str,
    started: float,
    admitted: float | None,
    completed: float,
    response: httpx.Response | None,
    error_type: str | None,
) -> None:
    """Emit one attempt-complete log without request secrets."""
    if host.logger is None:
        return
    run_fields: dict[str, str] = {}
    if host.run_id is not None:
        run_fields["run_id"] = str(host.run_id)
    admission_end = admitted if admitted is not None else completed
    transport_seconds = 0.0 if admitted is None else completed - admitted
    status_code = None if response is None else response.status_code
    host.logger.info(
        "http_attempt_completed",
        provider=host.provider,
        **run_fields,
        method=method,
        attempt=attempt_number,
        phase=phase,
        admission_seconds=round(admission_end - started, 6),
        transport_seconds=round(transport_seconds, 6),
        status_code=status_code,
        error_type=error_type,
        circuit_state=host.circuit_breaker.get_state().value,
        cooldown_remaining_seconds=round(
            max(0.0, host._request_not_before - completed), 6
        ),
    )


async def execute_timed_request(
    host: RequestTimingHost,
    client: httpx.AsyncClient,
    method: str,
    url: str,
    request_kwargs: JsonDict,  # Heterogeneous kwargs forwarded to the HTTP client.
    *,
    request_timeout: float | None = None,
    attempt_number: int = 1,
    diagnostic_probe: bool = False,
    on_dispatch: Callable[[], None] | None = None,
    on_response: Callable[[httpx.Response], None] | None = None,
) -> httpx.Response:
    """Apply admission before the transport deadline; never log request secrets."""
    started = time.monotonic()
    admitted = None
    response = None
    error_type = None
    phase = "admission"
    try:
        await _await_admission(host)
        admitted = time.monotonic()
        phase = "transport"

        is_stream = bool(request_kwargs.get("_stream", False))
        httpx_kwargs = {k: v for k, v in request_kwargs.items() if k != "_stream"}

        def received_headers(received: httpx.Response) -> None:
            nonlocal response
            response = received
            _apply_provider_cooldown(host, received)
            if on_response is not None:
                on_response(received)

        async def send() -> httpx.Response:
            return await _dispatch_http_request(
                client,
                method,
                url,
                httpx_kwargs,
                is_stream=is_stream,
                request_timeout=request_timeout,
                diagnostic_probe=diagnostic_probe,
                on_dispatch=on_dispatch,
                on_response=received_headers,
            )

        response = await host.circuit_breaker.call(send)
        response.extensions["bioetl_transport_seconds"] = time.monotonic() - admitted
        return response
    except BaseException as error:
        error_type = (
            "TimeoutError"
            if isinstance(error, HealthProbeDeadlineExceeded)
            else type(error).__name__
        )
        raise
    finally:
        _log_http_attempt(
            host,
            method=method,
            attempt_number=attempt_number,
            phase=phase,
            started=started,
            admitted=admitted,
            completed=time.monotonic(),
            response=response,
            error_type=error_type,
        )


async def _await_admission(host: RequestTimingHost) -> None:
    """Recheck cooldown after each limiter acquisition before starting transport."""
    while True:
        delay = max(0.0, host._request_not_before - time.monotonic())
        if delay:
            await asyncio.sleep(delay)
        await host.rate_limiter.acquire()
        if time.monotonic() >= host._request_not_before:
            return
