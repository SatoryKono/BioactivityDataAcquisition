"""Models and exceptions for PipelineRunnerService."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from bioetl.domain.config.runtime import StereoPolicyOverrides
from bioetl.domain.context import MISSING_RUNTIME_TIMESTAMP
from bioetl.domain.exceptions.network.service import ProviderRequestFailure
from bioetl.domain.run_reports.models import StageFunnelRow, StageId


class PipelineRunResult(StrEnum):
    """Pipeline run completion status."""

    SUCCESS = "success"
    SHUTDOWN = "shutdown"
    FAILED = "failed"
    DRY_RUN = "dry_run"


@dataclass(frozen=True)
class RunResult:
    """Result of pipeline execution."""

    status: PipelineRunResult
    pipeline_name: str
    run_id: str
    run_type: str
    manifest_id: str | None = None
    records_fetched: int = 0
    records_bronze: int = 0
    records_silver: int = 0
    records_gold: int = 0
    records_gold_excluded_by_contract: int = 0
    records_quarantined: int = 0
    records_filtered_out: int = 0
    started_at: datetime = MISSING_RUNTIME_TIMESTAMP
    completed_at: datetime = MISSING_RUNTIME_TIMESTAMP
    error_message: str | None = None
    error_type: str | None = None
    debug_export_uri: str | None = None
    debug_export_hash: str | None = None
    run_report_json_path: str | None = None
    run_report_markdown_path: str | None = None
    run_report_funnel: tuple[StageFunnelRow, ...] = ()
    run_report_error: str | None = None
    selected_snapshots: dict[str, dict[str, object]] | None = None
    failed_stage: StageId | None = None
    request_failure: ProviderRequestFailure | None = None

    @property
    def failed_during_extract(self) -> bool:
        """Return whether the source iterator identified the failing stage."""
        return self.failed_stage is StageId.EXTRACT

    @property
    def duration_seconds(self) -> float:
        """Calculate execution duration in seconds."""
        return (self.completed_at - self.started_at).total_seconds()

    @property
    def success_rate(self) -> float:
        """Calculate success rate (non-quarantined / fetched)."""
        if self.records_fetched == 0:
            return 1.0
        return (self.records_fetched - self.records_quarantined) / self.records_fetched

    @property
    def is_success(self) -> bool:
        """Check if run was successful (or dry_run)."""
        return self.status in (PipelineRunResult.SUCCESS, PipelineRunResult.DRY_RUN)


@dataclass(frozen=True)
class RunOptions:
    """Options for running a pipeline."""

    run_type: str = "incremental"
    resume: bool = False
    start_offset: int | None = None
    limit: int | None = None
    dry_run: bool = False
    input_csv: str | None = None
    filter_column: str | None = None
    filter_field: str | None = None
    filter_ids: tuple[str, ...] | None = None
    multi_filter_ids: dict[str, tuple[str, ...]] | None = None
    fallback_column: str | None = None
    fallback_mapping: dict[str, str] | None = None
    vacuum_after_run: bool | None = None
    vacuum_retention_days: int | None = None
    log_level: str = "INFO"
    ignore_yaml_filter: bool = False
    skip_gold: bool = False
    execution_context: str = "isolated"
    use_cached_bronze: bool = False
    cached_bronze_path: str | None = None
    cached_bronze_date: str | None = None
    replay_of_run_id: str | None = None
    replay_of_manifest_id: str | None = None
    resume_run_id: str | None = None
    resume_manifest_id: str | None = None
    exact_replay: bool = False
    required_persistence_profile: str | None = None
    enable_tracing: bool | None = None
    debug_export_enabled: bool = False
    debug_export_formats: tuple[str, ...] | None = None
    debug_export_dir: str | None = None
    workflow_id: str | None = None
    workflow_run_id: str | None = None
    workflow_name: str | None = None
    workflow_step_id: str | None = None
    no_control_plane_archive: bool = False
    stereo_overrides: StereoPolicyOverrides | None = None

    def __post_init__(self) -> None:
        """Reject ambiguous cached selectors before context defaults are applied."""
        if not (self.use_cached_bronze or self.exact_replay):
            return
        if self.multi_filter_ids is not None:
            raise ValueError("Cached Bronze does not support multi-field IDs")
        if self.filter_ids is not None:
            if not self.filter_ids or not all(self.filter_ids) or not self.filter_field:
                raise ValueError(
                    "Cached Bronze requires nonempty direct IDs and a field"
                )
            if self.input_csv or self.fallback_mapping:
                raise ValueError(
                    "Cannot combine cached direct IDs with CSV or fallback"
                )


class PipelineNotFoundError(ValueError):
    """Raised when a pipeline is not found in the registry."""

    def __init__(self, pipeline_name: str, available: list[str]) -> None:
        self.pipeline_name = pipeline_name
        self.available = available
        super().__init__(f"Unknown pipeline: {pipeline_name}. Available: {available}")
