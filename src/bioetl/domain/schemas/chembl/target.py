"""Pandera schema for ChEMBL Target entity.

Aligned with RULES.md v5.24 and ChEMBL 34 schema.
"""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.schemas.base import ETLRecordSchema
from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    _check_target_rows,
    build_target_classification_detail_model,
    build_target_effective_subclass_model,
    build_target_enzyme_subclass_model,
    register_canonical_classification_detail,
)
from bioetl.domain.schemas.chembl._target_model_factories import (
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
    candidate_decision_predicate,
)
from bioetl.domain.schemas.constants import (
    CHEMBL_ID_PATTERN,
    TARGET_ORGANISM_CLASSES,
    TARGET_TYPES,
)

Series = pa.typing.Series

__all__ = [
    "TargetSchema",
    "TargetSchemaV31",
    "TargetSchemaV32",
    "TargetSchemaV33",
    "TargetSchemaV34",
    "TargetSchemaV35",
    "TargetSchemaV36",
    "build_candidate_decision_model",
    "build_target_classification_detail_model",
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
    "build_target_effective_subclass_model",
    "build_target_enzyme_subclass_model",
    "register_canonical_classification_detail",
]


class TargetSchema(ETLRecordSchema):
    """Target validation schema for Silver layer."""

    # === Primary Key ===
    # tid: Series[int] = pa.Field(
    #     nullable=False, description="Primary key."
    # )
    # Removed tid as it is not in Silver schema. target_id is the PK.

    # === Identifiers ===
    target_id: Series[str] = pa.Field(
        nullable=False,
        unique=True,
        str_matches=CHEMBL_ID_PATTERN,
        description="ChEMBL ID.",
    )

    # === Classification ===
    target_type: Series[str] = pa.Field(
        nullable=False,
        isin=list(TARGET_TYPES),
        description="Target type.",
    )
    # target_parent_type: Optional[Series[str]] = pa.Field(
    #     nullable=True,
    #     isin=["MOLECULAR", "NON-MOLECULAR", "PROTEIN", "UNDEFINED"],
    #     description="Target parent type.",
    # )

    # === Metadata ===
    pref_name: Series[str] = pa.Field(nullable=False, description="Preferred name.")
    taxonomy_id: Series[pd.Int64Dtype] | None = pa.Field(
        nullable=True, description="NCBI Taxonomy ID."
    )
    organism: Series[str] = pa.Field(nullable=False, description="Organism.")
    organism_class: Series[str] | None = pa.Field(
        nullable=True,
        isin=list(TARGET_ORGANISM_CLASSES),
        description="Organism cellularity classification.",
    )
    species_group_flag: Series[bool] = pa.Field(
        nullable=False,
        coerce=False,
        description="Species group flag.",
    )
    target_description: Series[str] | None = pa.Field(
        nullable=True, description="Target description."
    )

    target_protein_synonyms: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited UNIPROT-derived target synonyms or unknown.",
    )
    target_gene_synonyms: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited gene-symbol-derived target synonyms or unknown.",
    )
    target_ec_numbers: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited EC-number-derived target synonyms or unknown.",
    )
    target_xref_pdb_ids: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited PDB/PDBe xref IDs or unknown.",
    )
    target_xref_go_component: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited GO cellular component xref names or unknown.",
    )
    target_xref_go_function: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited GO molecular function xref names or unknown.",
    )
    target_xref_go_process: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited GO biological process xref names or unknown.",
    )
    target_xref_hgnc_ids: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited HGNC xref IDs or unknown.",
    )
    target_xref_reactome_ids: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited Reactome xref IDs or unknown.",
    )
    target_xref_uniprot_ids: Series[str] | None = pa.Field(
        nullable=True,
        description="Pipe-delimited UniProt xref IDs or unknown.",
    )

    # === Flattened Component Fields (JSON Arrays) ===
    primary_component_id: Series[float] | None = pa.Field(
        nullable=True,
        coerce=True,
        description="Primary component ID (first from list).",
    )
    protein_classifications: Series[str] | None = pa.Field(
        nullable=True,
        description="JSON string of aggregated component protein classifications.",
    )
    target_protein_class_id_L1: Series[str] | None = pa.Field(
        nullable=True, description="L1 target protein class ID."
    )
    target_protein_class_name_L1: Series[str] | None = pa.Field(
        nullable=True, description="L1 target protein class name."
    )
    target_protein_class_desc_L1: Series[str] | None = pa.Field(
        nullable=True, description="L1 target protein class description."
    )
    target_protein_class_id_L2: Series[str] | None = pa.Field(
        nullable=True, description="L2 target protein class ID."
    )
    target_protein_class_name_L2: Series[str] | None = pa.Field(
        nullable=True, description="L2 target protein class name."
    )
    target_protein_class_desc_L2: Series[str] | None = pa.Field(
        nullable=True, description="L2 target protein class description."
    )
    target_protein_class_id_L3: Series[str] | None = pa.Field(
        nullable=True, description="L3 target protein class ID."
    )
    target_protein_class_name_L3: Series[str] | None = pa.Field(
        nullable=True, description="L3 target protein class name."
    )
    target_protein_class_desc_L3: Series[str] | None = pa.Field(
        nullable=True, description="L3 target protein class description."
    )
    target_protein_class_id_L4: Series[str] | None = pa.Field(
        nullable=True, description="L4 target protein class ID."
    )
    target_protein_class_name_L4: Series[str] | None = pa.Field(
        nullable=True, description="L4 target protein class name."
    )
    target_protein_class_desc_L4: Series[str] | None = pa.Field(
        nullable=True, description="L4 target protein class description."
    )
    target_protein_class_id_L5: Series[str] | None = pa.Field(
        nullable=True, description="L5 target protein class ID."
    )
    target_protein_class_name_L5: Series[str] | None = pa.Field(
        nullable=True, description="L5 target protein class name."
    )
    target_protein_class_desc_L5: Series[str] | None = pa.Field(
        nullable=True, description="L5 target protein class description."
    )
    component_accessions: Series[str] | None = pa.Field(
        nullable=True, description="Canonical JSON array of component accessions."
    )
    component_descriptions: Series[str] | None = pa.Field(
        nullable=True, description="Canonical JSON array of component descriptions."
    )
    component_ids: Series[str] | None = pa.Field(
        nullable=True, description="Canonical JSON array of component IDs."
    )
    component_types: Series[str] | None = pa.Field(
        nullable=True, description="Canonical JSON array of component types."
    )
    component_relationships: Series[str] | None = pa.Field(
        nullable=True, description="Canonical JSON array of component relationships."
    )

    # === Complex Fields (JSON Strings) ===
    target_components: Series[str] | None = pa.Field(
        nullable=True, description="JSON string of target components."
    )
    cross_references: Series[str] | None = pa.Field(
        nullable=True, description="JSON string of cross references."
    )
    target_component_synonyms: Series[str] | None = pa.Field(
        nullable=True, description="JSON string of aggregated component synonyms."
    )

    class Config:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Pandera configuration."""

        strict = True
        ordered = False
        coerce = False


class TargetSchemaV31(TargetSchema):
    """Add the complete nullable IUPHAR projection only for enrich runs."""

    iuphar_target_id: Series[str] = pa.Field(nullable=True)
    iuphar_class: Series[str] = pa.Field(nullable=True)
    iuphar_match_status: Series[str] = pa.Field(nullable=True)
    iuphar_annotation_status: Series[str] = pa.Field(nullable=True)
    local_class: Series[str] = pa.Field(nullable=True)
    effective_class: Series[str] = pa.Field(nullable=True)
    effective_source: Series[str] = pa.Field(nullable=True)
    decision_status: Series[str] = pa.Field(nullable=True)
    target_class_profile_sha256: Series[str] = pa.Field(
        nullable=True, str_matches=r"^[0-9a-f]{64}$"
    )


def build_candidate_decision_model(
    base: type[pa.DataFrameModel],
    accepted: Mapping[str, Mapping[str, str | None]],
) -> type[pa.DataFrameModel]:
    """Bind an isolated V37 Silver or Gold schema to a reference replay."""
    matches = candidate_decision_predicate(accepted)

    @pa.dataframe_check
    def candidate_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        return _check_target_rows(frame, matches)

    return type(
        f"{base.__name__}Candidate",
        (base,),
        {"__module__": __name__, "candidate_decision": candidate_decision},
    )


register_canonical_classification_detail()

TargetSchemaV32 = build_target_classification_detail_model(
    TargetSchemaV31,
    "TargetSchemaV32",
    "Persist IUPHAR detail as canonical JSON strings. Null means not computed.",
    __name__,
)

TargetSchemaV33 = build_target_classification_scalar_model(
    TargetSchemaV32, "TargetSchemaV33", __name__
)
TargetSchemaV34 = build_target_classification_subclass_model(
    TargetSchemaV33, "TargetSchemaV34", __name__
)
TargetSchemaV35 = build_target_ec_model(TargetSchemaV34, "TargetSchemaV35", __name__)
TargetSchemaV36 = build_target_enzyme_subclass_model(
    TargetSchemaV35, "TargetSchemaV36", __name__
)
TargetSchemaV37 = build_target_effective_subclass_model(
    TargetSchemaV35, "TargetSchemaV37", __name__
)
TargetSchemaV40 = build_target_effective_subclass_model(
    TargetSchemaV35,
    "TargetSchemaV40",
    __name__,
    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
    owner_layer="target_silver",
)
