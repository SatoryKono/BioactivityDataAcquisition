"""Run-scoped stereochemistry calculation for compound transformers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core.normalization_fallbacks import count_enantiomers_if_enabled
from bioetl.application.core.pre_silver_adapter_mixin import PreSilverAdapterMixin
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.ports import StereochemistryPort
    from bioetl.domain.types import ArrowSchema, GoldRecord, JsonDict


@dataclass(frozen=True, slots=True)
class StereochemistryService:
    """An effective policy and its injected calculator."""

    policy: StereoPolicy
    calculator: StereochemistryPort

    def record_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable output columns."""
        if isinstance(standardized, str) and standardized.strip():
            smiles, source = standardized, "standardized_isomeric_smiles"
        elif isinstance(fallback, str) and fallback.strip():
            smiles, source = fallback, fallback_source
        else:
            smiles, source = None, None
        result = count_enantiomers_if_enabled(
            smiles, policy=self.policy, calculator=self.calculator
        )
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
