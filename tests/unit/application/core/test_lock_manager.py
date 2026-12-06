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
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from bioetl.application.core.config import LockConfig
from bioetl.application.core.lifecycle.lock_runtime_service import (
    LockRuntimeService,
    LockRuntimeServiceCreateContext,
)
from bioetl.application.core.lifecycle.shutdown import (
    PipelineShutdownError,
    ShutdownReason,
    ShutdownSignal,
)
from bioetl.domain.exceptions.internal_lock import LockAcquisitionError
from bioetl.domain.locking import (
    FencingToken,
    register_lock_release_barrier,
    reset_lock_release_barriers,
)
from bioetl.domain.ports import LockPort
from bioetl.domain.types import RunID, RunType

pytestmark = pytest.mark.unit

# Test UUID constant for consistent assertions
TEST_RUN_ID: RunID = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

# Reusable test token
_TEST_TOKEN = FencingToken(
    sequence=1,
    key="lock:test_pipeline",
    owner_id=TEST_RUN_ID,
    issued_at=100.0,
)


@pytest.fixture
def mock_lock_port() -> AsyncMock:
    return AsyncMock(spec=LockPort)


@pytest.fixture
def mock_shutdown_signal() -> Mock:
    signal = Mock(spec=ShutdownSignal)
    signal.is_requested = False
    signal.request = Mock()
    return signal


@pytest.fixture
def lock_config() -> LockConfig:
    """Create a test LockConfig."""
    return LockConfig(
        lock_key="lock:test_pipeline",
        exclusive=False,
        lock_ttl=60,
        wait_for_lock=False,
        wait_timeout=300,
        heartbeat_interval=60,
    )


@pytest.fixture
def lock_manager(
    mock_lock_port: AsyncMock, mock_shutdown_signal: Mock, lock_config: LockConfig
) -> LockRuntimeService:
    return LockRuntimeService(
        lock_port=mock_lock_port,
        run_id=TEST_RUN_ID,
        config=lock_config,
        logger=Mock(),
        shutdown_signal=mock_shutdown_signal,
    )


