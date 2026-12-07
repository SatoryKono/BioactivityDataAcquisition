# mypy: disable-error-code=attr-defined
# Host attrs/methods are initialized by concrete classes (PD2 W1 host surface).
"""Public HTTP verb methods for UnifiedHTTPClient."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

import httpx

from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.http.request_timing import (
    RequestTimingHost,
    execute_timed_request,
)

if TYPE_CHECKING:
    from bioetl.domain.ports import CircuitBreakerPort, RateLimiterPort


class _HTTPClientRequestHost(RequestTimingHost, Protocol):
    """Structural host contract for one-shot HTTP requests."""

    rate_limiter: RateLimiterPort
    circuit_breaker: CircuitBreakerPort

    def _get_client(self) -> httpx.AsyncClient: ...


class HTTPClientRequestMethodsMixin:
    """Thin request verb wrappers around retry-orchestrated request flow."""

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        **kwargs: Any,  # Any: forwarded request kwargs
    ) -> httpx.Response:
        """Implemented by HTTP retry mixin."""
        raise NotImplementedError

    def _get_client(self) -> httpx.AsyncClient:
        """Implemented by HTTP context mixin."""
        raise NotImplementedError

    async def get(
        self,
        url: str,
        params: JsonDict | None = None,
        headers: dict[str, str] | None = None,
        *,
        follow_redirects: bool | None = None,
    ) -> httpx.Response:
        """Send GET request with retry policy.

        Args:
            url: Target URL for the request.
            params: Optional query parameters to append to the URL.
            headers: Optional additional HTTP headers.

        Returns:
            httpx.Response from the server after applying retry policy.
        """
        request_kwargs: dict[str, object] = {"params": params, "headers": headers}
        if follow_redirects is not None:
            request_kwargs["follow_redirects"] = follow_redirects
        return await self._request_with_retry("GET", url, **request_kwargs)

    async def post(
        self,
        url: str,
        json: JsonDict | None = None,
        data: JsonDict | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send POST request with retry policy.

        Args:
            url: Target URL for the request.
            json: Optional JSON payload to send as request body.
            data: Optional form data to send as request body.
            headers: Optional additional HTTP headers.

        Returns:
            httpx.Response from the server after applying retry policy.
        """
        return await self._request_with_retry(
            "POST", url, json=json, data=data, headers=headers
        )

    async def head(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send HEAD request with retry policy.

        Args:
            url: Target URL for the request.
            headers: Optional additional HTTP headers.

        Returns:
            httpx.Response from the server after applying retry policy.
        """
        return await self._request_with_retry("HEAD", url, headers=headers)

    async def get_once(
        self: _HTTPClientRequestHost,
        url: str,
        params: JsonDict | None = None,
        headers: dict[str, str] | None = None,
        *,
        request_timeout: float | None = None,
        diagnostic_probe: bool = False,
    ) -> httpx.Response:
        """Send single GET request without retry loop.

        Args:
            url: Target URL for the request.
            params: Optional query parameters to append to the URL.
            headers: Optional additional HTTP headers.

        Returns:
            httpx.Response from the server, raises on non-2xx status.
        """
        client = self._get_client()
        response = await execute_timed_request(
            self,
            client,
            "GET",
            url,
            {"params": params, "headers": headers},
            request_timeout=request_timeout,
            diagnostic_probe=diagnostic_probe,
        )
        # circuit_breaker.call is typed to return httpx.Response for this path.
        response.raise_for_status()
        return response

    async def stream(
        self,
        method: str,
        url: str,
        params: JsonDict | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send HTTP request with streamed response body (retry-aware).

        Args:
            method: HTTP method name.
            url: Target URL.
            params: Optional query parameters.
            headers: Optional additional HTTP headers.

        Returns:
            Open streamed ``httpx.Response``; caller must ``aclose()`` it.
        """
        request_kwargs: dict[str, object] = {
            "params": params,
            "headers": headers,
            "_stream": True,
        }
        return await self._request_with_retry(method, url, **request_kwargs)
