"""Repair unpublished target classification evidence for a run."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.services.target_runtime.classification_support import (
    _EVIDENCE_ERRORS,
    record_stage,
)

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


def commit_detached(
    state: TargetClassificationRunState, run_id: str
) -> TargetClassificationArtifactReference:
    """Publish every detached row for ``run_id``, then complete the run."""
    if run_id not in state._sealed:
        raise RuntimeError(
            "classification write attempt was not sealed in this process"
        )
    attempt = state._attempts[run_id]
    try:
        state.evidence.commit_attempt(run_id=run_id, attempt_id=attempt)
        recovered = state.evidence.recover_run(run_id=run_id, attempt_id=attempt)
        state._published.setdefault(run_id, set()).update(recovered)
        pending = sorted(key for key in state._detached if key[0] == run_id)
        for key in pending:
            result = state._detached[key]
            state.evidence.publish_result(result, run_id=key[0], batch_id=key[1])
            state._published.setdefault(key[0], set()).add(result.input_row_id)
            del state._detached[key]
    except _EVIDENCE_ERRORS as exc:
        state._mark_incomplete(
            run_id,
            stage="publish",
            reason=type(exc).__name__,
            expected_row_ids=state._expected_for(run_id),
        )
        raise
    return finalize_run_id(state, run_id)


def finalize_run_id(
    state: TargetClassificationRunState, run_id: str
) -> TargetClassificationArtifactReference:
    """Complete one run occurrence after its rows have been published."""
    if any(
        key[0] == run_id
        for pending in (state._pending, state._detached, state._failed_publications)
        for key in pending
    ):
        state._mark_incomplete(
            run_id,
            stage="finalize",
            reason="pending_evidence",
            expected_row_ids=state._expected_for(run_id),
        )
        raise RuntimeError("classification evidence is pending; repair before finalize")
    # Keep the durable expected set (A+B), not only currently published rows.
    expected = state._expected_for(run_id)
    try:
        reference = state.evidence.finalize_run(
            run_id=run_id, expected_row_ids=expected
        )
    except _EVIDENCE_ERRORS as exc:
        state._mark_incomplete(
            run_id,
            stage="finalize",
            reason=type(exc).__name__,
            expected_row_ids=expected,
        )
        raise
    record_stage(
        verdict="OK",
        reason="verified_target_classification_evidence",
        run_id=run_id,
        stage="finalize",
        mode=state.mode,
        facts={
            "snapshot_manifest_sha256": state.classifier.snapshot_manifest_sha256,
            "profile_sha256": state.classifier.profile_sha256,
            "normalization_version": state.normalization_version,
            "rules_version": state.rules_version,
            "classification_schema_version": state.classification_schema_version,
            "matching_policy_version": state.matching_policy_version,
            "row_count": len(expected),
            "evidence_manifest_uri": reference.uri,
            "evidence_manifest_sha256": reference.sha256,
        },
    )
    return reference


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
    return finalize_run_id(state, run_id)