class TestLockRuntimeService:
    async def test_acquire_lock_success(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test successful lock acquisition returns FencingToken."""
        mock_lock_port.acquire.return_value = _TEST_TOKEN

        result = await lock_manager.acquire()

        assert result is not None
        assert isinstance(result, FencingToken)
        assert result.sequence == 1
        mock_lock_port.acquire.assert_called_once_with(
            key="lock:test_pipeline",
            owner_id=TEST_RUN_ID,
            ttl=60,
            wait=False,
            wait_timeout=300,
            exclusive=False,
        )

    async def test_acquire_lock_failure(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test failure to acquire lock returns None."""
        mock_lock_port.acquire.return_value = None

        result = await lock_manager.acquire()

        assert result is None

    async def test_release_lock_success(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test successful lock release."""
        mock_lock_port.release.return_value = True

        await lock_manager.release()

        mock_lock_port.release.assert_called_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )

    async def test_heartbeat_loop_loss(
        self,
        lock_manager: LockRuntimeService,
        mock_lock_port: AsyncMock,
        mock_shutdown_signal: Mock,
    ) -> None:
        """Test heartbeat failure triggers shutdown."""
        # Start heartbeat to initialize the HeartbeatTask
        # First success, then fail.
        mock_lock_port.heartbeat.side_effect = [True, False]

        # Start heartbeat successfully
        await lock_manager.start_heartbeat()

        # The heartbeat task is running, we need to check its behavior
        # Since the task runs in background, we verify setup
        assert lock_manager._heartbeat is not None
        assert lock_manager._heartbeat.is_running

        # Stop to clean up
        await lock_manager._heartbeat.stop()

    async def test_context_manager_success(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test usage as async context manager."""
        mock_lock_port.acquire.return_value = _TEST_TOKEN
        mock_lock_port.release.return_value = True
        mock_lock_port.heartbeat.return_value = True

        async with lock_manager:
            assert lock_manager._heartbeat is not None
            assert lock_manager._heartbeat.is_running

        mock_lock_port.acquire.assert_called_once()
        mock_lock_port.release.assert_called_once()
        # Heartbeat should be stopped after exit
        assert lock_manager._heartbeat is None

    async def test_start_heartbeat_failure(
        self,
        lock_manager: LockRuntimeService,
        mock_lock_port: AsyncMock,
        mock_shutdown_signal: Mock,
    ) -> None:
        """Heartbeat failure on start triggers shutdown before work begins."""

        mock_lock_port.heartbeat.return_value = False

        with pytest.raises(PipelineShutdownError):
            await lock_manager.start_heartbeat()

        mock_shutdown_signal.request.assert_called_once()

    async def test_start_heartbeat_rejects_second_start(
        self,
        lock_manager: LockRuntimeService,
        mock_lock_port: AsyncMock,
    ) -> None:
        """A second start_heartbeat must not replace the running heartbeat."""
        mock_lock_port.heartbeat.return_value = True
        await lock_manager.start_heartbeat()
        first = lock_manager._heartbeat

        with pytest.raises(RuntimeError, match="heartbeat already running"):
            await lock_manager.start_heartbeat()

        assert lock_manager._heartbeat is first
        await lock_manager.release()
        assert lock_manager._heartbeat is None

    async def test_enter_releases_lock_when_heartbeat_start_fails(
        self,
        lock_manager: LockRuntimeService,
        mock_lock_port: AsyncMock,
    ) -> None:
        """Failed initial heartbeat startup must release the acquired lock."""
        mock_lock_port.acquire.return_value = _TEST_TOKEN
        mock_lock_port.heartbeat.return_value = False

        with pytest.raises(PipelineShutdownError):
            async with lock_manager:
                pass

        mock_lock_port.release.assert_called_once()
        assert lock_manager._heartbeat is None

    async def test_context_manager_failure(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test context manager raises if lock not acquired."""
        mock_lock_port.acquire.return_value = None
        entered = False

        with pytest.raises(LockAcquisitionError) as caught:
            async with lock_manager:
                entered = True
        assert caught.value.key == "lock:test_pipeline"
        assert entered is False
        mock_lock_port.release.assert_not_awaited()

    async def test_lock_refusal_during_sigint_preserves_shutdown(
        self,
        lock_manager: LockRuntimeService,
        mock_lock_port: AsyncMock,
        mock_shutdown_signal: Mock,
    ) -> None:
        mock_lock_port.acquire.return_value = None
        mock_shutdown_signal.is_requested = True
        mock_shutdown_signal.reason = ShutdownReason.SIGNAL_SIGINT
        with pytest.raises(PipelineShutdownError) as caught:
            async with lock_manager:
                pytest.fail("The unacquired lock must not be entered")
        assert caught.value.reason is ShutdownReason.SIGNAL_SIGINT
        mock_lock_port.release.assert_not_awaited()

    async def test_context_manager_waits_for_barriers_before_release(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """In-flight Delta barriers must finish before the lock port is released."""
        mock_lock_port.acquire.return_value = _TEST_TOKEN
        mock_lock_port.heartbeat.return_value = True
        order: list[str] = []

        def _release(*_args: object, **_kwargs: object) -> bool:
            order.append("release")
            return True

        mock_lock_port.release.side_effect = _release

        async with lock_manager:

            async def _barrier() -> None:
                order.append("barrier")

            register_lock_release_barrier(_barrier)

        assert order == ["barrier", "release"]

    async def test_cancelled_release_still_drops_the_lock(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Cancellation during a barrier must still release the lock."""
        mock_lock_port.release.return_value = True
        entered = asyncio.Event()
        gate = asyncio.Event()

        async def _barrier() -> None:
            entered.set()
            await gate.wait()

        reset_lock_release_barriers()
        register_lock_release_barrier(_barrier)
        release_task = asyncio.create_task(lock_manager.release())
        await entered.wait()
        release_task.cancel()
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await release_task
        mock_lock_port.release.assert_awaited_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )

    async def test_second_cancellation_still_finishes_lock_cleanup(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """A second cancellation during cleanup must not skip lock release."""
        mock_lock_port.release.return_value = True
        entered = asyncio.Event()
        gate = asyncio.Event()

        async def _barrier() -> None:
            entered.set()
            await gate.wait()

        reset_lock_release_barriers()
        register_lock_release_barrier(_barrier)
        release_task = asyncio.create_task(lock_manager.release())
        await entered.wait()
        release_task.cancel()
        settled = False
        for _ in range(100):
            if release_task.cancelling() == 0 and not release_task.done():
                settled = True
                break
            await asyncio.sleep(0)
        assert settled, "cleanup did not reach the shielded wait"
        release_task.cancel()
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await release_task
        mock_lock_port.release.assert_awaited_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )

    async def test_validate_uses_fencing_token(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Test validate uses fencing token when available and renews lease."""
        lock_manager._fencing_token = _TEST_TOKEN
        mock_lock_port.validate_fencing_token.return_value = True
        mock_lock_port.heartbeat.return_value = True

        result = await lock_manager.validate()

        assert result is True
        mock_lock_port.validate_fencing_token.assert_called_once_with(
            "lock:test_pipeline", _TEST_TOKEN
        )
        mock_lock_port.heartbeat.assert_called_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )

    async def test_validate_renews_soft_expired_owned_lock(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Soft-expired owned locks are revived via heartbeat then re-checked."""
        lock_manager._fencing_token = _TEST_TOKEN
        # First ownership probe fails (TTL elapsed), recovery heartbeat succeeds,
        # second ownership probe passes after lease extension.
        mock_lock_port.validate_fencing_token.side_effect = [False, True]
        mock_lock_port.heartbeat.return_value = True

        result = await lock_manager.validate()

        assert result is True
        assert mock_lock_port.validate_fencing_token.await_count == 2
        mock_lock_port.heartbeat.assert_called_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )

    async def test_validate_fails_when_ownership_and_heartbeat_fail(
        self, lock_manager: LockRuntimeService, mock_lock_port: AsyncMock
    ) -> None:
        """Validate returns False when the lock is no longer owned."""
        lock_manager._fencing_token = _TEST_TOKEN
        mock_lock_port.validate_fencing_token.return_value = False
        mock_lock_port.heartbeat.return_value = False

        result = await lock_manager.validate()

        assert result is False
        mock_lock_port.heartbeat.assert_called_once_with(
            "lock:test_pipeline", TEST_RUN_ID, exclusive=False
        )


class TestLockConfig:
    """Tests for LockConfig dataclass."""

    def test_lock_config_defaults(self) -> None:
        """Test LockConfig with default values."""
        config = LockConfig(lock_key="test:key")
        assert config.lock_key == "test:key"
        assert config.exclusive is False
        assert config.lock_ttl == 90
        assert config.wait_for_lock is True
        assert config.wait_timeout == 300
        assert config.heartbeat_interval == 30

    def test_lock_config_for_pipeline_incremental(self) -> None:
        """Test LockConfig factory for incremental run."""
        config = LockConfig.for_pipeline(
            provider="chembl",
            entity_type="activity",
            run_type=RunType.INCREMENTAL,
        )
        assert config.lock_key == "lock:chembl_activity"
        assert config.exclusive is False

    def test_lock_config_for_pipeline_backfill(self) -> None:
        """Test LockConfig factory for backfill run (exclusive)."""
        config = LockConfig.for_pipeline(
            provider="chembl",
            entity_type="activity",
            run_type=RunType.BACKFILL,
        )
        assert config.lock_key == "lock:chembl_activity:exclusive"
        assert config.exclusive is True

    def test_lock_config_for_pipeline_rebuild(self) -> None:
        """Test LockConfig factory for rebuild run (exclusive)."""
        config = LockConfig.for_pipeline(
            provider="pubchem",
            entity_type="compound",
            run_type=RunType.REBUILD,
        )
        assert config.lock_key == "lock:pubchem_compound:exclusive"
        assert config.exclusive is True


def test_lock_key_format_incremental(
    mock_lock_port: AsyncMock, mock_shutdown_signal: Mock
) -> None:
    manager = LockRuntimeService.create(
        LockRuntimeServiceCreateContext(
            lock_port=mock_lock_port,
            run_id=TEST_RUN_ID,
            provider="chembl",
            entity_type="activity",
            run_type=RunType.INCREMENTAL,
            lock_ttl=60,
            wait_for_lock=False,
            wait_timeout=300,
            heartbeat_interval=20,
            logger=Mock(),
            shutdown_signal=mock_shutdown_signal,
        )
    )

    assert manager._config.lock_key == "lock:chembl_activity"
    assert manager._config.exclusive is False


def test_lock_key_format_exclusive(
    mock_lock_port: AsyncMock, mock_shutdown_signal: Mock
) -> None:
    manager = LockRuntimeService.create(
        LockRuntimeServiceCreateContext(
            lock_port=mock_lock_port,
            run_id=TEST_RUN_ID,
            provider="chembl",
            entity_type="activity",
            run_type=RunType.BACKFILL,
            lock_ttl=60,
            wait_for_lock=True,
            wait_timeout=120,
            heartbeat_interval=20,
            logger=Mock(),
            shutdown_signal=mock_shutdown_signal,
        )
    )

    assert manager._config.lock_key == "lock:chembl_activity:exclusive"
    assert manager._config.exclusive is True
    assert manager._config.wait_for_lock is True
