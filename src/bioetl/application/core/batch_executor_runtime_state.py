# Host attrs/methods are initialized by concrete classes (PD2 W1 host surface).
"""Runtime state container for BatchExecutor orchestration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bioetl.application.core.record_processor_config import RecordProcessorConfig
    from bioetl.domain.types import BronzeRecord, GoldRecord

__all__ = ["BatchExecutorRuntimeState", "BatchExecutorRuntimeStateMixin"]


@dataclass(slots=True)
class BatchExecutorRuntimeState:
    """Mutable execution state owned outside the BatchExecutor coordinator."""

    records_fetched: int = 0
    records_bronze: int = 0
    records_silver: int = 0
    records_gold: int = 0
    records_gold_excluded_by_contract: int = 0
    records_quarantined: int = 0
    records_quarantined_silver: int = 0
    records_quarantined_gold: int = 0
    records_filtered_out: int = 0
    bronze_records_for_dq: list[bytes] = field(default_factory=list)
    silver_records_for_dq: list[BronzeRecord] = field(default_factory=list)
    gold_records_for_dq: list[GoldRecord] = field(default_factory=list)
    dq_total_seen: int = 0
    # Stage-keyed ranks ("bronze"/"silver"/"gold") ? not id(list).
    dq_reservoir_ranks: dict[str, list[str]] = field(default_factory=dict)
    source_batch_ids: list[str] = field(default_factory=list)
    last_bronze_path: str | None = None
    debug_export_result: object | None = None
    resume_offset: int = 0
    query_string: str | None = None


class _BatchExecutorObservationMixin:
    """Expose the configured entity and terminal-run instrumentation."""

    _config: RecordProcessorConfig
    _terminal_exposure: Callable[[float], None] | None

    def record_terminal_exposure(self, completed_timestamp: float) -> None:
        """Record completed-run exposure when instrumented by composition."""
        if self._terminal_exposure is not None:
            self._terminal_exposure(completed_timestamp)

    @property
    def entity_type(self) -> str:
        """Get entity type being processed."""
        return self._config.entity_type


class BatchExecutorRuntimeStateMixin(_BatchExecutorObservationMixin):
    """Expose legacy executor state attributes backed by one state object."""

    # Host sets this in BatchExecutor.__init__ (or test fixtures) before access.
    def __init__(self, runtime_state: BatchExecutorRuntimeState) -> None:
        self._runtime_state = runtime_state

    @property
    def records_fetched(self) -> int:
        """Number of source records fetched in the current executor run."""
        return self._runtime_state.records_fetched

    @records_fetched.setter
    def records_fetched(self, value: int) -> None:
        """Replace the fetched-record counter for the current executor run."""
        self._runtime_state.records_fetched = value

    @property
    def records_bronze(self) -> int:
        """Number of records accepted into the Bronze stage of this run."""
        return self._runtime_state.records_bronze

    @records_bronze.setter
    def records_bronze(self, value: int) -> None:
        """Replace the Bronze-stage record counter for the current run."""
        self._runtime_state.records_bronze = value

    @property
    def records_silver(self) -> int:
        """Number of records accepted into the Silver stage of this run."""
        return self._runtime_state.records_silver

    @records_silver.setter
    def records_silver(self, value: int) -> None:
        """Replace the Silver-stage record counter for the current run."""
        self._runtime_state.records_silver = value

    @property
    def records_gold(self) -> int:
        """Number of records accepted into the Gold stage of this run."""
        return self._runtime_state.records_gold

    @records_gold.setter
    def records_gold(self, value: int) -> None:
        """Replace the Gold-stage record counter for the current run."""
        self._runtime_state.records_gold = value

    @property
    def records_gold_excluded_by_contract(self) -> int:
        """Number of Gold candidates dropped by the pipeline contract policy."""
        return self._runtime_state.records_gold_excluded_by_contract

    @records_gold_excluded_by_contract.setter
    def records_gold_excluded_by_contract(self, value: int) -> None:
        """Replace the contract-exclusion counter for Gold candidates."""
        self._runtime_state.records_gold_excluded_by_contract = value

    @property
    def records_quarantined(self) -> int:
        """Number of records written to quarantine during this run."""
        return self._runtime_state.records_quarantined

    @records_quarantined.setter
    def records_quarantined(self, value: int) -> None:
        """Replace the quarantined-record counter for the current run."""
        self._runtime_state.records_quarantined = value

    @property
    def records_quarantined_silver(self) -> int:
        """Rejections on the Silver path (transform + Silver write stage)."""
        return self._runtime_state.records_quarantined_silver

    @records_quarantined_silver.setter
    def records_quarantined_silver(self, value: int) -> None:
        """Replace the Silver-path rejection counter for the current run."""
        self._runtime_state.records_quarantined_silver = value

    @property
    def records_quarantined_gold(self) -> int:
        """Rejections at the Gold write stage."""
        return self._runtime_state.records_quarantined_gold

    @records_quarantined_gold.setter
    def records_quarantined_gold(self, value: int) -> None:
        """Replace the Gold write-stage rejection counter for the run."""
        self._runtime_state.records_quarantined_gold = value

    @property
    def records_filtered_out(self) -> int:
        """Number of records dropped by stage filters during this run."""
        return self._runtime_state.records_filtered_out

    @records_filtered_out.setter
    def records_filtered_out(self, value: int) -> None:
        """Replace the filter-drop counter for the current run."""
        self._runtime_state.records_filtered_out = value

    @property
    def _bronze_records_for_dq(self) -> list[bytes]:
        return self._runtime_state.bronze_records_for_dq

    @_bronze_records_for_dq.setter
    def _bronze_records_for_dq(self, value: list[bytes]) -> None:
        self._runtime_state.bronze_records_for_dq = value

    @property
    def _silver_records_for_dq(self) -> list[BronzeRecord]:
        return self._runtime_state.silver_records_for_dq

    @_silver_records_for_dq.setter
    def _silver_records_for_dq(self, value: list[BronzeRecord]) -> None:
        self._runtime_state.silver_records_for_dq = value

    @property
    def _gold_records_for_dq(self) -> list[GoldRecord]:
        return self._runtime_state.gold_records_for_dq

    @_gold_records_for_dq.setter
    def _gold_records_for_dq(self, value: list[GoldRecord]) -> None:
        self._runtime_state.gold_records_for_dq = value

    @property
    def _dq_total_seen(self) -> int:
        return self._runtime_state.dq_total_seen

    @_dq_total_seen.setter
    def _dq_total_seen(self, value: int) -> None:
        self._runtime_state.dq_total_seen = value

    @property
    def _dq_reservoir_ranks(self) -> dict[str, list[str]]:
        return self._runtime_state.dq_reservoir_ranks

    @_dq_reservoir_ranks.setter
    def _dq_reservoir_ranks(self, value: dict[str, list[str]]) -> None:
        self._runtime_state.dq_reservoir_ranks = value

    @property
    def source_batch_ids(self) -> list[str]:
        """Public list of source batch IDs accumulated during the run."""
        return self._runtime_state.source_batch_ids

    @source_batch_ids.setter
    def source_batch_ids(self, value: list[str]) -> None:
        """Replace the accumulated source-batch identity list for this run."""
        self._runtime_state.source_batch_ids = value

    @property
    def _last_bronze_path(self) -> str | None:
        return self._runtime_state.last_bronze_path

    @_last_bronze_path.setter
    def _last_bronze_path(self, value: str | None) -> None:
        self._runtime_state.last_bronze_path = value

    @property
    def _debug_export_result(self) -> object | None:
        return self._runtime_state.debug_export_result

    @_debug_export_result.setter
    def _debug_export_result(self, value: object | None) -> None:
        self._runtime_state.debug_export_result = value

    @property
    def _resume_offset(self) -> int:
        return self._runtime_state.resume_offset

    @_resume_offset.setter
    def _resume_offset(self, value: int) -> None:
        self._runtime_state.resume_offset = value

    @property
    def _query_string(self) -> str | None:
        return self._runtime_state.query_string

    @_query_string.setter
    def _query_string(self, value: str | None) -> None:
        self._runtime_state.query_string = value
