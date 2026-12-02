"""Run-scoped classification with separate pure and evidence-publication phases."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from bioetl.application.services.run_reports.observations import (
    record_run_observation,
    run_observations,
)
from bioetl.domain.types import JsonDict
from bioetl.domain.types.merged_transaction import (
    MergedTransactionIdentity,
    MergedTransactionTargets,
)

if TYPE_CHECKING:
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationArtifactReference,
        TargetClassificationResult,
    )
    from bioetl.domain.ports import (
        TargetClassificationEvidencePort,
        TargetClassificationPort,
    )

_EVIDENCE_DOMAIN = "Target Classification"
_FAILURE_STAGES = frozenset({"publish", "finalize", "repair"})
_EVIDENCE_ERRORS = (OSError, ValueError, RuntimeError)
_BINDING_PROFILE_FIELDS = frozenset(
    {
        "acceptance_sha256",
        "acceptance_uri",
        "reference_pins",
        "reference_uris",
        "classification_schema_version",
        "table_contract",
    }
)


def _record_stage(
    *,
    verdict: str,
    reason: str,
    run_id: str,
    stage: str,
    mode: str,
    facts: Mapping[str, object] | None = None,
) -> None:
    payload: dict[str, object] = {
        "run_id": run_id,
        "mode": mode,
        "stage": stage,
        "failure_reason": reason if verdict != "OK" else None,
    }
    if facts:
        payload.update(facts)
    previous = run_observations().get(_EVIDENCE_DOMAIN, {}) if verdict == "OK" else {}
    previous_facts = previous.get("facts")
    record_run_observation(
        _EVIDENCE_DOMAIN,
        verdict=verdict,
        reason=reason,
        facts=payload,
        replace_provisional=(
            previous.get("verdict") == "INCOMPLETE"
            and isinstance(previous_facts, Mapping)
            and previous_facts.get("run_id") == run_id
        ),
    )


@dataclass(slots=True)
class TargetClassificationRunState:
    """Keep filesystem effects out of transformer classification callbacks."""

    classifier: TargetClassificationPort
    evidence: TargetClassificationEvidencePort
    mode: Literal["shadow", "enrich"]
    normalization_version: str
    rules_version: str
    classification_schema_version: str
    matching_policy_version: str
    _pending: dict[tuple[str, str, int], TargetClassificationResult] = field(
        default_factory=dict, init=False
    )
    _failed_publications: dict[tuple[str, str, int], TargetClassificationResult] = (
        field(default_factory=dict, init=False)
    )
    _detached: dict[tuple[str, str, str], TargetClassificationResult] = field(
        default_factory=dict, init=False
    )
    _published: dict[str, set[str]] = field(default_factory=dict, init=False)
    _expected: dict[str, set[str]] = field(default_factory=dict, init=False)
    _attempts: dict[str, str] = field(default_factory=dict, init=False)
    _sealed: set[str] = field(default_factory=set, init=False)

    @staticmethod
    def _key(context: PipelineContext, index: int) -> tuple[str, str, int]:
        return (str(context.run_id), str(context.source_batch_id or "direct"), index)

    def _mark_incomplete(
        self,
        run_id: str,
        *,
        stage: str,
        reason: str,
        expected_row_ids: tuple[str, ...],
    ) -> None:
        marker = getattr(self.evidence, "mark_run_incomplete", None)
        if not callable(marker):
            return
        if stage not in _FAILURE_STAGES:
            raise ValueError("unsupported classification evidence failure stage")
        marker(
            run_id=run_id,
            stage=stage,
            reason=reason,
            expected_row_ids=expected_row_ids,
            status="recovery_required",
        )
        _record_stage(
            verdict="INCOMPLETE",
            reason=reason,
            run_id=run_id,
            stage=stage,
            mode=self.mode,
            facts={
                "profile_sha256": self.classifier.profile_sha256,
                "snapshot_manifest_sha256": self.classifier.snapshot_manifest_sha256,
                "expected_row_count": len(expected_row_ids),
            },
        )

    def _expected_for(self, run_id: str) -> tuple[str, ...]:
        expected = set(self._expected.get(run_id, set()))
        expected.update(self._published.get(run_id, set()))
        for failed_key, result in self._failed_publications.items():
            if failed_key[0] == run_id:
                expected.add(result.input_row_id)
        for detached_key, result in self._detached.items():
            if detached_key[0] == run_id:
                expected.add(result.input_row_id)
        for pending_key, result in self._pending.items():
            if pending_key[0] == run_id:
                expected.add(result.input_row_id)
        return tuple(sorted(expected))

    def hydrate_published_from_store(self, run_id: str) -> tuple[str, ...]:
        """Reload durable published row identities after process restart."""
        inspect = getattr(self.evidence, "inspect_run", None)
        if not callable(inspect):
            return tuple(sorted(self._published.get(run_id, set())))
        inspection = inspect(run_id=run_id)
        published = set(inspection.published_row_ids)
        self._published[run_id] = published
        if inspection.expected_row_ids:
            self._expected[run_id] = set(inspection.expected_row_ids)
        return tuple(sorted(published))

    def reconcile_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        silver_uri: str,
        gold_uri: str,
        silver_table: str,
        gold_table: str,
        verify: Callable[..., bool],
    ) -> tuple[str, ...]:
        """Reconcile a restarted attempt using a physical commit verifier."""
        self.hydrate_published_from_store(run_id)
        rows = self.evidence.recover_verified_run(
            run_id=run_id,
            attempt_id=attempt_id,
            silver_uri=silver_uri,
            gold_uri=gold_uri,
            silver_table=silver_table,
            gold_table=gold_table,
            verify=verify,
        )
        self._published.setdefault(run_id, set()).update(rows)
        self._expected.setdefault(run_id, set()).update(rows)
        return rows

    def enrich(
        self, context: PipelineContext, index: int, business_data: JsonDict
    ) -> JsonDict:
        """Classify in memory; shadow leaves the original business projection intact."""
        key = self._key(context, index)
        if key in self._failed_publications:
            raise RuntimeError(
                "classification evidence requires repair before reclassification"
            )
        target_id = business_data.get("target_id")
        row_id = f"chembl.target:{target_id}"
        anchor = context.replay_timestamp_anchor or context.started_at
        result = self.classifier.classify_record(
            business_data,
            input_row_id=row_id,
            run_id=key[0],
            run_started_at=anchor.isoformat(),
        )
        self._pending[key] = result
        self._expected.setdefault(key[0], set()).add(result.input_row_id)
        if self.mode == "shadow":
            return business_data
        return {**business_data, **result.projection}

    def classify_detached(
        self,
        *,
        run_id: str,
        batch_id: str,
        row_id: str,
        business_data: JsonDict,
        run_started_at: str,
    ) -> TargetClassificationResult:
        """Classify one enriched row and keep evidence unpublished."""
        result = self.classifier.classify_record(
            business_data,
            input_row_id=row_id,
            run_id=run_id,
            run_started_at=run_started_at,
        )
        attempt = self._attempts.setdefault(run_id, uuid4().hex)
        self.evidence.begin_attempt(run_id=run_id, attempt_id=attempt)
        self.evidence.prepare_result(
            result, run_id=run_id, batch_id=batch_id, attempt_id=attempt
        )
        self._detached[(run_id, batch_id, row_id)] = result
        self._expected.setdefault(run_id, set()).add(result.input_row_id)
        return result

    def seal_detached(
        self, run_id: str, targets: MergedTransactionTargets
    ) -> MergedTransactionIdentity:
        """Seal exactly the rows prepared for the next data-write invocation."""
        attempt = self._attempts.setdefault(run_id, uuid4().hex)
        self.evidence.begin_attempt(run_id=run_id, attempt_id=attempt)
        rows = tuple(
            sorted((key[1], key[2]) for key in self._detached if key[0] == run_id)
        )
        digest = self.evidence.seal_attempt(
            run_id=run_id, attempt_id=attempt, rows=rows, targets=targets
        )
        self._sealed.add(run_id)
        return MergedTransactionIdentity(run_id, attempt, digest)

    def commit_detached(self, run_id: str) -> TargetClassificationArtifactReference:
        """Publish every detached row for ``run_id``, then complete the run."""
        if run_id not in self._sealed:
            raise RuntimeError(
                "classification write attempt was not sealed in this process"
            )
        attempt = self._attempts[run_id]
        self.evidence.commit_attempt(run_id=run_id, attempt_id=attempt)
        recovered = self.evidence.recover_run(run_id=run_id, attempt_id=attempt)
        self._published.setdefault(run_id, set()).update(recovered)
        pending = sorted(key for key in self._detached if key[0] == run_id)
        try:
            for key in pending:
                result = self._detached[key]
                self.evidence.publish_result(result, run_id=key[0], batch_id=key[1])
                self._published.setdefault(key[0], set()).add(result.input_row_id)
                del self._detached[key]
        except _EVIDENCE_ERRORS as exc:
            self._mark_incomplete(
                run_id,
                stage="publish",
                reason=type(exc).__name__,
                expected_row_ids=self._expected_for(run_id),
            )
            raise
        return self.finalize_run_id(run_id)

    def abandon_detached(self, run_id: str) -> None:
        """Drop unpublished detached rows. A completed manifest is not written."""
        attempt = self._attempts.get(run_id)
        if attempt is not None:
            self.evidence.abandon_attempt(run_id=run_id, attempt_id=attempt)
            del self._attempts[run_id]
        self._sealed.discard(run_id)
        pending = [key for key in self._detached if key[0] == run_id]
        expected = self._expected.get(run_id)
        for key in pending:
            result = self._detached.pop(key, None)
            if result is not None and expected is not None:
                expected.discard(result.input_row_id)

    def discard(self, context: PipelineContext, index: int) -> None:
        """Release unpublished evidence when row finalization ends."""
        key = self._key(context, index)
        result = self._pending.pop(key, None)
        if result is None:
            return
        expected = self._expected.get(key[0])
        if expected is not None:
            expected.discard(result.input_row_id)

    def publish(self, context: PipelineContext, index: int) -> None:
        """Publish from the application finalizer, after successful row finalization."""
        key = self._key(context, index)
        result = self._failed_publications.get(key) or self._pending.pop(key, None)
        if result is None:
            return
        # The caller's unconditional discard must not erase a failed publication.
        self._failed_publications[key] = result
        self._expected.setdefault(key[0], set()).add(result.input_row_id)
        try:
            self.evidence.publish_result(result, run_id=key[0], batch_id=key[1])
        except _EVIDENCE_ERRORS as exc:
            self._mark_incomplete(
                key[0],
                stage="publish",
                reason=type(exc).__name__,
                expected_row_ids=self._expected_for(key[0]),
            )
            raise
        self._published.setdefault(key[0], set()).add(result.input_row_id)
        del self._failed_publications[key]

    def finalize(
        self, context: PipelineContext
    ) -> TargetClassificationArtifactReference:
        """Complete evidence only after the runner has completed all data writes."""
        return self.finalize_run_id(str(context.run_id))

    def finalize_run_id(self, run_id: str) -> TargetClassificationArtifactReference:
        """Complete one run occurrence after its rows have been published."""
        if any(
            key[0] == run_id
            for pending in (self._pending, self._detached, self._failed_publications)
            for key in pending
        ):
            self._mark_incomplete(
                run_id,
                stage="finalize",
                reason="pending_evidence",
                expected_row_ids=self._expected_for(run_id),
            )
            raise RuntimeError(
                "classification evidence is pending; repair before finalize"
            )
        # Keep the durable expected set (A+B), not only currently published rows.
        expected = self._expected_for(run_id)
        try:
            reference = self.evidence.finalize_run(
                run_id=run_id, expected_row_ids=expected
            )
        except _EVIDENCE_ERRORS as exc:
            self._mark_incomplete(
                run_id,
                stage="finalize",
                reason=type(exc).__name__,
                expected_row_ids=expected,
            )
            raise
        _record_stage(
            verdict="OK",
            reason="verified_target_classification_evidence",
            run_id=run_id,
            stage="finalize",
            mode=self.mode,
            facts={
                "snapshot_manifest_sha256": self.classifier.snapshot_manifest_sha256,
                "profile_sha256": self.classifier.profile_sha256,
                "normalization_version": self.normalization_version,
                "rules_version": self.rules_version,
                "classification_schema_version": self.classification_schema_version,
                "matching_policy_version": self.matching_policy_version,
                "row_count": len(expected),
                "evidence_manifest_uri": reference.uri,
                "evidence_manifest_sha256": reference.sha256,
            },
        )
        return reference

    def repair_failed_publications(
        self, run_id: str
    ) -> TargetClassificationArtifactReference:
        """Idempotently republish failed rows under the original profile pins."""
        failed_keys = sorted(
            key for key in self._failed_publications if key[0] == run_id
        )
        detached_keys = sorted(key for key in self._detached if key[0] == run_id)
        try:
            for failed_key in failed_keys:
                result = self._failed_publications[failed_key]
                self.evidence.publish_result(
                    result, run_id=failed_key[0], batch_id=failed_key[1]
                )
                self._published.setdefault(failed_key[0], set()).add(
                    result.input_row_id
                )
                del self._failed_publications[failed_key]
            for detached_key in detached_keys:
                result = self._detached[detached_key]
                self.evidence.publish_result(
                    result, run_id=detached_key[0], batch_id=detached_key[1]
                )
                self._published.setdefault(detached_key[0], set()).add(
                    result.input_row_id
                )
                del self._detached[detached_key]
        except _EVIDENCE_ERRORS as exc:
            self._mark_incomplete(
                run_id,
                stage="repair",
                reason=type(exc).__name__,
                expected_row_ids=self._expected_for(run_id),
            )
            raise
        return self.finalize_run_id(run_id)


def equivalent_target_binding(
    stored: Mapping[str, object], binding: Mapping[str, object]
) -> bool:
    """Compare persisted pins, allowing older bindings of the same profile."""
    previous = _normalize_target_binding(stored)
    current = _normalize_target_binding(binding)
    if previous.get("profile_sha256") and previous.get("snapshot_manifest_sha256"):
        # These fields can be reconstructed from the verified profile and config.
        # Every field present in the stored binding still has to match.
        for field_name in _BINDING_PROFILE_FIELDS.difference(previous):
            current.pop(field_name, None)
    return previous == current


def _normalize_target_binding(value: Mapping[str, object]) -> dict[str, object]:
    rendered = dict(value)
    config = rendered.get("target_config")
    if not isinstance(config, dict):
        return rendered
    classification = config.get("target_classification")
    if (
        not isinstance(classification, dict)
        or classification.get("table_contract") is not None
    ):
        return rendered
    config = dict(config)
    config["target_classification"] = {
        key: item for key, item in classification.items() if key != "table_contract"
    }
    rendered["target_config"] = config
    return rendered


__all__ = ["TargetClassificationRunState", "equivalent_target_binding"]
