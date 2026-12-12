"""Run-scoped parent-structure extraction for compound transformers.

The parent columns are additive and nullable: an ambiguous mixture keeps every
identifier null with a documented reason, and parent columns never enter
content hashes or entity identity until a separate signed decision promotes
the parent key. Stereochemistry counting runs only on a confirmed
stereochemistry-safe parent, never on a simplified or multicomponent SMILES.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core._tracked_calculation import TrackedCalculationService
from bioetl.application.core.normalization_fallbacks import (
    extract_parent_if_enabled,
    select_calculation_input,
)
from bioetl.application.core.pre_silver_adapter_mixin import (
    PreSilverAdapterMixin,
    build_pre_silver_with_extra_columns,
    filter_undeclared_fields,
)
from bioetl.application.observability.parent_structure_telemetry import (
    ParentStructureTelemetryRecorder,
)
from bioetl.domain.normalization.parent_structure_columns import (
    PARENT_STRUCTURE_COLUMNS,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
)

if TYPE_CHECKING:
    from bioetl.domain.composite import DataSchemaConfig
    from bioetl.domain.config.runtime import ParentStructurePolicy
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.ports import ParentStructurePort
    from bioetl.domain.types import ArrowSchema, GoldRecord, JsonDict


@dataclass(frozen=True, slots=True)
class ParentService(
    TrackedCalculationService["ParentStructurePolicy", "ParentStructureResult"]
):
    """An effective policy, its injected extractor, and optional telemetry."""

    policy: ParentStructurePolicy
    extractor: ParentStructurePort
    telemetry: ParentStructureTelemetryRecorder | None = None

    def calculate(self, smiles: str | None) -> ParentStructureResult | None:
        """Extract the parent for one structure, returning null when disabled."""
        return extract_parent_if_enabled(
            smiles, policy=self.policy, extractor=self.extractor
        )

    def record_parent_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
        index: int = 0,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable parent columns."""
        smiles, source = select_calculation_input(
            standardized, fallback, fallback_source
        )
        result = self.run(smiles, source, index=index)
        return self.project(result, source)

    @staticmethod
    def project(result: ParentStructureResult | None, source: str | None) -> JsonDict:
        """Project one extraction result to nullable output columns."""
        if result is None:
            return {}
        return {
            "parent_isomeric_smiles": result.parent_isomeric_smiles,
            "parent_canonical_smiles": result.parent_canonical_smiles,
            "parent_inchi": result.parent_inchi,
            "parent_inchi_key": result.parent_inchi_key,
            "parent_status": result.status.value,
            "parent_policy_version": result.policy_version,
            "parent_dictionary_version": result.dictionary_version,
            "parent_audit_source": result.audit_source,
            "parent_was_neutralized": result.was_neutralized,
            "parent_removed_counterions": [
                fragment.to_payload() for fragment in result.removed_counterions
            ],
            "parent_removed_solvents": [
                fragment.to_payload() for fragment in result.removed_solvents
            ],
            "parent_removed_water_count": result.removed_water_count,
            "parent_input_source": source,
            "parent_warnings": list(result.warnings),
        }


def is_stereo_safe_parent(result: ParentStructureResult | None) -> bool:
    """Return whether stereochemistry counting may run on the published parent.

    Only a confirmed parent with explicitly preserved stereochemistry is safe:
    mixtures publish no identifier at all, a neutralization that lost stereo is
    excluded, and an enhanced AND/OR group stays out of the counting input.
    """
    if result is None:
        return False
    isomeric = result.parent_isomeric_smiles
    if isomeric is None:
        return False
    if "stereo_lost_during_neutralization" in result.warnings:
        return False
    return "|" not in isomeric


def resolve_stereo_input(
    *,
    standardized: object,
    fallback: object,
    fallback_source: str,
    parent: ParentStructureResult | None,
) -> tuple[str | None, str | None]:
    """Choose the stereochemistry counting input, preferring a safe parent.

    A solvate, a mixture, or an AND/OR group never becomes an unambiguous
    isomer silently: the counting input falls back to the standardized or
    fallback structure with its own source label.
    """
    if is_stereo_safe_parent(parent):
        assert parent is not None
        assert parent.parent_isomeric_smiles is not None
        return parent.parent_isomeric_smiles, "parent_isomeric_smiles"
    return select_calculation_input(standardized, fallback, fallback_source)


def project_parent_silver_records(
    records: list[GoldRecord],
    schema: ArrowSchema | None,
    data_schema: DataSchemaConfig | None,
) -> list[GoldRecord]:
    """Drop declared parent columns outside the physical projection."""
    return filter_undeclared_fields(
        records, schema, data_schema, PARENT_STRUCTURE_COLUMNS
    )


class ParentRecordMixin(PreSilverAdapterMixin):
    """Keep optional parent columns outside the existing compound entities."""

    _parent: ParentService | None = None

    @property
    def parent_telemetry(self) -> ParentStructureTelemetryRecorder | None:
        """Expose optional run-scoped batch telemetry for composition DI."""
        service = self._parent
        return service.telemetry if service is not None else None

    def configure_parent(self, service: ParentService) -> None:
        """Bind the run-scoped collaborator during composition."""
        self._parent = service

    @override
    def _build_pre_silver_record(
        self,
        context: PipelineContext,
        entity_id: str,
        content_hash: str,
        index: int,
        business_data: JsonDict,
    ) -> GoldRecord:
        """Keep optional parent columns outside the existing compound entities."""
        return build_pre_silver_with_extra_columns(
            super()._build_pre_silver_record,
            business_data,
            PARENT_STRUCTURE_COLUMNS,
            context,
            entity_id,
            content_hash,
            index,
        )
