"""Run-scoped stereochemistry calculation and telemetry for compound transformers."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core.normalization_fallbacks import count_enantiomers_if_enabled
from bioetl.application.core.pre_silver_adapter_mixin import PreSilverAdapterMixin
from bioetl.application.core.stereochemistry_metrics import (
    STEREOCHEMISTRY_BATCH_DURATION_METRIC as STEREOCHEMISTRY_BATCH_DURATION_METRIC,
)
from bioetl.application.core.stereochemistry_metrics import (
    STEREOCHEMISTRY_RECORDS_METRIC as STEREOCHEMISTRY_RECORDS_METRIC,
)
from bioetl.application.core.stereochemistry_metrics import (
    STEREOCHEMISTRY_STATE_EVENTS_METRIC as STEREOCHEMISTRY_STATE_EVENTS_METRIC,
)
from bioetl.application.core.stereochemistry_metrics import (
    StereochemistryBatchMetricsService as StereochemistryBatchMetricsService,
)
from bioetl.application.core.stereochemistry_metrics import (
    record_stereochemistry_mode_state as record_stereochemistry_mode_state,
)
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.normalization.chemical_standardization_contract import (
        EnantiomerCountResult,
    )
    from bioetl.domain.ports import StereochemistryPort
    from bioetl.domain.types import ArrowSchema, GoldRecord, JsonDict


@dataclass(frozen=True, slots=True)
class StereochemistryService:
    """An effective policy, its injected calculator, and optional batch telemetry."""

    policy: StereoPolicy
    calculator: StereochemistryPort
    telemetry: StereochemistryBatchMetricsService | None = None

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
        result = self._calculate(smiles, source)
        elapsed = time.perf_counter() - started
        if result is None:
            return {}
        if self.telemetry is not None:
            self.telemetry.stage_record(
                index=index,
                status=result.status.value,
                duration_seconds=elapsed,
            )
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

    def _calculate(
        self, smiles: str | None, source: str | None
    ) -> EnantiomerCountResult | None:
        completed = False
        try:
            result = count_enantiomers_if_enabled(
                smiles, policy=self.policy, calculator=self.calculator
            )
            completed = True
            return result
        finally:
            if not completed and self.telemetry is not None:
                # Observe the escaping adapter exception without catching it.
                error = sys.exception()
                if isinstance(error, Exception):
                    self.telemetry.record_adapter_error(
                        policy=self.policy,
                        error_type=type(error).__name__,
                        input_source=source,
                    )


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
    def stereochemistry_telemetry(self) -> StereochemistryBatchMetricsService | None:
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
