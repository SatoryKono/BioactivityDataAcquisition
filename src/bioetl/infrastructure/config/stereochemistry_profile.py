"""Select the explicit additive layout for migrated compound tables."""

from __future__ import annotations

from dataclasses import dataclass, replace

import pyarrow as pa

from bioetl.domain.composite import ColumnGroupConfig, LayerColumnConfig
from bioetl.domain.config import PipelineConfig, RuntimeConfig
from bioetl.domain.contracts.compound_stereochemistry import (
    ChEMBLMoleculeStereoGoldSchema,
    MoleculeStereoSchema,
    PubChemCompoundStereoGoldSchema,
    PubchemMoleculeStereoSchema,
)
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
    STEREOCHEMISTRY_COUNT_COLUMNS,
    STEREOCHEMISTRY_METADATA_COLUMNS,
)
from bioetl.domain.normalization.profiles import (
    FieldRule,
    NormalizationProfile,
    resolve_normalization_profile,
)
from bioetl.infrastructure.config.pipeline_normalizers import is_business_column_group
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig


def stereochemistry_arrow_fields() -> tuple[pa.Field, ...]:
    """Return the additive Delta field definitions for Silver and Gold."""
    return (
        *(pa.field(name, pa.int64()) for name in STEREOCHEMISTRY_COUNT_COLUMNS),
        *(pa.field(name, pa.string()) for name in STEREOCHEMISTRY_METADATA_COLUMNS),
    )


@dataclass(frozen=True, slots=True)
class StereochemistryOutputSchema:
    """Pandera contract pair for one compound pipeline's v1 layout."""

    pandera_silver: type[object]
    gold: type[object]

    @staticmethod
    def silver(base: pa.Schema) -> pa.Schema:
        """Preserve the legacy columns and add physical nullable types."""
        return pa.schema(
            [*base, *stereochemistry_arrow_fields()], metadata=base.metadata
        )


_OUTPUT_SCHEMAS = {
    "chembl_molecule": StereochemistryOutputSchema(
        MoleculeStereoSchema, ChEMBLMoleculeStereoGoldSchema
    ),
    "pubchem_compound": StereochemistryOutputSchema(
        PubchemMoleculeStereoSchema, PubChemCompoundStereoGoldSchema
    ),
}


def resolve_stereochemistry_schema(
    config: PipelineYamlConfig, runtime: RuntimeConfig
) -> StereochemistryOutputSchema | None:
    """Require explicit output activation before an enabled compound run writes."""
    available = _OUTPUT_SCHEMAS.get(config.pipeline_name)
    if config.stereochemistry_output_schema != "v1":
        if (
            available is not None
            and runtime.stereochemistry is not None
            and runtime.stereochemistry.policy.enabled
        ):
            raise ValueError(
                "Stereochemistry requires the explicit v1 output schema. "
                "Apply the Delta migration passport before enabling the calculation."
            )
        return None
    if available is None:
        raise ValueError(
            "The v1 stereochemistry output schema supports only compound pipelines"
        )
    sink = config.sink.get("silver")
    if sink is not None and sink.on_schema_mismatch != "error":
        raise ValueError(
            "The stereochemistry output schema requires Silver schema mismatch policy error"
        )
    return available


def resolve_stereochemistry_normalization_profile(
    config: PipelineConfig, runtime: RuntimeConfig | None
) -> NormalizationProfile | None:
    """Admit the six derived fields only when the compound calculation is enabled."""
    if config.pipeline_name not in _OUTPUT_SCHEMAS or runtime is None:
        return None
    execution = runtime.stereochemistry
    if execution is None or not execution.policy.enabled:
        return None
    base = resolve_normalization_profile(config.provider, config.entity_type)
    if base is None:
        raise ValueError(
            "The compound stereochemistry profile requires base normalization"
        )
    derived_rules = {
        name: FieldRule(field_name=name) for name in STEREOCHEMISTRY_COLUMNS
    }
    return replace(base, field_rules={**base.field_rules, **derived_rules})


def _append_columns(columns: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*columns, *STEREOCHEMISTRY_COLUMNS)))


def _extend_groups(
    groups: tuple[ColumnGroupConfig, ...],
) -> tuple[ColumnGroupConfig, ...]:
    return tuple(
        replace(group, fields=_append_columns(group.fields))
        if is_business_column_group(group.name)
        else group
        for group in groups
    )


def _extend_layer(layer: LayerColumnConfig | None) -> LayerColumnConfig | None:
    if layer is None:
        return None
    if layer.columns is not None:
        return replace(layer, columns=_append_columns(layer.columns))
    if layer.column_groups is not None:
        return replace(layer, column_groups=_extend_groups(layer.column_groups))
    return layer


def extend_stereochemistry_projection(config: PipelineConfig) -> PipelineConfig:
    """Keep layer order and expose the new columns only for the selected layout."""
    schema = config.data_schema
    if schema is not None:
        schema = replace(
            schema,
            column_groups=_extend_groups(schema.column_groups),
            silver=_extend_layer(schema.silver),
            gold=_extend_layer(schema.gold),
        )
    return replace(
        config,
        column_groups=_extend_groups(config.column_groups),
        data_schema=schema,
    )
