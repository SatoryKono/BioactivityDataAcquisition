# mypy: disable-error-code="misc,untyped-decorator"
"""Composite activity/assay/target Gold schemas."""

from __future__ import annotations

from typing import cast

import pandera.pandas as pa
from pandera.typing import DataFrame, Series

from bioetl.domain.contracts.gold._composite_gold_common_schema import (
    CompositeLookupLineageSchema,
)

COMPOSITE_TARGET_GOLD_VERSION = "1.1.0"
_NONBLANK_PATTERN = r".*\S.*"


class CompositeActivityGoldSchema(CompositeLookupLineageSchema):
    """Schema for Composite Activity in Gold layer."""

    activity_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL activity identifier retained as activity lineage anchor.",
    )
    molecule_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL molecule identifier used as activity-to-molecule lineage anchor.",
    )
    assay_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL assay identifier used as activity-to-assay lineage anchor.",
    )
    target_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL target identifier used as activity-to-target lineage anchor.",
    )
    taxonomy_id: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        description="NCBI taxonomy identifier retained as inherited target lineage metadata.",
    )
    publication_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL publication identifier used as activity-to-publication lineage anchor.",
    )
    record_id: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        description="ChEMBL compound record identifier retained as source-scoped lineage.",
    )
    src_id: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        description="Provider source identifier retained as source-scoped lineage metadata.",
    )
    canonical_smiles: Series[str] = pa.Field(
        nullable=True,
        description="Inherited molecule structure identifier retained for activity context.",
    )
    type: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL raw activity measurement type, not a generic canonical type.",
    )
    relation: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL raw activity measurement relation, not a generic canonical relation.",
    )
    value: Series[float] = pa.Field(
        nullable=True,
        description="ChEMBL raw activity measurement value, not a generic canonical value.",
    )


class CompositeAssayGoldSchema(CompositeLookupLineageSchema):
    """Schema for Composite Assay in Gold layer."""

    assay_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL assay identifier retained as assay lineage anchor.",
    )
    target_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL target identifier used as assay-to-target lineage anchor.",
    )
    publication_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL publication identifier used as assay-to-publication lineage anchor.",
    )
    src_id: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        description="Provider source identifier retained as source-scoped lineage metadata.",
    )
    description: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL assay description retained as source-scoped metadata.",
    )
    score: Series[float] = pa.Field(
        nullable=True,
        description="ChEMBL assay confidence score retained as source-scoped metadata.",
    )
    cell_type: Series[str] = pa.Field(
        nullable=True,
        description="Inherited cell-line type retained as optional composite assay context metadata.",
    )
    clo_id: Series[str] = pa.Field(
        nullable=True,
        description=(
            "Inherited CLO ontology identifier retained as optional "
            "composite assay cell-line lineage metadata."
        ),
    )


