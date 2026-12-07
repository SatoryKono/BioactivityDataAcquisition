"""Pandera schema for ChEMBL Target entity.

Aligned with RULES.md v5.24 and ChEMBL 34 schema.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
)
from bioetl.domain.schemas.base import ETLRecordSchema
from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    build_target_classification_detail_model,
    register_canonical_classification_detail,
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
    "build_target_classification_detail_model",
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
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


register_canonical_classification_detail()


def build_target_classification_scalar_model(
    base: type[pa.DataFrameModel], name: str, module: str
) -> type[pa.DataFrameModel]:
    """Add V33 scalar columns and enforce atomic family/type pairs."""

    @pa.dataframe_check
    def scalar_pairs(_cls: type, frame: pd.DataFrame) -> pd.Series:
        family = frame["iuphar_family_name"].notna()
        family_id = frame["iuphar_family_id"].notna()
        type_name = frame["iuphar_type_name"].notna()
        type_index = frame["iuphar_type_index"].notna()
        match = frame["iuphar_match_status"]
        identity = frame["iuphar_target_id"].notna()
        annotation = frame["iuphar_annotation_status"].notna()
        return (
            (family == family_id)
            & (type_name == type_index)
            & match.eq("matched").fillna(False).eq(identity)
            & (~annotation | (match.eq("matched") & identity))
        ).fillna(False)

    fields = (
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    )
    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(fields, Series[str]),
        "__module__": module,
        "scalar_pairs": scalar_pairs,
    }
    for field in fields:
        namespace[field] = pa.Field(nullable=True, str_matches=r"^\S(?:.*\S)?$")
    return type(name, (base,), namespace)


TargetSchemaV32 = build_target_classification_detail_model(
    TargetSchemaV31,
    "TargetSchemaV32",
    "Persist IUPHAR detail as canonical JSON strings. Null means not computed.",
    __name__,
)

TargetSchemaV33 = build_target_classification_scalar_model(
    TargetSchemaV32, "TargetSchemaV33", __name__
)


def _check_target_rows(
    frame: pd.DataFrame, predicate: Callable[[Mapping[str, object]], bool]
) -> pd.Series:
    records = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
    return pd.Series((predicate(row) for row in records), index=frame.index, dtype=bool)


def build_target_classification_subclass_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
) -> type[pa.DataFrameModel]:
    """Share the same nullable fields and cross-column DQ across both writers."""

    @pa.dataframe_check
    def subclass_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        from bioetl.domain.normalization.target_subclass_decision import (
            valid_subclass_decision,
        )

        return _check_target_rows(frame, valid_subclass_decision)

    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(TARGET_CLASSIFICATION_V34_FIELDS, Series[str]),
        "__module__": module,
        "__doc__": "Nullable working subclass, subgroup, decision status and canonical provenance.",
        "subclass_decision": subclass_decision,
    }
    for field_name in TARGET_CLASSIFICATION_V34_FIELDS:
        namespace[field_name] = pa.Field(nullable=True)
    return type(name, (base,), namespace)


TargetSchemaV34 = build_target_classification_subclass_model(
    TargetSchemaV33, "TargetSchemaV34", __name__
)


def build_target_ec_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
    *,
    gold_contract_version: str | None = None,
) -> type[pa.DataFrameModel]:
    """Add the independent nullable EC axis and validate its source-scoped evidence."""

    @pa.dataframe_check
    def ec_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        from bioetl.domain.normalization.target_ec_decision import valid_ec_decision

        return _check_target_rows(frame, valid_ec_decision)

    fields = TARGET_CLASSIFICATION_V35_FIELDS
    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(fields, Series[str]),
        "__module__": module,
        "__doc__": "Scoped EC groups, assignment status and canonical source evidence.",
        "ec_decision": ec_decision,
        **{field: pa.Field(nullable=True) for field in fields},
    }
    if gold_contract_version is not None:
        namespace["_gold_contract_version"] = gold_contract_version
    return type(name, (base,), namespace)


TargetSchemaV35 = build_target_ec_model(TargetSchemaV34, "TargetSchemaV35", __name__)
