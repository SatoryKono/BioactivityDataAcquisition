"""Single-flight TTL cache for selected-run-status payloads (rev7 §3.4).

Owner TTL: 30 seconds fresh. Concurrent callers with the same cache key share
one physical load. Stale entries may be served briefly while a refresh runs.

Bound to a ``HealthServer`` instance (not a process-wide singleton) so distinct
servers with different stores cannot share payloads. Close via ``close()`` on
server stop.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic

from bioetl.interfaces.http._control_plane_selector_payloads import RUN_ID_NO_SELECTION
from bioetl.interfaces.http._forensic_request_budget import ForensicEndpointUnavailable
from bioetl.interfaces.http._selected_run_a2_resolve import is_unresolved_run_id

FRESH_SECONDS = 30.0
MAX_AGE_SECONDS = 90.0
MAX_ENTRIES = 64
_CLOSE_TIMEOUT_SECONDS = 2.0
_LOG = logging.getLogger(__name__)
type StatusKey = tuple[str, str, str, str, str, str]
type StatusLoader = Callable[[], Awaitable[dict[str, object]]]


def selected_run_status_key(query: Mapping[str, str]) -> StatusKey:
    """Normalize the §3.4 key including A2 ``run_status`` filter scope."""

    def _one(name: str) -> str:
        raw = query.get(name)
        if raw is None:
            return ""
        return str(raw).strip()

    run_id = _one("run_id")
    if is_unresolved_run_id(run_id):
        run_id = RUN_ID_NO_SELECTION

    return (
        "selected-run-status",
        _one("pipeline"),
        run_id,
        _one("run_type"),
        _one("workflow"),
        _one("run_status"),
    )


@dataclass
class _Entry:
    payload: dict[str, object] | None = None
    completed_at: float = 0.0
    error: str | None = None
    revoked_reason: str | None = None
    revoked_payload: dict[str, object] | None = None


# Temporary source failures may fall back to a known verdict (F-02 cold/warm).
# Confirmed integrity/assessment errors must reach the caller unchanged.
_TRANSIENT_SOURCE_REASONS = frozenset(
    {
        "capacity_exhausted",
        "deadline_exceeded",
        "request_failed",
        "shutting_down",
    }
)
_INTEGRITY_REASONS = frozenset(
    {
        "evidence_corrupt",
        "identity_mismatch",
        "revision_missing",
        "selector_context_mismatch",
    }
)
_NON_FRESH_REASONS = _TRANSIENT_SOURCE_REASONS | _INTEGRITY_REASONS


def _payload_reason(payload: Mapping[str, object]) -> str | None:
    reason = payload.get("reason")
    return reason if isinstance(reason, str) and reason else None


def _is_query_error_payload(payload: Mapping[str, object]) -> bool:
    """True when the loader returned a synthetic QUERY ERROR / integrity frame."""
    for key in ("execution_state", "verdict", "status", "overall_verdict"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip().upper() == "QUERY ERROR":
            return True
    reason = _payload_reason(payload)
    return reason in _NON_FRESH_REASONS


def _is_transient_source_failure(payload: Mapping[str, object]) -> bool:
    """True when the failure is transport/capacity, not evidence integrity."""
    reason = _payload_reason(payload)
    if reason in _TRANSIENT_SOURCE_REASONS:
        return True
    if reason in _NON_FRESH_REASONS:
        return False
    for key in ("execution_state", "verdict", "status", "overall_verdict"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip().upper() == "QUERY ERROR":
            return True
    return False


class SelectedRunStatusCache:
    """Deduplicate concurrent selected-run-status loads per scope key."""

    def __init__(self) -> None:
        self._entries: OrderedDict[StatusKey, _Entry] = OrderedDict()
        self._tasks: dict[StatusKey, asyncio.Task[dict[str, object]]] = {}
        self._closed = False

    def status(self, query: Mapping[str, str]) -> dict[str, object]:
        key = selected_run_status_key(query)
        entry = self._entries.get(key, _Entry())
        age = (
            max(0.0, monotonic() - entry.completed_at)
            if entry.payload is not None
            else None
        )
        state = "unavailable"
        if entry.revoked_reason is None and age is not None and age < MAX_AGE_SECONDS:
            state = "fresh" if age < FRESH_SECONDS else "stale"
        result: dict[str, object] = {
            "state": state,
            "age_seconds": age,
            "refresh_in_progress": key in self._tasks,
            "last_refresh_error": entry.error,
        }
        if entry.revoked_reason is not None:
            result["revoked_reason"] = entry.revoked_reason
        return result

    async def read_view(
        self, query: Mapping[str, str], loader: StatusLoader
    ) -> dict[str, object]:
        """Attach the cache owner's policy to a detached response snapshot."""
        payload = await self.read(query, loader)
        payload["status_cache"] = self.view_status(query)
        return payload

    def view_status(self, query: Mapping[str, str]) -> dict[str, object]:
        """Expose the same age and policy on success and error responses."""
        return {
            **self.status(query),
            "fresh_seconds": FRESH_SECONDS,
            "maximum_age_seconds": MAX_AGE_SECONDS,
        }

    def annotate_revocation(
        self, query: Mapping[str, str], payload: dict[str, object]
    ) -> None:
        """Carry a prior revocation through a newly constructed error frame."""
        if "status_cache" not in payload:
            cache_status = self.view_status(query)
            if "revoked_reason" in cache_status:
                payload["status_cache"] = cache_status

    def _entry(self, key: StatusKey) -> _Entry:
        if key not in self._entries:
            if len(self._entries) >= MAX_ENTRIES:
                victim = next(
                    (item for item in self._entries if item not in self._tasks),
                    None,
                )
                if victim is None:
                    raise ForensicEndpointUnavailable(
                        reason="capacity_exhausted", status_code=503
                    )
                del self._entries[victim]
            self._entries[key] = _Entry()
        self._entries.move_to_end(key)
        return self._entries[key]

    async def read(
        self,
        query: Mapping[str, str],
        loader: StatusLoader,
    ) -> dict[str, object]:
        if self._closed:
            raise ForensicEndpointUnavailable(reason="shutting_down", status_code=503)
        key = selected_run_status_key(query)
        entry = self._entry(key)
        state = self.status(query)["state"]
        if state == "fresh" and entry.payload is not None:
            return deepcopy(entry.payload)

        task = self._tasks.get(key)
        if task is None:
            task = asyncio.create_task(self._load(key, entry, loader))
            self._tasks[key] = task
            self._observe_background_task(task)

        if state == "stale" and entry.payload is not None:
            # Do not await; refresh continues in background.
            return deepcopy(entry.payload)

        try:
            return deepcopy(await asyncio.shield(task))
        except ForensicEndpointUnavailable:
            # Known verdict with freshness marking: prefer last good over a
            # cold QUERY ERROR when a prior successful load exists (F-02).
            if entry.revoked_reason is not None:
                if entry.revoked_payload is not None:
                    return deepcopy(entry.revoked_payload)
                raise
            if entry.payload is not None:
                return deepcopy(entry.payload)
            raise

    @staticmethod
    def _observe_background_task(task: asyncio.Task[dict[str, object]]) -> None:
        """Retrieve background exceptions so the event loop does not warn.

        Cold waiters still observe the same failure when they await ``task``.
        """

        def _done(done: asyncio.Task[dict[str, object]]) -> None:
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None:
                _LOG.warning(
                    "selected_run_status background refresh failed: %s",
                    type(exc).__name__,
                    exc_info=exc,
                )

        task.add_done_callback(_done)

    async def _load(
        self,
        key: StatusKey,
        entry: _Entry,
        loader: StatusLoader,
    ) -> dict[str, object]:
        try:
            payload = await loader()
            if _is_query_error_payload(payload):
                # Keep last good snapshot; do not promote error frames to fresh.
                reason = _payload_reason(payload) or "QUERY_ERROR"
                entry.error = reason
                if reason in _INTEGRITY_REASONS:
                    entry.revoked_reason = reason
                    entry.revoked_payload = deepcopy(payload)
                if _is_transient_source_failure(payload) and entry.payload is not None:
                    if entry.revoked_reason is not None:
                        return deepcopy(entry.revoked_payload or payload)
                    # Temporary source failure: serve known verdict (F-02).
                    return deepcopy(entry.payload)
                # Integrity / confirmed assessment errors reach the caller;
                # the prior snapshot is history until a successful refresh.
                return deepcopy(payload)
            entry.payload = deepcopy(payload)
            entry.completed_at = monotonic()
            entry.error = None
            entry.revoked_reason = None
            entry.revoked_payload = None
            return deepcopy(payload)
        except (ForensicEndpointUnavailable, ValueError, OSError, RuntimeError) as exc:
            entry.error = (
                exc.reason
                if isinstance(exc, ForensicEndpointUnavailable)
                else type(exc).__name__
            )
            if (
                isinstance(exc, ForensicEndpointUnavailable)
                and exc.reason in _INTEGRITY_REASONS
            ):
                entry.revoked_reason = exc.reason
                entry.revoked_payload = None
            raise
        finally:
            self._tasks.pop(key, None)

    async def close(self) -> None:
        self._closed = True
        if not self._tasks:
            return
        pending = tuple(self._tasks.values())
        _done, still = await asyncio.wait(pending, timeout=_CLOSE_TIMEOUT_SECONDS)
        for task in still:
            task.cancel()
        if still:
            # Drain cancellations inside the same shutdown budget; do not start
            # another full timeout window.
            await asyncio.gather(*still, return_exceptions=True)


__all__ = [
    "FRESH_SECONDS",
    "MAX_AGE_SECONDS",
    "MAX_ENTRIES",
    "SelectedRunStatusCache",
    "selected_run_status_key",
]