class CompositeTargetGoldSchema(CompositeLookupLineageSchema):
    """Schema for Composite Target in Gold layer."""

    @classmethod
    def build_schema_(cls, **kwargs: object) -> pa.DataFrameSchema:
        """Publish the contract version in the runtime schema metadata."""
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": COMPOSITE_TARGET_GOLD_VERSION}
        return schema

    target_id: Series[str] = pa.Field(
        nullable=True,
        description="ChEMBL target identifier retained as target lineage anchor.",
    )
    uniprot_accession: Series[str] = pa.Field(
        nullable=True,
        description="UniProt accession retained as partial cross-source protein lineage anchor.",
    )
    taxonomy_id: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        description="NCBI taxonomy identifier retained as organism lineage metadata.",
    )
    description: Series[str] = pa.Field(
        nullable=True,
        description="Target description retained as source-scoped metadata.",
    )
    protein_classifications: Series[str] = pa.Field(
        nullable=True,
        description="Deterministic JSON provenance for target protein classifications.",
    )
    target_protein_class_id_L1: Series[str] = pa.Field(
        nullable=True, description="L1 target protein class ID."
    )
    target_protein_class_name_L1: Series[str] = pa.Field(
        nullable=True, description="L1 target protein class name."
    )
    target_protein_class_desc_L1: Series[str] = pa.Field(
        nullable=True, description="L1 target protein class description."
    )
    target_protein_class_id_L2: Series[str] = pa.Field(
        nullable=True, description="L2 target protein class ID."
    )
    target_protein_class_name_L2: Series[str] = pa.Field(
        nullable=True, description="L2 target protein class name."
    )
    target_protein_class_desc_L2: Series[str] = pa.Field(
        nullable=True, description="L2 target protein class description."
    )
    target_protein_class_id_L3: Series[str] = pa.Field(
        nullable=True, description="L3 target protein class ID."
    )
    target_protein_class_name_L3: Series[str] = pa.Field(
        nullable=True, description="L3 target protein class name."
    )
    target_protein_class_desc_L3: Series[str] = pa.Field(
        nullable=True, description="L3 target protein class description."
    )
    target_protein_class_id_L4: Series[str] = pa.Field(
        nullable=True, description="L4 target protein class ID."
    )
    target_protein_class_name_L4: Series[str] = pa.Field(
        nullable=True, description="L4 target protein class name."
    )
    target_protein_class_desc_L4: Series[str] = pa.Field(
        nullable=True, description="L4 target protein class description."
    )
    target_protein_class_id_L5: Series[str] = pa.Field(
        nullable=True, description="L5 target protein class ID."
    )
    target_protein_class_name_L5: Series[str] = pa.Field(
        nullable=True, description="L5 target protein class name."
    )
    target_protein_class_desc_L5: Series[str] = pa.Field(
        nullable=True, description="L5 target protein class description."
    )
    target_protein_class_type: Series[str] = pa.Field(
        nullable=True,
        description="Deterministic target-level protein class type from informative L1 values.",
    )
    top_level_count: Series[float] = pa.Field(
        nullable=True,
        ge=0,
        coerce=True,
        description="Count of unique informative canonical L1 protein classes.",
    )

    @pa.check("top_level_count", name="top_level_count_integer")
    def top_level_count_integer(cls, series: Series[float]) -> Series[bool]:
        """Require nullable aggregate counts to remain integer-valued."""
        return cast(Series[bool], series.isna() | series.mod(1).eq(0))

    canonical_top_levels: Series[str] = pa.Field(
        nullable=True,
        description="JSON array of unique canonical L1 values observed for the target.",
    )
    counted_top_levels: Series[str] = pa.Field(
        nullable=True,
        description="JSON array of canonical L1 values used for target type aggregation.",
    )
    ignored_top_levels: Series[str] = pa.Field(
        nullable=True,
        description="JSON array of non-counting canonical L1 values preserved for audit.",
    )
    primary_top_level: Series[str] = pa.Field(
        nullable=True,
        description="Single informative canonical L1 when exactly one is present.",
    )
    target_type_reason_code: Series[str] = pa.Field(
        nullable=True,
        description="Reason code explaining target_protein_class_type derivation.",
    )
    multifunctional_origin: Series[str] = pa.Field(
        nullable=True,
        description="Origin code for multifunctional target classification.",
    )
    major_family: Series[str] = pa.Field(
        nullable=True,
        description="JSON array of independent L2+ major family classifications.",
    )
    major_family_rule_version: Series[str] = pa.Field(
        nullable=True,
        description="Version of the L2+ major family derivation rule.",
    )
    target_type_rule_version: Series[str] = pa.Field(
        nullable=True,
        description="Version of the target_protein_class_type aggregation rule.",
    )
    l1_mapping_version: Series[str] = pa.Field(
        nullable=True,
        description="Version of the canonical L1 mapping used for aggregation.",
    )

    iuphar_target_id: Series[str] | None = pa.Field(nullable=True)
    iuphar_class: Series[str] | None = pa.Field(nullable=True)
    iuphar_match_status: Series[str] | None = pa.Field(nullable=True)
    iuphar_annotation_status: Series[str] | None = pa.Field(nullable=True)
    local_class: Series[str] | None = pa.Field(nullable=True)
    effective_class: Series[str] | None = pa.Field(nullable=True)
    effective_source: Series[str] | None = pa.Field(nullable=True)
    decision_status: Series[str] | None = pa.Field(nullable=True)
    target_class_profile_sha256: Series[str] | None = pa.Field(
        nullable=True, str_matches=r"^[0-9a-f]{64}$"
    )


class CompositeTargetGoldSchemaV120(CompositeTargetGoldSchema):
    """Opt-in 1.2 contract; all classification columns are explicitly present."""

    iuphar_target_id: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_class: Series[str] = pa.Field(nullable=True)
    iuphar_match_status: Series[str] = pa.Field(
        nullable=True,
        isin=[
            "matched",
            "ambiguous",
            "identity_conflict",
            "insufficient_input",
            "source_unavailable",
            "not_found",
            "contract_error",
        ],
    )
    iuphar_annotation_status: Series[str] = pa.Field(
        nullable=True,
        isin=["available", "partial", "unmapped_type", "conflicting", "not_available"],
    )
    local_class: Series[str] = pa.Field(nullable=True)
    effective_class: Series[str] = pa.Field(nullable=True)
    effective_source: Series[str] = pa.Field(
        nullable=True,
        isin=["iuphar_normalized", "local_rule", "ec_rule", "keyword_rule", "none"],
    )
    decision_status: Series[str] = pa.Field(
        nullable=True, isin=["resolved", "requires_review", "unresolved"]
    )
    target_class_profile_sha256: Series[str] = pa.Field(
        nullable=True, str_matches=r"^[0-9a-f]{64}$"
    )
    iuphar_family_name: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_family_id: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_type_name: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_type_index: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )

    @classmethod
    def build_schema_(cls, **kwargs: object) -> pa.DataFrameSchema:
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": "1.2.0"}
        return schema

    @pa.dataframe_check
    def paired_reference_annotations(
        cls, frame: DataFrame[CompositeTargetGoldSchemaV120]
    ) -> Series[bool]:
        """Require atomic pairs independently of identity and direct annotation."""
        family = frame.iuphar_family_name.notna()
        kind = frame.iuphar_type_name.notna()
        matched = frame.iuphar_match_status.eq("matched").fillna(False)
        return cast(
            Series[bool],
            (family == frame.iuphar_family_id.notna())
            & (kind == frame.iuphar_type_index.notna())
            & (matched == frame.iuphar_target_id.notna())
            & (frame.iuphar_annotation_status.isna() | matched)
            & (frame.iuphar_class.isna() | matched),
        )
