"""Repair unpublished target classification evidence for a run."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationArtifactReference,
    )


def hydrate_published_from_store(
    state: TargetClassificationRunState, run_id: str
) -> tuple[str, ...]:
    """Reload durable published and expected row identities after restart."""
    inspect = getattr(state.evidence, "inspect_run", None)
    if not callable(inspect):
        return tuple(sorted(state._published.get(run_id, set())))
    inspection = inspect(run_id=run_id)
    published = set(inspection.published_row_ids)
    state._published[run_id] = published
    if inspection.expected_row_ids:
        state._expected[run_id] = set(inspection.expected_row_ids)
    return tuple(sorted(published))


def expected_for(state: TargetClassificationRunState, run_id: str) -> tuple[str, ...]:
    """Collect all known row identities for recovery or finalization."""
    expected = set(state._expected.get(run_id, set()))
    expected.update(state._published.get(run_id, set()))
    for failed_key, result in state._failed_publications.items():
        if failed_key[0] == run_id:
            expected.add(result.input_row_id)
    for detached_key, result in state._detached.items():
        if detached_key[0] == run_id:
            expected.add(result.input_row_id)
    for pending_key, result in state._pending.items():
        if pending_key[0] == run_id:
            expected.add(result.input_row_id)
    return tuple(sorted(expected))


def repair_failed_publications(
    state: TargetClassificationRunState, run_id: str
) -> TargetClassificationArtifactReference:
    """Idempotently republish failed rows under the original profile pins."""
    failed_keys = sorted(key for key in state._failed_publications if key[0] == run_id)
    detached_keys = sorted(key for key in state._detached if key[0] == run_id)
    try:
        for failed_key in failed_keys:
            result = state._failed_publications[failed_key]
            state.evidence.publish_result(
                result, run_id=failed_key[0], batch_id=failed_key[1]
            )
            state._published.setdefault(failed_key[0], set()).add(result.input_row_id)
            del state._failed_publications[failed_key]
        for detached_key in detached_keys:
            result = state._detached[detached_key]
            state.evidence.publish_result(
                result, run_id=detached_key[0], batch_id=detached_key[1]
            )
            state._published.setdefault(detached_key[0], set()).add(result.input_row_id)
            del state._detached[detached_key]
    except (OSError, ValueError, RuntimeError) as exc:
        state._mark_incomplete(
            run_id,
            stage="repair",
            reason=type(exc).__name__,
            expected_row_ids=state._expected_for(run_id),
        )
        raise
    return state.finalize_run_id(run_id)
