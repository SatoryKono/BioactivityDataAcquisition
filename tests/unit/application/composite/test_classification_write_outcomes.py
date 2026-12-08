"""Evidence must survive write outcomes that do not prove non-commit."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    commit_joined_classification,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_run_id,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


@pytest.fixture
def targets(tmp_path):
    return MergedTransactionTargets(
        str((tmp_path / "silver").resolve()),
        str((tmp_path / "gold").resolve()),
        "silver-table",
        "gold-table",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OSError("ambiguous"), asyncio.CancelledError()])
async def test_write_failure_retains_sealed_evidence(
    error: BaseException, targets
) -> None:
    stage = Mock()
    write = AsyncMock(side_effect=error)

    with pytest.raises(type(error)):
        await commit_joined_classification(stage, "run", write, targets=targets)

    stage.seal.assert_called_once_with("run", targets)
    stage.record_write_failure.assert_called_once_with("run", error)
    stage.abandon.assert_not_called()
    stage.commit.assert_not_called()


@pytest.mark.asyncio
async def test_successful_write_commits_evidence(targets) -> None:
    stage = Mock()
    write = AsyncMock()

    await commit_joined_classification(stage, "run", write, targets=targets)

    write.assert_awaited_once()
    stage.seal.assert_called_once_with("run", targets)
    stage.commit.assert_called_once_with("run")
    stage.record_write_failure.assert_not_called()


@pytest.mark.asyncio
async def test_locked_destination_refusal_abandons_unsealed_attempt(targets) -> None:
    session = Mock(mode="enrich")
    replay_capture = Mock()
    stage = CompositeTargetClassification(session, replay_capture=replay_capture)
    stage.bind_destination_validator(
        Mock(side_effect=ValueError("destination drifted"))
    )
    write = AsyncMock()

    with pytest.raises(ValueError, match="destination drifted"):
        await commit_joined_classification(stage, "run", write, targets=targets)

    session.abandon_detached.assert_called_once_with(
        composite_classification_run_id("run")
    )
    replay_capture._abort.assert_called_once_with()
    session.seal_detached.assert_not_called()
    session.record_detached_write_failure.assert_not_called()
    session.commit_detached.assert_not_called()
    write.assert_not_awaited()
