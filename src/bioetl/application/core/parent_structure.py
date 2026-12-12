"""Run-scoped parent-structure extraction for compound transformers.

The parent columns are additive and nullable: an ambiguous mixture keeps every
identifier null with a documented reason, and parent columns never enter
content hashes or entity identity until a separate signed decision promotes
the parent key. Stereochemistry counting runs only on a confirmed
stereochemistry-safe parent, never on a simplified or multicomponent SMILES.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from bioetl.application.core.normalization_fallbacks import (
    extract_parent_if_enabled,
)
from bioetl.application.core.pre_silver_adapter_mixin import PreSilverAdapterMixin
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

# Calculator failures that no adapter classified into a ParentStructureStatus.
# They are reported as adapter errors and re-raised, so a computation limit is
# never confused with a broken parent extractor.
_PARENT_ADAPTER_ERRORS = (
    ArithmeticError,
    LookupError,
    RuntimeError,
    TypeError,
    ValueError,
)


@dataclass(frozen=True, slots=True)
class ParentService:
    """An effective policy, its injected extractor, and optional telemetry."""

    policy: ParentStructurePolicy
    extractor: ParentStructurePort
    telemetry: ParentStructureTelemetryRecorder | None = None

    def record_fields(
        self,
        *,
        standardized: object,
        fallback: object,
        fallback_source: str,
        index: int = 0,
    ) -> JsonDict:
        """Choose a structure and project its result to nullable output columns."""
        smiles, source = self.select_structure(standardized, fallback, fallback_source)
        result = self.run(smiles, source, index=index)
        return self.project(result, source)

    @staticmethod
    def select_structure(
        standardized: object, fallback: object, fallback_source: str
    ) -> tuple[str | None, str | None]:
        """Choose the extraction input, preferring the standardized structure."""
        if isinstance(standardized, str) and standardized.strip():
            return standardized, "standardized_isomeric_smiles"
        if isinstance(fallback, str) and fallback.strip():
            return fallback, fallback_source
        return None, None

    def run(
        self, smiles: str | None, source: str | None, *, index: int = 0
    ) -> ParentStructureResult | None:
        """Extract the parent with telemetry, returning null when disabled."""
        started = time.perf_counter()
        try:
            result = extract_parent_if_enabled(
                smiles, policy=self.policy, extractor=self.extractor
            )
        except _PARENT_ADAPTER_ERRORS as exc:
            if self.telemetry is not None:
                self.telemetry.record_adapter_error(
                    policy=self.policy,
                    error_type=type(exc).__name__,
                    input_source=source,
                )
            raise
        elapsed = time.perf_counter() - started
        if result is None:
            return None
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
        return result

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
    if isinstance(standardized, str) and standardized.strip():
        return standardized, "standardized_isomeric_smiles"
    if isinstance(fallback, str) and fallback.strip():
        return fallback, fallback_source
    return None, None


def project_parent_silver_records(
    records: list[GoldRecord],
    schema: ArrowSchema | None,
    data_schema: DataSchemaConfig | None,
) -> list[GoldRecord]:
    """Drop declared fields outside the physical projection, keeping unknown fields visible."""
    if data_schema is None or schema is None:
        return records
    schema_names = set(schema.names)
    if not schema_names.issuperset(PARENT_STRUCTURE_COLUMNS):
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
        extra_fields = {
            key: business_data[key]
            for key in PARENT_STRUCTURE_COLUMNS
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
