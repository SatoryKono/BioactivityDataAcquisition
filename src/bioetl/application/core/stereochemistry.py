"""Run-scoped stereochemistry calculation for compound transformers."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core.normalization_fallbacks import count_enantiomers_if_enabled
from bioetl.application.core.pre_silver_adapter_mixin import PreSilverAdapterMixin
from bioetl.application.observability.stereochemistry_telemetry import (
    StereochemistryTelemetryRecorder,
)
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.ports import StereochemistryPort
    from bioetl.domain.types import ArrowSchema, GoldRecord, JsonDict

# Calculator failures that no adapter classified into a StereochemistryStatus.
# They are reported as adapter errors and re-raised, so a computation limit is
# never confused with a broken stereochemistry adapter.
_STEREOCHEMISTRY_ADAPTER_ERRORS = (
    ArithmeticError,
    LookupError,
    RuntimeError,
    TypeError,
    ValueError,
)


@dataclass(frozen=True, slots=True)
class StereochemistryService:
    """An effective policy, its injected calculator, and optional batch telemetry."""

    policy: StereoPolicy
    calculator: StereochemistryPort
    telemetry: StereochemistryTelemetryRecorder | None = None

    def record_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
        index: int = 0,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable output columns."""
        smiles, source = self._select_structure(standardized, fallback, fallback_source)
        started = time.perf_counter()
        try:
            result = count_enantiomers_if_enabled(
                smiles, policy=self.policy, calculator=self.calculator
            )
        except _STEREOCHEMISTRY_ADAPTER_ERRORS as exc:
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

    @staticmethod
    def _select_structure(
        standardized: object, fallback: object, fallback_source: str
    ) -> tuple[str | None, str | None]:
        if isinstance(standardized, str) and standardized.strip():
            return standardized, "standardized_isomeric_smiles"
        if isinstance(fallback, str) and fallback.strip():
            return fallback, fallback_source
        return None, None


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
    def stereochemistry_telemetry(self) -> StereochemistryTelemetryRecorder | None:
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
