"""Compound stereochemistry is opt-in and uses runtime DI and stable identities."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from bioetl.application.composite.column_service import ColumnOrderService
from bioetl.application.core.stereochemistry import (
    StereochemistryService,
    project_stereochemistry_silver_records,
)
from bioetl.application.pipelines.chembl.molecule_transformer import MoleculeTransformer
from bioetl.application.pipelines.pubchem.transformer import PubChemCompoundTransformer
from bioetl.composition.bootstrap_contexts import PipelineCallbacksContext
from bioetl.infrastructure.config.stereochemistry_profile import (
    extend_stereochemistry_projection,
    resolve_stereochemistry_schema,
)
from bioetl.composition.factories.pipeline.transformer_builder import TransformerBuilder
from bioetl.composition.factories.services.builder import ServicesBuilder
from bioetl.composition.factories.services.pipeline_builder import (
    create_record_processor_from_pipeline,
)
from bioetl.domain.composite import (
    ColumnGroupConfig,
    DataSchemaConfig,
    LayerColumnConfig,
)
from bioetl.domain.config.runtime import (
    RuntimeConfig,
    StereoExecutionConfig,
    StereoPolicy,
)
from bioetl.domain.context import PipelineContext
from bioetl.domain.contracts.gold.chembl import ChEMBLMoleculeGoldSchema
from bioetl.domain.contracts.gold.pubchem import PubChemCompoundGoldSchema
from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COLUMNS,
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.types import RunType
from bioetl.infrastructure.adapters import stereochemistry as rdkit_adapter
from bioetl.infrastructure.config.domain_config_resolver import (
    resolve_domain_pipeline_config,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)

from tests.helpers.deterministic_ids import deterministic_run_uuid_from_callsite

if TYPE_CHECKING:
    from bioetl.application.core.base_transformer import BaseTransformer
    from bioetl.domain.types import BronzeRecord

pytestmark = pytest.mark.integration


@pytest.fixture
def mock_context() -> PipelineContext:
    logger = MagicMock()
    logger.bind.return_value = logger
    return PipelineContext(
        run_id=deterministic_run_uuid_from_callsite("compound-stereochemistry-wiring"),
        run_type=RunType.INCREMENTAL,
        logger=logger,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "entity", "transformer", "record", "source"),
    [
        (
            "chembl",
            "molecule",
            MoleculeTransformer,
            {
                "molecule_chembl_id": "CHEMBL25",
                "molecule_type": "Small molecule",
                "molecule_structures": {"canonical_smiles": "CCO"},
            },
            "canonical_smiles",
        ),
        (
            "pubchem",
            "compound",
            PubChemCompoundTransformer,
            {
                "cid": "702",
                "canonical_smiles": "CC",
                "isomeric_smiles": "CCO",
                "atom_stereo_count": 0,
                "bond_stereo_count": 0,
            },
            "standardized_isomeric_smiles",
        ),
    ],
)
async def test_opt_in_uses_injected_adapter_and_extends_only_enabled_hash(
    provider: str,
    entity: str,
    transformer: type[BaseTransformer],
    record: BronzeRecord,
    source: str,
    mock_context: PipelineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str | None] = []

    def calculate(
        self: rdkit_adapter.RdkitStereochemistry,
        smiles: str | None,
        /,
        *,
        policy: StereoPolicy,
    ) -> EnantiomerCountResult:
        assert policy.enabled
        calls.append(smiles)
        return EnantiomerCountResult(
            status=StereochemistryStatus.ACHIRAL,
            policy_version=policy.policy_version,
            enantiomer_pairs=0,
            chiral_isomers=0,
            achiral_isomers=1,
        )

    monkeypatch.setattr(
        rdkit_adapter.RdkitStereochemistry, "count_enantiomers", calculate
    )
    name = f"{provider}_{entity}"
    yaml = load_pipeline_config_from_root(name, configs_root=Path("configs"))
    domain = resolve_domain_pipeline_config(yaml, configs_root=Path("configs"))
    old = TransformerBuilder(provider, name, lambda _: entity).build(
        transformer_class=transformer,
        yaml_config=yaml,
        domain_config=domain,
        pandera_silver_schema=None,
        tracer=None,
        metrics=None,
    )
    assert old is not None
    old_row = await old.transform(mock_context, record, index=0)
    assert old_row is not None
    assert not set(STEREOCHEMISTRY_COLUMNS).intersection(old_row)
    assert calls == []

    execution = StereoExecutionConfig(StereoPolicy(enabled=True), "test-toolkit")
    active = TransformerBuilder(
        provider, name, lambda _: entity, stereochemistry=execution
    ).build(
        transformer_class=transformer,
        yaml_config=yaml,
        domain_config=domain,
        pandera_silver_schema=None,
        tracer=None,
        metrics=None,
    )
    assert active is not None
    new_row = await active.transform(mock_context, record, index=0)
    repeated = await active.transform(mock_context, record, index=0)
    assert new_row is not None
    assert repeated == new_row
    assert calls == ["CCO", "CCO"]
    assert new_row["entity_id"] == old_row["entity_id"]
    assert new_row["content_hash"] != old_row["content_hash"]
    assert new_row["enantiomer_pairs"] == 0
    assert new_row["achiral_isomers"] == 1
    assert new_row["stereochemistry_input_source"] == source
    assert new_row["stereochemistry_policy_version"] == execution.policy.policy_version

    gold_schema = (
        ChEMBLMoleculeGoldSchema if provider == "chembl" else PubChemCompoundGoldSchema
    ).to_schema()
    for selected, stereo, expected in (
        (old, None, old_row),
        (active, execution, new_row),
    ):
        runtime = RuntimeConfig(run_type=RunType.INCREMENTAL, stereochemistry=stereo)
        pipeline = SimpleNamespace(
            config=domain,
            context=mock_context,
            runtime=runtime,
            services=MagicMock(),
            transformer=selected,
        )
        processor = create_record_processor_from_pipeline(
            pipeline=pipeline,
            silver_schema=None,
            gold_schema=gold_schema,
            callbacks=PipelineCallbacksContext(
                transform=selected.transform_pre_silver,
                gold_filter=MagicMock(),
                gold_transform=MagicMock(),
            ),
            create_record_processor_fn=ServicesBuilder.create_record_processor,
        )
        normalizer = processor._transformer._normalization_processor
        assert normalizer is not None
        payload = await selected.transform_pre_silver(mock_context, record, index=0)
        assert payload is not None
        assert normalizer.finalize_pre_silver(payload, mock_context, 0) == expected


def test_schema_selection_requires_migration_profile_and_strict_drift_policy() -> None:
    yaml = load_pipeline_config_from_root(
        "chembl_molecule", configs_root=Path("configs")
    )
    disabled = RuntimeConfig(run_type=RunType.INCREMENTAL)
    enabled = RuntimeConfig(
        run_type=RunType.INCREMENTAL,
        stereochemistry=StereoExecutionConfig(
            StereoPolicy(enabled=True), "test-toolkit"
        ),
    )
    assert resolve_stereochemistry_schema(yaml, disabled) is None
    with pytest.raises(ValueError, match="explicit v1 output schema"):
        resolve_stereochemistry_schema(yaml, enabled)
    profile = yaml.model_copy(update={"stereochemistry_output_schema": "v1"})
    with pytest.raises(ValueError, match="mismatch policy error"):
        resolve_stereochemistry_schema(profile, enabled)
    profile = profile.model_copy(
        update={
            "sink": {
                **profile.sink,
                "silver": profile.sink["silver"].model_copy(
                    update={"on_schema_mismatch": "error"}
                ),
            },
        }
    )
    assert resolve_stereochemistry_schema(profile, disabled) is not None
    assert resolve_stereochemistry_schema(profile, enabled) is not None
    domain = resolve_domain_pipeline_config(profile, configs_root=Path("configs"))
    projected = extend_stereochemistry_projection(domain)
    assert projected.table == domain.table
    assert projected.data_schema is not None
    for layer in ("silver", "gold"):
        names = {
            name
            for group in projected.data_schema.get_layer_groups(layer)
            for name in group.fields
        }
        assert names.issuperset(STEREOCHEMISTRY_COLUMNS)


def test_missing_structure_is_nullable_and_disabled_has_no_fields() -> None:
    calculator = rdkit_adapter.RdkitStereochemistry()
    empty = {
        "standardized": " ",
        "fallback": None,
        "fallback_source": "canonical_smiles",
    }
    assert (
        StereochemistryService(StereoPolicy(), calculator).record_fields(**empty) == {}
    )
    result = StereochemistryService(
        StereoPolicy(enabled=True), calculator
    ).record_fields(**empty)
    assert result["stereochemistry_status"] == "missing_structure"
    assert result["enantiomer_pairs"] is None
    assert result["stereochemistry_input_source"] is None


def test_projection_keeps_unknown_input_visible_to_the_strict_writer() -> None:
    config = DataSchemaConfig(
        column_groups=(
            ColumnGroupConfig(name="business", fields=("legacy_only", "cid")),
        )
    )
    records = [{"cid": 702, "legacy_only": "discard", "unknown": True}]
    legacy = pa.schema([pa.field("cid", pa.int64())])
    assert project_stereochemistry_silver_records(records, legacy, config) is records
    assert project_stereochemistry_silver_records(records, None, config) is records
    active_fields = pa.schema(
        [*legacy, *(pa.field(name, pa.string()) for name in STEREOCHEMISTRY_COLUMNS)]
    )
    assert (
        project_stereochemistry_silver_records(records, active_fields, None) is records
    )
    assert project_stereochemistry_silver_records(records, active_fields, config) == [
        {"cid": 702, "unknown": True}
    ]


@pytest.mark.parametrize("group_name", ["business", "properties", "compound_data"])
def test_profile_checks_pipeline_and_keeps_explicit_layer_selection(
    group_name: str,
) -> None:
    yaml = load_pipeline_config_from_root(
        "chembl_assay", configs_root=Path("configs")
    ).model_copy(update={"stereochemistry_output_schema": "v1"})
    runtime = RuntimeConfig(run_type=RunType.INCREMENTAL)
    with pytest.raises(ValueError, match="supports only compound pipelines"):
        resolve_stereochemistry_schema(yaml, runtime)
    domain = resolve_domain_pipeline_config(
        load_pipeline_config_from_root(
            "pubchem_compound", configs_root=Path("configs")
        ),
        configs_root=Path("configs"),
    )
    layer = LayerColumnConfig(columns=("cid", "stereochemistry_status"))
    business = ColumnGroupConfig(name=group_name, fields=("cid",))
    gold = LayerColumnConfig(column_groups=(business,))
    projected = extend_stereochemistry_projection(
        replace(domain, data_schema=DataSchemaConfig(silver=layer, gold=gold))
    )
    assert projected.data_schema is not None
    assert projected.data_schema.silver == LayerColumnConfig(
        columns=(
            "cid",
            "stereochemistry_status",
            *(
                name
                for name in STEREOCHEMISTRY_COLUMNS
                if name != "stereochemistry_status"
            ),
        )
    )
    assert projected.data_schema.get_layer_groups("gold")[0].fields == (
        "cid",
        *STEREOCHEMISTRY_COLUMNS,
    )
    assert (
        extend_stereochemistry_projection(replace(domain, data_schema=None)).data_schema
        is None
    )

    groups = (ColumnGroupConfig(name="system", fields=("_run_id",)), business)
    included = LayerColumnConfig(include_groups=(group_name,))
    grouped = extend_stereochemistry_projection(
        replace(
            domain,
            column_groups=groups,
            data_schema=DataSchemaConfig(column_groups=groups, silver=included),
        )
    )
    order = ColumnOrderService(MagicMock(), column_groups=grouped.column_groups)
    assert order.filter_by_layer_config(
        ("_run_id", "cid", *STEREOCHEMISTRY_COLUMNS), included
    ) == ["cid", *STEREOCHEMISTRY_COLUMNS]
