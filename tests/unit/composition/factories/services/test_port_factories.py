# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for port factory functions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from bioetl.composition.factories.services.port_factories import (
    create_checkpoint,
    create_lock,
    create_metrics,
    create_quarantine,
    is_metrics_port_like,
)
from bioetl.domain.ports import CheckpointPort, LockPort, MetricsPort, QuarantinePort
from bioetl.domain.types import RunID
from bioetl.infrastructure.config._base import Settings


@dataclass(frozen=True, slots=True)
class _StorageContext:
    checkpoints_path: Path


@pytest.fixture
def storage_ctx(tmp_path: Path) -> _StorageContext:
    return _StorageContext(checkpoints_path=tmp_path)


@pytest.mark.unit
def test_create_lock_returns_lock_port() -> None:
    """create_lock returns an instance satisfying LockPort."""
    lock = create_lock()
    assert isinstance(lock, LockPort)


@pytest.mark.asyncio
@pytest.mark.parametrize("other_key", ["lock:p_e", "lock:p_e:exclusive"])
async def test_pipeline_ports_share_claims_but_close_independently(
    other_key: str,
) -> None:
    """REQ-BACKFILL-003: two service lifetimes share one exclusion domain."""
    first, second, observer = create_lock(), create_lock(), create_lock()
    key, independent = "lock:p_e", "lock:p_other"
    a, b = RunID(UUID(int=1)), RunID(UUID(int=2))
    try:
        old = await first.acquire(key, a, ttl=30)
        assert old is not None
        assert await second.acquire(other_key, b) is None
        assert not await second.release(key, a)
        assert await second.acquire(independent, b, ttl=30) is not None
        assert await first.release(key, a)
        new = await second.acquire(other_key, a)
        assert new is not None and new.sequence > old.sequence
        assert not await second.validate_fencing_token(key, old)
        await first.aclose()
        assert await second.validate_fencing_token(other_key, new)
        assert await second.validate_owner(independent, b)
        assert await observer.acquire(key, b) is None
        await second.aclose()
        assert await observer.acquire(key, b) is not None
        assert await observer.acquire(independent, a) is not None
    finally:
        await first.aclose()
        await second.aclose()
        await observer.aclose()


@pytest.mark.asyncio
async def test_closing_waiter_does_not_leave_an_orphan_claim() -> None:
    """Closing a service also stops a pending retry from acquiring later."""
    holder, waiter = create_lock(), create_lock()
    key = "lock:waiting"
    owner = RunID(UUID(int=7))
    try:
        assert await holder.acquire(key, owner) is not None
        pending = asyncio.create_task(
            waiter.acquire(key, owner, wait=True, wait_timeout=2)
        )
        await asyncio.sleep(0)
        assert not pending.done()
        await waiter.aclose()
        assert await holder.release(key, owner)
        assert await asyncio.wait_for(pending, timeout=1) is None
        assert await holder.acquire(key, owner) is not None
    finally:
        await holder.aclose()
        await waiter.aclose()


@pytest.mark.unit
def test_create_checkpoint_returns_checkpoint_port(
    storage_ctx: _StorageContext,
) -> None:
    """create_checkpoint returns an instance satisfying CheckpointPort."""
    checkpoint = create_checkpoint(storage_ctx)
    assert isinstance(checkpoint, CheckpointPort)


@pytest.mark.unit
def test_create_quarantine_returns_quarantine_port(tmp_path: Path) -> None:
    """create_quarantine returns an instance satisfying QuarantinePort."""
    settings = Settings(data_dir=tmp_path)
    quarantine = create_quarantine(settings)
    assert isinstance(quarantine, QuarantinePort)


@pytest.mark.unit
def test_create_metrics_with_prometheus_enabled() -> None:
    """create_metrics returns PrometheusMetrics when enabled."""
    settings = Settings(metrics_enabled=True)
    metrics = create_metrics(settings)
    assert isinstance(metrics, MetricsPort)


@pytest.mark.unit
def test_create_metrics_with_noop() -> None:
    """create_metrics returns NoOpMetrics when disabled."""
    settings = Settings(metrics_enabled=False)
    metrics = create_metrics(settings)
    assert isinstance(metrics, MetricsPort)


@pytest.mark.unit
def test_is_metrics_port_like_true() -> None:
    """is_metrics_port_like returns True for objects with all required methods."""
    candidate = MagicMock(
        spec=[
            "observe_histogram",
            "increment_counter",
            "set_gauge",
            "close",
        ]
    )
    assert is_metrics_port_like(candidate) is True


@pytest.mark.unit
def test_is_metrics_port_like_false_missing_method() -> None:
    """is_metrics_port_like returns False when a method is missing."""

    @dataclass
    class _IncompleteMetricsPort:
        def observe_histogram(self, *args: object, **kwargs: object) -> None:
            return None

        def increment_counter(self, *args: object, **kwargs: object) -> None:
            return None

        def close(self) -> None:
            return None

    candidate = _IncompleteMetricsPort()
    assert is_metrics_port_like(candidate) is False
