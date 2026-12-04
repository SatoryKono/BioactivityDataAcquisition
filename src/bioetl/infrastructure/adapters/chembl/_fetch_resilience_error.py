"""Error wrapping helper for ChEMBL fetch resilience."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, NoReturn, Protocol

from bioetl.domain.exceptions.network.request_failure import ProviderRequestFailure
from bioetl.infrastructure.adapters.common.error_bundles import (
    COMMON_ADAPTER_FETCH_RESILIENCE_ERRORS,
)

__all__ = ["CHEMBL_ADAPTER_ERRORS", "ChemblErrorHost", "handle_fetch_error"]

if TYPE_CHECKING:
    from bioetl.domain.ports import ErrorHandlerPort
    from bioetl.domain.types import HealthStatus
    from bioetl.infrastructure.adapters.http.client import UnifiedHTTPClient

CHEMBL_ADAPTER_ERRORS = COMMON_ADAPTER_FETCH_RESILIENCE_ERRORS


class ChemblErrorHost(Protocol):
    """Host contract needed to wrap fetch errors."""

    provider_name: str
    http_client: UnifiedHTTPClient
    _error_handler: ErrorHandlerPort

    def _get_health_status(self) -> HealthStatus: ...


def handle_fetch_error(
    host: ChemblErrorHost,
    error: Exception,
    context: str,
    page_offset: int | None = None,
) -> NoReturn:
    """Handle errors with unified classification."""
    failure_count = host.http_client.circuit_breaker.get_failure_count()
    health_status = host._get_health_status()
    circuit_state = host.http_client.circuit_breaker.get_state().value
    error_context = {
        "circuit_breaker_state": circuit_state,
        "circuit_breaker_failures": failure_count,
        "health_status": health_status.value,
    }
    wrapped = host._error_handler.handle_error(
        error=error,
        provider=host.provider_name,
        operation=context,
        context=error_context,
    )
    evidence = getattr(error, "request_failure", None)
    if isinstance(evidence, ProviderRequestFailure):
        wrapped.with_context(
            request_failure=replace(
                evidence,
                page_offset=page_offset
                if page_offset is not None
                else evidence.page_offset,
                circuit_state=evidence.circuit_state or circuit_state,
            )
        )
    raise wrapped from error
