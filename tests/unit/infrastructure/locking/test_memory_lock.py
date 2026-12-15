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
"""Unit tests for workflow local-runtime locking semantics."""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from bioetl.infrastructure.locking import MemoryLock
from bioetl.application.core.config import LockConfig
from bioetl.domain.types import RunID, RunType


@pytest.mark.asyncio
async def test_memory_lock_prevents_duplicate_workflow_key_within_one_process() -> None:
    lock = MemoryLock()
    owner_a = RunID(UUID("00000000-0000-0000-0000-000000000111"))
    owner_b = RunID(UUID("00000000-0000-0000-0000-000000000222"))

    first = await lock.acquire("workflow:chembl_core", owner_a, exclusive=True)
    second = await lock.acquire("workflow:chembl_core", owner_b, exclusive=True)

    assert first is not None
    assert second is None
    assert await lock.release("workflow:chembl_core", owner_a, exclusive=True) is True
    third = await lock.acquire("workflow:chembl_core", owner_b, exclusive=True)
    assert third is not None
    await lock.aclose()


@pytest.mark.asyncio
async def test_memory_lock_rejects_reentry_and_non_owner_release() -> None:
    lock = MemoryLock()
    owner = RunID(UUID("00000000-0000-0000-0000-000000000121"))
    other = RunID(UUID("00000000-0000-0000-0000-000000000122"))
    key = "pipeline"

    try:
        token = await lock.acquire(key, owner)
        assert token is not None
        assert await lock.acquire(key, owner) is None
        assert await lock.acquire(key, owner, wait=True, wait_timeout=0) is None
        assert await lock.release(key, other) is False
        assert await lock.validate_owner(key, owner) is True
        assert await lock.validate_fencing_token(key, token) is True
        assert await lock.release(key, owner) is True
        assert await lock.acquire(key, other) is not None
    finally:
        await lock.aclose()


@pytest.mark.asyncio
async def test_same_owner_waits_for_release_before_reacquiring() -> None:
    lock = MemoryLock()
    owner = RunID(UUID("00000000-0000-0000-0000-000000000123"))
    key = "pipeline"
    waiter = None
    try:
        assert await lock.acquire(key, owner) is not None
        waiter = asyncio.create_task(
            lock.acquire(key, owner, wait=True, wait_timeout=2)
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(waiter), timeout=0.15)
        assert await lock.release(key, owner) is True
        assert await asyncio.wait_for(waiter, timeout=1) is not None
    finally:
        if waiter is not None and not waiter.done():
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        await lock.aclose()


@pytest.mark.asyncio
async def test_memory_lock_missing_and_wrong_owner_operations_fail_closed() -> None:
    """Release/heartbeat never mutate a missing lock or another owner's lease."""
    lock = MemoryLock()
    owner_a = RunID(UUID("00000000-0000-0000-0000-000000000311"))
    owner_b = RunID(UUID("00000000-0000-0000-0000-000000000322"))

    assert await lock.release("missing", owner_a) is False
    assert await lock.heartbeat("missing", owner_a) is False
    token = await lock.acquire("pipeline", owner_a, ttl=30)
    assert token is not None
    assert await lock.heartbeat("pipeline", owner_b) is False
    assert await lock.heartbeat("pipeline", owner_a) is True
    assert await lock.validate_owner("pipeline", owner_a) is True

    await lock.aclose()


@pytest.mark.asyncio
async def test_memory_lock_zero_wait_timeout_returns_without_polling() -> None:
    """A bounded waiter returns immediately when its timeout budget is zero."""
    lock = MemoryLock()
    owner_a = RunID(UUID("00000000-0000-0000-0000-000000000411"))
    owner_b = RunID(UUID("00000000-0000-0000-0000-000000000422"))
    assert await lock.acquire("pipeline", owner_a) is not None

    token = await lock.acquire("pipeline", owner_b, wait=True, wait_timeout=0)

    assert token is None
    await lock.aclose()


@pytest.mark.asyncio
async def test_memory_lock_ttl_acquire_starts_periodic_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TTL lease activates the background expiry sweep."""
    lock = MemoryLock(ttl_check_interval=0.001)
    swept = asyncio.Event()
    original_release_expired = lock._release_expired_locks

    async def _record_sweep() -> None:
        await original_release_expired()
        swept.set()

    monkeypatch.setattr(lock, "_release_expired_locks", _record_sweep)
    owner = RunID(UUID("00000000-0000-0000-0000-000000000511"))

    assert await lock.acquire("pipeline", owner, ttl=30) is not None
    await asyncio.wait_for(swept.wait(), timeout=1.0)

    await lock.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("first", list(RunType))
@pytest.mark.parametrize("second", list(RunType))
@pytest.mark.parametrize("wait", [False, True])
async def test_pipeline_modes_contend_for_one_entity(
    first: RunType, second: RunType, wait: bool
) -> None:
    """REQ-BACKFILL-002: shared and exclusive key forms serialize writers."""
    lock = MemoryLock()
    a, b = RunID(UUID(int=1)), RunID(UUID(int=2))
    left = LockConfig.for_pipeline("chembl", "activity", first)
    right = LockConfig.for_pipeline("chembl", "activity", second)
    try:
        previous = await lock.acquire(left.lock_key, a, exclusive=left.exclusive)
        assert previous is not None
        assert await lock.acquire("lock:chembl_assay", b) is not None
        assert (
            await lock.acquire(
                right.lock_key, b, wait=wait, wait_timeout=0, exclusive=right.exclusive
            )
            is None
        )
        assert await lock.validate_fencing_token(left.lock_key, previous)
        if wait:
            pending = asyncio.create_task(
                lock.acquire(
                    right.lock_key,
                    b,
                    wait=True,
                    wait_timeout=2,
                    exclusive=right.exclusive,
                )
            )
            await asyncio.sleep(0)
            assert not pending.done()
        assert await lock.release(left.lock_key, a, exclusive=left.exclusive)
        current = (
            await asyncio.wait_for(pending, timeout=1)
            if wait
            else await lock.acquire(right.lock_key, b, exclusive=right.exclusive)
        )
        assert current is not None
        assert current.key == right.lock_key
        assert await lock.validate_fencing_token(right.lock_key, current)
        assert not await lock.validate_fencing_token(left.lock_key, previous)
    finally:
        await lock.aclose()


@pytest.mark.asyncio
async def test_closed_memory_lock_refuses_a_new_ttl_lease() -> None:
    lock = MemoryLock()
    owner = RunID(UUID(int=1))
    await lock.aclose()

    assert await lock.acquire("workflow:closed", owner, ttl=1) is None
    assert not await lock.release("workflow:closed", owner)
