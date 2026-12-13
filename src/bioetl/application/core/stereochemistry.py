"""Run-scoped stereochemistry calculation for compound transformers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core._tracked_calculation import TrackedCalculationService
from bioetl.application.core.normalization_fallbacks import (
    count_enantiomers_if_enabled,
    select_calculation_input,
)
from bioetl.application.core.pre_silver_adapter_mixin import (
    PreSilverAdapterMixin,
    build_pre_silver_with_extra_columns,
    filter_undeclared_fields,
)
from bioetl.application.observability.stereochemistry_telemetry import (
    StereochemistryTelemetryRecorder,
)
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
    EnantiomerCountResult,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.ports import StereochemistryPort
    from bioetl.domain.types import ArrowSchema, GoldRecord, JsonDict


@dataclass(frozen=True, slots=True)
class StereochemistryService(
    TrackedCalculationService["StereoPolicy", "EnantiomerCountResult"]
):
    """An effective policy, its injected calculator, and optional batch telemetry."""

    policy: StereoPolicy
    calculator: StereochemistryPort
    telemetry: StereochemistryTelemetryRecorder | None = None

    def calculate(self, smiles: str | None) -> EnantiomerCountResult | None:
        """Count enantiomers for one structure, returning null when disabled."""
        return count_enantiomers_if_enabled(
            smiles, policy=self.policy, calculator=self.calculator
        )

    def record_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
        index: int = 0,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable output columns."""
        smiles, source = select_calculation_input(
            standardized, fallback, fallback_source
        )
        result = self.run(smiles, source, index=index)
        if result is None:
            return {}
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
    """Drop declared stereo columns outside the physical projection."""
    return filter_undeclared_fields(
        records, schema, data_schema, STEREOCHEMISTRY_COLUMNS
    )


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
        """Keep optional output columns outside the existing compound entities."""
        return build_pre_silver_with_extra_columns(
            super()._build_pre_silver_record,
            business_data,
            STEREOCHEMISTRY_COLUMNS,
            context,
            entity_id,
            content_hash,
            index,
        )
