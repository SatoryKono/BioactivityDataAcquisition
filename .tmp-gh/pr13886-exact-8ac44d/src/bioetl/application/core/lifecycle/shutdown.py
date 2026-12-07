"""Shutdown coordination for pipeline components.

This module provides backward-compatible ShutdownSignal that implements
ShutdownPort protocol. For new code, prefer using ShutdownService from
application/services/shutdown_service.py.

See ADR-008 for graceful shutdown strategy details.
"""

from __future__ import annotations

import asyncio
import signal
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import FrameType
from typing import TYPE_CHECKING

# Re-export from new location for backward compatibility
from bioetl.application.services.ops.shutdown_service import (
    PipelineShutdownError,
    ShutdownReason,
    ShutdownService,
)

if TYPE_CHECKING:
    from bioetl.domain.ports import LoggerPort, MetricsPort


@dataclass
class ShutdownSignal:
    """Shared signal for coordinating graceful shutdown.
    This class implements ShutdownPort protocol and can be used
    interchangeably with ShutdownService.
    For new code, prefer ShutdownService which provides:
    - Detailed reason tracking
    - Metrics emission
    - Completion waiting
    Example:
        >>> signal = ShutdownSignal()
        >>> # In orchestrator
        >>> signal.request()
        >>> # In executor
        >>> if signal.is_requested:
        ...     await checkpoint_manager.save()
    """

    _requested: bool = field(default=False, init=False)
    _event: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    _completion_event: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    _reason: str = field(default="", init=False)
    _signal_reason: ShutdownReason = field(default=ShutdownReason.UNKNOWN, init=False)

    @property
    def reason(self) -> ShutdownReason:
        """Return the origin of the first shutdown request."""
        return self._signal_reason

    @property
    def is_requested(self) -> bool:
        """Check if shutdown has been requested."""
        return self._requested

    def is_shutting_down(self) -> bool:
        """Check if shutdown has been requested (ShutdownPort compatible).
        Returns:
            True if the condition is met, False otherwise.
        """
        return self._requested

    def request(self, *, reason: ShutdownReason = ShutdownReason.UNKNOWN) -> None:
        """Request graceful shutdown.
        All components watching this signal will be notified.
        This method is idempotent - multiple calls have no additional effect.
        """
        if not self._requested:
            self._requested = True
            self._signal_reason = reason
            self._event.set()
        elif reason == ShutdownReason.LOCK_LOST:
            self._signal_reason = reason

    async def initiate_shutdown(self, reason: str) -> None:
        """Initiate graceful shutdown (ShutdownPort compatible).
        Args:
            reason: Human-readable reason for shutdown.
        """
        await asyncio.sleep(0)
        if not self._requested:
            self._requested = True
            self._reason = reason
            self._event.set()

    async def wait(self) -> None:
        """Wait until shutdown is requested.
        Blocks until request() is called. Use with asyncio.wait_for()
        for timeout-based waiting.
        """
        await self._event.wait()

    async def wait_for_completion(self, timeout_seconds: float) -> bool:
        """Wait for shutdown completion (ShutdownPort compatible).
        Args:
            timeout_seconds: Maximum seconds to wait.
        Returns:
            True if completed within timeout, False otherwise.
        """
        try:
            async with asyncio.timeout(timeout_seconds):
                await self._completion_event.wait()
            return True
        except TimeoutError:
            return False

    def mark_completed(self) -> None:
        """Mark shutdown as completed."""
        self._completion_event.set()

    def reset(self) -> None:
        """Reset signal for reuse (e.g., in tests).
        Warning: Only use in tests or when you're certain no components
        are currently checking the signal.
        """
        self._requested = False
        self._event.clear()
        self._completion_event.clear()
        self._reason = ""
        self._signal_reason = ShutdownReason.UNKNOWN


_active_shutdown_signals: list[ShutdownSignal] = []
_previous_signal_handlers: dict[
    signal.Signals, Callable[[int, FrameType | None], object] | int | None
] = {}
_received_signal_reason: ShutdownReason | None = None


def _handle_shutdown_signal(signum: int, frame: object) -> None:
    global _received_signal_reason
    if _received_signal_reason is not None:
        raise KeyboardInterrupt
    _received_signal_reason = (
        ShutdownReason.SIGNAL_SIGINT
        if signum == signal.SIGINT
        else ShutdownReason.SIGNAL_SIGTERM
    )
    for shutdown_signal in tuple(_active_shutdown_signals):
        shutdown_signal.request(reason=_received_signal_reason)


@contextmanager
def shutdown_handlers(shutdown_signal: ShutdownSignal) -> Generator[None, None, None]:
    """Translate process signals into shutdown requests for active runners."""
    global _received_signal_reason
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    first = not _active_shutdown_signals
    try:
        if first:
            _received_signal_reason = None
            for sig in (signal.SIGINT, signal.SIGTERM):
                _previous_signal_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_shutdown_signal)
        _active_shutdown_signals.append(shutdown_signal)
        if _received_signal_reason is not None:
            shutdown_signal.request(reason=_received_signal_reason)
        yield
    finally:
        if shutdown_signal in _active_shutdown_signals:
            _active_shutdown_signals.remove(shutdown_signal)
        if not _active_shutdown_signals:
            for sig, handler in _previous_signal_handlers.items():
                signal.signal(sig, handler)
            _previous_signal_handlers.clear()


def create_shutdown_service(
    logger: LoggerPort,
    metrics: MetricsPort | None = None,
) -> ShutdownService:
    """Factory function to create ShutdownService.
    Convenience function for creating ShutdownService with
    proper dependency injection.
    Args:
        logger: Logger for shutdown events.
        metrics: Optional metrics port for shutdown metrics.
    Returns:
        Configured ShutdownService instance.
    """
    return ShutdownService(logger=logger, metrics=metrics)


__all__ = [
    "PipelineShutdownError",
    "ShutdownReason",
    "ShutdownService",
    "ShutdownSignal",
    "create_shutdown_service",
    "shutdown_handlers",
]
