"""Models for CLI run orchestration."""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.application.services.execution.pipeline_runner_models import RunOptions
from bioetl.domain.config.runtime import StereoPolicyOverrides
from bioetl.domain.types.stereochemistry import StereoEmbeddingMode

__all__ = [
    "CliRunOptionsInput",
    "CliRunOptionsSpec",
    "CliRunPreparationInput",
    "CliRunPreparationSpec",
    "RunExecutionRequest",
    "RunPreparationResult",
    "StartOffsetValidationResult",
    "build_cli_stereo_overrides",
]


@dataclass(frozen=True, slots=True)
class StartOffsetValidationResult:
    """Validation result for start-offset related CLI options."""

    is_valid: bool
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class CliRunOptionsSpec:
    """Normalized raw CLI option values used to build RunOptions."""

    run_type: str
    resume: bool
    start_offset: int | None
    limit: int | None
    input_csv: str | None
    filter_column: str | None
    filter_field: str | None
    dry_run: bool
    vacuum_after_run: bool | None
    vacuum_retention_days: int | None
    debug: bool
    use_cached_bronze: bool
    cached_bronze_date: str | None
    cached_bronze_path: str | None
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
    no_control_plane_archive: bool = False
    stereo_overrides: StereoPolicyOverrides | None = None


@dataclass(frozen=True, slots=True)
class CliRunPreparationSpec:
    """Validated-or-not raw CLI inputs needed to prepare one execution request."""

    pipeline: str
    options: CliRunOptionsSpec
    health_server: bool
    health_port: int


@dataclass(frozen=True, slots=True)
class RunExecutionRequest:
    """Prepared run request passed across CLI orchestration boundaries."""

    pipeline: str
    options: RunOptions
    health_server: bool
    health_port: int


@dataclass(frozen=True, slots=True)
class RunPreparationResult:
    """Result of translating raw CLI inputs into a prepared run request."""

    request: RunExecutionRequest | None = None
    error_message: str | None = None

    @property
    def is_valid(self) -> bool:
        """Whether CLI inputs were valid enough to build a run request."""
        return self.request is not None


def build_cli_stereo_overrides(
    *,
    enabled: bool | None,
    max_isomers_limit: int | None,
    try_embedding_mode: str | None,
    random_seed: int | None,
) -> StereoPolicyOverrides | None:
    """Translate explicit command inputs into the immutable launch policy."""
    if all(
        value is None
        for value in (enabled, max_isomers_limit, try_embedding_mode, random_seed)
    ):
        return None
    return StereoPolicyOverrides(
        enabled=enabled,
        max_isomers_limit=max_isomers_limit,
        try_embedding_mode=(
            StereoEmbeddingMode(try_embedding_mode) if try_embedding_mode else None
        ),
        random_seed=random_seed,
    )


CliRunOptionsInput = CliRunOptionsSpec
CliRunPreparationInput = CliRunPreparationSpec
