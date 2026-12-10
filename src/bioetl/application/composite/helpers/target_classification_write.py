"""Publish classification evidence around a paired Composite write."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from bioetl.domain.types.merged_transaction import (
    MergedTransactionIdentity as SealIdentity,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets

if TYPE_CHECKING:
    from bioetl.application.composite.helpers.target_classification_stage import (
        CompositeTargetClassification,
    )


async def commit_joined_classification(
    stage: CompositeTargetClassification | None,
    run_id: str,
    write: Callable[[], Awaitable[None]],
    *,
    targets: MergedTransactionTargets | None,
    on_seal: Callable[[SealIdentity | None], None] | None = None,
) -> None:
    """Preserve sealed evidence on an ambiguous write failure."""
    if stage is not None:
        if targets is None:
            raise ValueError("classified merge requires physical output targets")
        identity = stage.seal(run_id, targets)
        if on_seal is not None:
            on_seal(identity)
    try:
        await write()
    except BaseException as error:
        if stage is not None:
            stage.record_write_failure(run_id, error)
        raise
    if stage is not None:
        stage.commit(run_id)
