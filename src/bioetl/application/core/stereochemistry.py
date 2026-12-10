"""Run-scoped stereochemistry calculation and telemetry for compound transformers."""

from __future__ import annotations

import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, override

from bioetl.application.core.normalization_fallbacks import count_enantiomers_if_enabled
from bioetl.application.core.pre_silver_adapter_mixin import PreSilverAdapterMixin
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
    StereochemistryStatus,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.ports import LoggerPort, MetricsPort, StereochemistryPort
    from bioetl.domain.types import ArrowSchema, BatchID, GoldRecord, JsonDict

StereochemistryModeState = Literal[
    "disabled",
    "enabled",
    "toolkit_unavailable",
    "adapter_error",
]

STEREOCHEMISTRY_RECORDS_METRIC = "bioetl_stereochemistry_records_total"
STEREOCHEMISTRY_BATCH_DURATION_METRIC = "bioetl_stereochemistry_batch_duration_seconds"
STEREOCHEMISTRY_STATE_EVENTS_METRIC = "bioetl_stereochemistry_state_events_total"
_MAX_COMMITTED_BATCH_IDS = 1024


def record_stereochemistry_mode_state(
    *,
    provider: str,
    state: StereochemistryModeState,
    metrics: MetricsPort | None,
    logger: LoggerPort | None,
    policy: StereoPolicy | None = None,
    error_type: str | None = None,
) -> None:
    """Emit a bounded state signal separating disabled, unavailable RDKit, and adapter errors."""
    if metrics is not None:
        metrics.increment_counter(
            STEREOCHEMISTRY_STATE_EVENTS_METRIC,
            1,
            {"provider": provider, "state": state},
        )
    if logger is None:
        return
    if state == "disabled":
        logger.debug(
            "stereochemistry_policy_disabled",
            provider=provider,
            state=state,
        )
        return
    if state == "enabled" and policy is not None:
        logger.info(
            "stereochemistry_policy_active",
            provider=provider,
            state=state,
            policy_version=policy.policy_version,
            max_isomers_limit=policy.max_isomers_limit,
            try_embedding_mode=policy.try_embedding_mode.value,
            random_seed=policy.random_seed,
        )
        return
    if state == "toolkit_unavailable":
        logger.warning(
            "stereochemistry_toolkit_unavailable",
            provider=provider,
            state=state,
            policy_version=policy.policy_version if policy is not None else None,
        )
        return
    logger.error(
        "stereochemistry_adapter_failure",
        provider=provider,
        state=state,
        policy_version=policy.policy_version if policy is not None else None,
        error_type=error_type or "unknown",
    )


@dataclass(slots=True)
class StereochemistryBatchTelemetry:
    """Retry-safe batch accumulator for bounded stereochemistry observability."""

    provider: str
    metrics: MetricsPort | None = None
    logger: LoggerPort | None = None
    policy: StereoPolicy | None = None
    _pending_records: dict[int, tuple[str, float]] = field(default_factory=dict)
    _committed_order: deque[BatchID] = field(default_factory=deque)
    _committed_batches: set[BatchID] = field(default_factory=set)
    _toolkit_unavailable_emitted: bool = False
    _policy_logged: bool = False

    def attach_runtime(
        self,
        *,
        logger: LoggerPort | None = None,
        metrics: MetricsPort | None = None,
    ) -> None:
        """Bind pipeline runtime logger/metrics and emit policy info log once."""
        if self.metrics is None and metrics is not None:
            self.metrics = metrics
        if self.logger is None and logger is not None:
            self.logger = logger
        if (
            self.logger is not None
            and self.policy is not None
            and not self._policy_logged
        ):
            self._policy_logged = True
            self.logger.info(
                "stereochemistry_policy_active",
                provider=self.provider,
                state="enabled",
                policy_version=self.policy.policy_version,
                max_isomers_limit=self.policy.max_isomers_limit,
                try_embedding_mode=self.policy.try_embedding_mode.value,
                random_seed=self.policy.random_seed,
            )

    def begin_batch(self) -> None:
        """Reset staged observations when a new batch attempt starts."""
        self._pending_records.clear()

    def stage_record(
        self,
        *,
        index: int,
        status: str,
        duration_seconds: float,
    ) -> None:
        """Stage one record outcome keyed by index so per-record retries do not double-count."""
        self._pending_records[index] = (status, max(0.0, duration_seconds))

    def log_warnings(
        self,
        *,
        status: str,
        policy_version: str,
        warnings: tuple[str, ...],
        input_source: str | None,
    ) -> None:
        """Log bounded stereochemistry calculation warnings without SMILES payloads."""
        if self.logger is None or not warnings:
            return
        self.logger.warning(
            "stereochemistry_calculation_warning",
            provider=self.provider,
            status=status,
            policy_version=policy_version,
            warnings=list(warnings),
            input_source=input_source,
        )

    def record_adapter_error(
        self,
        *,
        policy: StereoPolicy,
        error_type: str,
        input_source: str | None,
    ) -> None:
        """Emit an immediate adapter-failure signal distinct from toolkit_unavailable."""
        record_stereochemistry_mode_state(
            provider=self.provider,
            state="adapter_error",
            metrics=self.metrics,
            logger=None,
            policy=policy,
            error_type=error_type,
        )
        if self.logger is not None:
            self.logger.error(
                "stereochemistry_adapter_failure",
                provider=self.provider,
                state="adapter_error",
                policy_version=policy.policy_version,
                error_type=error_type,
                input_source=input_source,
            )

    def commit_batch(self, batch_id: BatchID) -> None:
        """Flush staged batch metrics once per committed batch_id (retry boundary)."""
        if batch_id in self._committed_batches:
            self._pending_records.clear()
            return
        if not self._pending_records:
            return
        status_counts: Counter[str] = Counter()
        total_duration = 0.0
        for status, duration in self._pending_records.values():
            status_counts[status] += 1
            total_duration += duration
        if self.metrics is not None:
            for status, count in sorted(status_counts.items()):
                self.metrics.increment_counter(
                    STEREOCHEMISTRY_RECORDS_METRIC,
                    count,
                    {"provider": self.provider, "status": status},
                )
            self.metrics.observe_histogram(
                STEREOCHEMISTRY_BATCH_DURATION_METRIC,
                total_duration,
                {"provider": self.provider},
            )
        if (
            StereochemistryStatus.TOOLKIT_UNAVAILABLE.value in status_counts
            and not self._toolkit_unavailable_emitted
        ):
            self._toolkit_unavailable_emitted = True
            record_stereochemistry_mode_state(
                provider=self.provider,
                state="toolkit_unavailable",
                metrics=self.metrics,
                logger=self.logger,
            )
        self._mark_committed(batch_id)
        self._pending_records.clear()

    def _mark_committed(self, batch_id: BatchID) -> None:
        if len(self._committed_order) >= _MAX_COMMITTED_BATCH_IDS:
            evicted = self._committed_order.popleft()
            self._committed_batches.discard(evicted)
        self._committed_order.append(batch_id)
        self._committed_batches.add(batch_id)


