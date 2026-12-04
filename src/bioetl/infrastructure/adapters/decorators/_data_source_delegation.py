"""Shared delegation helpers for DataSourcePort decorators."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from bioetl.domain.ports import CircuitBreakerPort, DataSourcePort


@dataclass(frozen=True)
class DataSourceFetchRequest:
    """Immutable fetch call parameters shared by data source decorators."""

    entity_type: str
    limit: int | None = None
    query: str | None = None
    filter_ids: list[str] | None = None
    filter_field: str | None = None
    offset: int | None = None

    def as_kwargs(self) -> dict[str, object]:
        """Return keyword arguments accepted by DataSourcePort.fetch."""
        return {
            "entity_type": self.entity_type,
            "limit": self.limit,
            "query": self.query,
            "filter_ids": self.filter_ids,
            "filter_field": self.filter_field,
            "offset": self.offset,
        }


def delegated_provider_name(data_source: DataSourcePort) -> str:
    """Return the wrapped data source provider name using the public port."""
    return str(data_source.provider_name)


async def enter_delegated_data_source(data_source: DataSourcePort) -> None:
    """Enter the wrapped data source async context."""
    await data_source.__aenter__()


async def exit_delegated_data_source(
    data_source: DataSourcePort,
    exc_type: type[BaseException] | None,
    exc_val: BaseException | None,
    exc_tb: TracebackType | None,
) -> None:
    """Exit the wrapped data source async context."""
    await data_source.__aexit__(exc_type, exc_val, exc_tb)


async def close_delegated_data_source(data_source: DataSourcePort) -> None:
    """Close the wrapped data source."""
    await data_source.aclose()


async def iter_delegated_fetch(
    data_source: DataSourcePort,
    request: DataSourceFetchRequest,
) -> AsyncGenerator[JsonDict]:
    """Enter the delegate lazily and close its iterator on consumer exit."""
    records = data_source.fetch(
        entity_type=request.entity_type,
        limit=request.limit,
        query=request.query,
        filter_ids=request.filter_ids,
        filter_field=request.filter_field,
        offset=request.offset,
    )
    try:
        async for record in records:
            yield record
    finally:
        close = getattr(records, "aclose", None)
        if close is not None:
            await close()


@runtime_checkable
class StreamCircuitBreaker(Protocol):
    """Optional whole-operation admission for guards supporting streamed calls."""

    def protect(self) -> AbstractAsyncContextManager[object]:
        """Reserve admission until the stream exits."""
        ...


def stream_protection(guard: CircuitBreakerPort) -> AbstractAsyncContextManager[object]:
    """Hold one native or call-only guard admission until iteration ends."""
    if isinstance(guard, StreamCircuitBreaker):
        return guard.protect()
    return _protect_with_call(guard)


@asynccontextmanager
async def _protect_with_call(guard: CircuitBreakerPort) -> AsyncIterator[None]:
    """Run the port callback until the lazy consumer finishes or abandons its stream."""
    entered = asyncio.Event()
    outcome: asyncio.Future[BaseException | None] = (
        asyncio.get_running_loop().create_future()
    )

    async def wait_for_consumer() -> None:
        entered.set()
        error = await outcome
        if error is not None:
            raise error

    owner = asyncio.create_task(guard.call(wait_for_consumer))
    owner.add_done_callback(lambda _: entered.set())  # Wake on rejected admission too.
    try:
        await entered.wait()
        if owner.done():
            await owner  # Propagate rejection before entering the delegate.
        try:
            yield
        except BaseException as exc:
            if not outcome.done():
                outcome.set_result(exc)
            raise
        else:
            if not outcome.done():
                outcome.set_result(None)
            await owner
    finally:
        if not outcome.done():
            owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
