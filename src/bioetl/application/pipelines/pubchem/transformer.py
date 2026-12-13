# Host/cast bridge residual; prefer Protocol self when rewriting module.
"""PubChem Molecule Transformer.

Transforms raw PubChem compound records into Silver-layer format using
the PubchemMolecule domain entity for validation and invariant checking.

.. versionchanged:: 2.0.0
    Uses PubchemMolecule (canonical) instead of Compound (deprecated).
"""

from __future__ import annotations

__all__ = ["PubChemCompoundTransformer"]

from typing import TYPE_CHECKING, cast, override

from bioetl.application.core.base_transformer import (
    BaseTransformer,
    FilteredOutError,
)
from bioetl.application.core.normalization_fallbacks import select_calculation_input
from bioetl.application.core.parent_structure import (
    ParentRecordMixin,
    resolve_stereo_input,
)
from bioetl.application.core.pre_silver_record import PreSilverRecord
from bioetl.application.core.stereochemistry import StereochemistryRecordMixin
from bioetl.application.pipelines.common.publication_transformer_context import (
    install_runtime_transformer_init,
)
from bioetl.application.pipelines.pubchem._compound_business_data import (
    build_compound_business_data,
)
from bioetl.domain.entities import PubchemMolecule
from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.types import BronzeRecord, SilverRecord


class PubChemCompoundTransformer(
    ParentRecordMixin, StereochemistryRecordMixin, BaseTransformer
):
    """Transformer for PubChem compound records.

    Uses PubchemMolecule domain entity (canonical name) for validation
    and lineage tracking. Records without structural identifiers
    (SMILES/InChI) are skipped per entity invariant validation.
    """

    entity_class = PubchemMolecule

    @override
    def _enrich_normalized_business_data(
        self, context: PipelineContext, index: int, business_data: JsonDict
    ) -> JsonDict:
        calculation = self._stereochemistry
        parent = self._parent
        if calculation is None and parent is None:
            return business_data
        standardized = business_data.get("standardized_isomeric_smiles")
        fallback = business_data.get("isomeric_smiles")
        parent_result = None
        parent_fields: JsonDict = {}
        if parent is not None:
            parent_smiles, parent_source = select_calculation_input(
                standardized, fallback, "isomeric_smiles"
            )
            parent_result = parent.run(parent_smiles, parent_source, index=index)
            parent_fields = parent.project(parent_result, parent_source)
        stereo_fields: JsonDict = {}
        if calculation is not None:
            stereo_smiles, stereo_source = resolve_stereo_input(
                standardized=standardized,
                fallback=fallback,
                fallback_source="isomeric_smiles",
                parent=parent_result,
            )
            stereo_fields = calculation.record_fields(
                standardized=None,
                fallback=stereo_smiles,
                fallback_source=stereo_source or "isomeric_smiles",
                index=index,
            )
        return {
            **business_data,
            **parent_fields,
            **stereo_fields,
        }

    async def _transform_impl(
        self,
        context: PipelineContext,
        record: BronzeRecord,
        index: int,
    ) -> SilverRecord | None:
        """Transform raw PubChem record to Silver format.

        Args:
            context: Pipeline context with run_id, run_type, logger.
            record: Raw Bronze record from PubChem.
            index: Sequential index of the record in the pipeline run.

        Returns:
            SilverRecord if transformation successful, None if skipped.

        """
        try:
            prepared = self._build_compound_business_data(context, record, index)
            cid, business_data = prepared
            return cast(  # pyright: ignore[reportInvalidCast]
                "SilverRecord",
                self._finalize_prepared_business_data(
                    context=context,
                    source_id=str(cid),
                    identity_record={"molecule_id": cid},
                    index=index,
                    business_data=cast(JsonDict, business_data),
                ),
            )
        except (FilteredOutError, ValueError) as e:
            context.logger.warning(
                "Skipping PubChem compound: validation failed",
                error=str(e),
                index=index,
            )
            return None

    async def transform_pre_silver(
        self,
        context: PipelineContext,
        record: BronzeRecord,
        index: int,
    ) -> PreSilverRecord | None:
        """Build an intermediate PubChem payload for application finalization."""
        try:
            prepared = self._build_compound_business_data(context, record, index)
            cid, business_data = prepared
            return self._build_pre_silver_from_business_data(
                source_id=str(cid),
                identity_record={"molecule_id": cid},
                business_data=cast(JsonDict, business_data),
            )
        except (FilteredOutError, ValueError) as e:
            context.logger.warning(
                "Skipping PubChem compound: validation failed",
                error=str(e),
                index=index,
            )
            return None

    def _build_compound_business_data(
        self,
        context: PipelineContext,
        record: BronzeRecord,
        index: int,
    ) -> tuple[object, dict[str, object]]:
        """Build PubChem business data prior to hash finalization."""
        prepared = build_compound_business_data(
            record,
            validate_inchi_key=self.validate_value_object,
            serialize_json_list=self.serialize_json_list,
        )
        if prepared is None:
            context.logger.warning(
                "Skipping PubChem compound: missing compound identifier",
                index=index,
            )
            raise FilteredOutError(
                "Record missing required PubChem compound identifier",
                details={
                    "policy_stage": "structural",
                    "reason_code": "missing_compound_identifier",
                    "rule_type": "required_fields",
                    "field": "molecule_id",
                },
            )
        return prepared


install_runtime_transformer_init(
    PubChemCompoundTransformer,
    "pubchem",
    "compound",
)