@dataclass(frozen=True, slots=True)
class StereochemistryService:
    """An effective policy, its injected calculator, and optional batch telemetry."""

    policy: StereoPolicy
    calculator: StereochemistryPort
    telemetry: StereochemistryBatchTelemetry | None = None

    def record_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
        index: int = 0,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable output columns."""
        if isinstance(standardized, str) and standardized.strip():
            smiles, source = standardized, "standardized_isomeric_smiles"
        elif isinstance(fallback, str) and fallback.strip():
            smiles, source = fallback, fallback_source
        else:
            smiles, source = None, None
        started = time.perf_counter()
        try:
            result = count_enantiomers_if_enabled(
                smiles, policy=self.policy, calculator=self.calculator
            )
        except Exception as exc:
            if self.telemetry is not None:
                self.telemetry.record_adapter_error(
                    policy=self.policy,
                    error_type=type(exc).__name__,
                    input_source=source,
                )
            raise
        elapsed = time.perf_counter() - started
        if result is None:
            return {}
        if self.telemetry is not None:
            self.telemetry.stage_record(
                index=index,
                status=result.status.value,
                duration_seconds=elapsed,
            )
            if result.warnings:
                self.telemetry.log_warnings(
                    status=result.status.value,
                    policy_version=result.policy_version,
                    warnings=result.warnings,
                    input_source=source,
                )
        return {
            "enantiomer_pairs": result.enantiomer_pairs,
            "chiral_isomers": result.chiral_isomers,
            "achiral_isomers": result.achiral_isomers,
            "stereochemistry_status": result.status.value,
            "stereochemistry_policy_version": result.policy_version,
            "stereochemistry_input_source": source,
        }


def project_stereochemistry_silver_records(
    records: list[GoldRecord],
    schema: ArrowSchema | None,
    data_schema: DataSchemaConfig | None,
) -> list[GoldRecord]:
    """Drop declared fields outside the physical projection, keeping unknown fields visible."""
    if data_schema is None or schema is None:
        return records
    schema_names = set(schema.names)
    if not schema_names.issuperset(STEREOCHEMISTRY_COLUMNS):
        return records
    declared = {
        field
        for group in data_schema.get_layer_groups("silver")
        for field in group.fields
    }
    nonpersistent = declared.difference(schema_names)
    return [
        {key: value for key, value in row.items() if key not in nonpersistent}
        for row in records
    ]


class StereochemistryRecordMixin(PreSilverAdapterMixin):
    """Keep optional output columns outside the existing compound entities."""

    _stereochemistry: StereochemistryService | None = None

    @property
    def stereochemistry_telemetry(self) -> StereochemistryBatchTelemetry | None:
        """Expose optional run-scoped batch telemetry for composition DI."""
        service = self._stereochemistry
        return service.telemetry if service is not None else None

    def configure_stereochemistry(self, service: StereochemistryService) -> None:
        """Bind the run-scoped collaborator during composition."""
        self._stereochemistry = service

    @override
    def _build_pre_silver_record(
        self,
        context: PipelineContext,
        entity_id: str,
        content_hash: str,
        index: int,
        business_data: JsonDict,
    ) -> GoldRecord:
        extra_fields = {
            key: business_data[key]
            for key in STEREOCHEMISTRY_COLUMNS
            if key in business_data
        }
        entity_data = {
            key: value
            for key, value in business_data.items()
            if key not in extra_fields
        }
        record = super()._build_pre_silver_record(
            context, entity_id, content_hash, index, entity_data
        )
        record.update(extra_fields)
        return record
