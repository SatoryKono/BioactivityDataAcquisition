"""Exercise the compound v1 migration with the physical Delta writers."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from shutil import copytree
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from deltalake import DeltaTable, Field, write_deltalake

from bioetl.application.core.stereochemistry import (
    project_stereochemistry_silver_records,
)
from bioetl.application.pipelines.chembl.molecule_transformer import MoleculeTransformer
from bioetl.application.pipelines.pubchem.transformer import PubChemCompoundTransformer
from bioetl.infrastructure.config.stereochemistry_profile import (
    extend_stereochemistry_projection,
    resolve_stereochemistry_schema,
)
from bioetl.composition.factories.pipeline.transformer_builder import TransformerBuilder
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
    STEREOCHEMISTRY_COUNT_COLUMNS,
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.ports.storage.silver_port import SilverWriteRequest
from bioetl.domain.types import RunType
from bioetl.domain.schemas.common.molecule_base import StereochemistryColumns
from bioetl.infrastructure.adapters import stereochemistry as rdkit_adapter
from bioetl.infrastructure.config.domain_config_resolver import (
    resolve_domain_pipeline_config,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.schemas.silver import (
    CHEMBL_MOLECULE_SCHEMA,
    PUBCHEM_COMPOUND_SCHEMA,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
    _project_records_for_gold_schema,
    gold_arrow_field_types,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from bioetl.infrastructure.schemas.silver_common_field_blocks import (
    stereochemistry_arrow_fields,
)
from bioetl.infrastructure.storage.stereochemistry_guard import (
    assert_stereochemistry_table_migrated,
)
from tests.helpers.deterministic_ids import deterministic_run_uuid_from_callsite

if TYPE_CHECKING:
    from bioetl.domain.types import BronzeRecord

pytestmark = pytest.mark.integration
_STAMP = datetime(2026, 12, 10, tzinfo=UTC)


def _snapshot(table: DeltaTable) -> pa.Table:
    return table.to_pyarrow_dataset().to_table(use_threads=False)


def _copy_historical_table(source: Path, destination: Path) -> None:
    resolved = source.resolve(strict=True)
    target = destination.resolve()
    assert not target.is_relative_to(resolved) and not resolved.is_relative_to(target)
    assert not any(
        item.is_symlink() or item.is_junction()
        for item in (resolved, *resolved.rglob("*"))
    )
    copytree(resolved, target)


def _rebuild_legacy_gold_types_on_copy(path: Path, contract: object) -> None:
    """Rehearse the existing Gold numeric recovery before the additive migration."""
    original = _snapshot(DeltaTable(path))
    expected = gold_arrow_field_types(contract)
    assert expected is not None
    compatible = original
    changed = []
    for field in expected:
        index = original.schema.get_field_index(field.name)
        if index < 0:
            continue
        column = original.column(index)
        if pa.types.is_integer(column.type) and pa.types.is_floating(field.type):
            promoted = column.cast(field.type, safe=True)
            assert promoted.cast(column.type, safe=True).equals(column)
            replacement = original.schema.field(index).with_type(field.type)
            compatible = compatible.set_column(index, replacement, promoted)
            changed.append(field.name)
    if changed:
        write_deltalake(path, compatible, mode="overwrite", schema_mode="overwrite")
        roundtrip = _snapshot(DeltaTable(path)).select(original.schema.names)
        for name in changed:
            assert (
                roundtrip[name]
                .cast(original[name].type, safe=True)
                .equals(original[name])
            )


def _migrate_table(path: Path) -> tuple[int, tuple[str, ...]]:
    table = DeltaTable(path)
    previous = table.version()
    columns = tuple(delta_schema_to_pyarrow(table.schema()).names)
    with pytest.raises(ValueError, match="Apply the stereochemistry v1 migration"):
        assert_stereochemistry_table_migrated(str(path))
    fields = [
        Field(
            field.name,
            "long" if field.name in STEREOCHEMISTRY_COUNT_COLUMNS else "string",
            nullable=True,
        )
        for field in stereochemistry_arrow_fields()
    ]
    table.alter.add_columns(fields)
    assert_stereochemistry_table_migrated(str(path))
    return previous, columns


def _assert_readers_and_restore(
    path: Path, legacy_version: int, legacy_columns: tuple[str, ...], molecule_id: str
) -> None:
    old = DeltaTable(path, version=legacy_version)
    current = DeltaTable(path)
    prior = _snapshot(old)
    newest = _snapshot(current)
    assert all(name not in prior.schema.names for name in STEREOCHEMISTRY_COLUMNS)
    assert set(STEREOCHEMISTRY_COLUMNS).issubset(newest.schema.names)
    legacy_reader = current.to_pyarrow_dataset().to_table(
        columns=list(legacy_columns), use_threads=False
    )
    assert legacy_reader.num_rows == prior.num_rows + 1
    reader = StereochemistryColumns.to_schema()
    reader.validate(prior.select(["molecule_id"]).to_pandas())
    reader.validate(newest.select(STEREOCHEMISTRY_COLUMNS).to_pandas())
    selected = newest.filter(pc.equal(newest["molecule_id"], molecule_id))
    assert selected.num_rows == 1
    assert selected["enantiomer_pairs"][0].as_py() == 0
    assert selected["chiral_isomers"][0].as_py() == 0
    assert selected["achiral_isomers"][0].as_py() == 1
    assert selected["stereochemistry_status"][0].as_py() == "achiral"
    unchanged = newest.filter(pc.not_equal(newest["molecule_id"], molecule_id))
    assert unchanged["enantiomer_pairs"].null_count == prior.num_rows

    # Restore the data from the versioned snapshot while retaining the additive layout.
    restored = pa.Table.from_arrays(
        [
            prior[field.name]
            if field.name in legacy_columns
            else pa.nulls(prior.num_rows, field.type)
            for field in newest.schema
        ],
        schema=newest.schema,
    )
    write_deltalake(path, restored, mode="overwrite")
    assert_stereochemistry_table_migrated(str(path))
    restored_snapshot = _snapshot(DeltaTable(path))
    assert restored_snapshot.num_rows == prior.num_rows
    assert restored_snapshot["enantiomer_pairs"].null_count == prior.num_rows
    assert (
        restored_snapshot.select(legacy_columns)
        .sort_by("molecule_id")
        .equals(prior.sort_by("molecule_id"))
    )


def _toolkit_for_migration_test(monkeypatch: pytest.MonkeyPatch) -> str:
    try:
        return str(import_module("rdkit.rdBase").rdkitVersion)
    except (ImportError, OSError):
        # The base CI verifies schema and persistence independently of the chemistry extra.
        def calculate(
            self: rdkit_adapter.RdkitStereochemistry,
            smiles: str | None,
            /,
            *,
            policy: StereoPolicy,
        ) -> EnantiomerCountResult:
            assert smiles == "CCO"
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
        return "fixture"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,entity", [("chembl", "molecule"), ("pubchem", "compound")]
)
async def test_compound_v1_delta_readers_writes_and_restore(
    tmp_path: Path,
    provider: str,
    entity: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = f"{provider}_{entity}"
    yaml = load_pipeline_config_from_root(name, configs_root=Path("configs"))
    domain = resolve_domain_pipeline_config(yaml, configs_root=Path("configs"))
    yaml = yaml.model_copy(
        update={
            "stereochemistry_output_schema": "v1",
            "sink": {
                **yaml.sink,
                "silver": yaml.sink["silver"].model_copy(
                    update={"on_schema_mismatch": "error"}
                ),
            },
        }
    )
    stereo = StereoExecutionConfig(
        StereoPolicy(enabled=True), _toolkit_for_migration_test(monkeypatch)
    )
    profile = resolve_stereochemistry_schema(
        yaml, RuntimeConfig(run_type=RunType.INCREMENTAL, stereochemistry=stereo)
    )
    assert profile is not None
    molecule_id = "CHEMBL9999999999" if provider == "chembl" else "9999999999"
    raw: BronzeRecord
    if provider == "chembl":
        transformer = MoleculeTransformer
        base_silver = CHEMBL_MOLECULE_SCHEMA
        base_gold = ChEMBLMoleculeGoldSchema.to_schema()
        raw = {
            "molecule_chembl_id": molecule_id,
            "molecule_type": "Small molecule",
            "molecule_structures": {"canonical_smiles": "CCO"},
        }
    else:
        transformer = PubChemCompoundTransformer
        base_silver = PUBCHEM_COMPOUND_SCHEMA
        base_gold = PubChemCompoundGoldSchema.to_schema()
        raw = {"cid": molecule_id, "canonical_smiles": "CCO", "isomeric_smiles": "CCO"}

    context = PipelineContext(
        run_id=deterministic_run_uuid_from_callsite(f"stereochemistry-{provider}"),
        run_type=RunType.INCREMENTAL,
        logger=NoOpLogger(),
        started_at=_STAMP,
    )
    calculate = TransformerBuilder(
        provider, name, lambda _: entity, stereochemistry=stereo
    ).build(
        transformer_class=transformer,
        yaml_config=yaml,
        domain_config=domain,
        pandera_silver_schema=profile.pandera_silver,
        tracer=None,
        metrics=None,
    )
    assert calculate is not None
    row = await calculate.transform(context, raw, index=0)
    assert row is not None
    assert row["enantiomer_pairs"] == 0
    gold = calculate.transform_for_gold(context, row)

    silver_path = tmp_path / "silver" / provider / entity
    gold_path = tmp_path / "gold" / provider / entity
    silver_writer = SilverWriter(base_path=tmp_path / "silver", logger=context.logger)
    gold_writer = GoldWriter(base_path=tmp_path / "gold", logger=context.logger)
    historical = os.environ.get("BIOETL_STEREOCHEMISTRY_REHEARSAL_SOURCE")
    for layer, path in (("silver", silver_path), ("gold", gold_path)):
        if historical:
            _copy_historical_table(Path(historical) / layer / provider / entity, path)
    if historical and provider == "chembl":
        _rebuild_legacy_gold_types_on_copy(gold_path, base_gold)

    if not historical:
        historical_id = molecule_id[:-1] + "8"
        legacy_row = {
            key: value
            for key, value in row.items()
            if key not in STEREOCHEMISTRY_COLUMNS
        }
        legacy_row["molecule_id"] = historical_id
        legacy_gold = calculate.transform_for_gold(context, legacy_row)
        silver_payload = pa.Table.from_pylist([legacy_row], schema=base_silver)
        write_deltalake(
            silver_path, silver_payload, partition_by=list(domain.table.partition_cols)
        )
        await gold_writer.write_gold(
            f"{provider}.{entity}",
            _project_records_for_gold_schema([legacy_gold], schema=base_gold),
            schema=base_gold,
            primary_keys=["molecule_id"],
            mode="scd2",
            scd_config=domain.scd_config,
            ingestion_ts=_STAMP,
        )

    before = {
        layer: _migrate_table(path)
        for layer, path in (("silver", silver_path), ("gold", gold_path))
    }
    # Use the chosen physical destinations' legacy Arrow layouts and retain their ordering.
    physical_silver = delta_schema_to_pyarrow(DeltaTable(silver_path).schema())
    projected = extend_stereochemistry_projection(domain)
    silver_records = project_stereochemistry_silver_records(
        [dict(row)], physical_silver, projected.data_schema
    )
    active_gold = profile.gold.to_schema()
    physical_gold = delta_schema_to_pyarrow(DeltaTable(gold_path).schema())
    active_gold = active_gold.select_columns(
        [field for field in physical_gold.names if field in active_gold.columns]
    )
    assert_stereochemistry_table_migrated(str(gold_path), gold_contract=active_gold)
    for _ in range(2):
        await silver_writer.write_silver(
            SilverWriteRequest(
                table_name=f"{provider}.{entity}",
                records=silver_records,
                primary_keys=["molecule_id"],
                schema=physical_silver,
                partition_cols=list(domain.table.partition_cols),
                on_schema_mismatch="error",
                ingestion_ts=_STAMP,
                run_id=context.run_id,
                run_type=context.run_type,
            )
        )
        await gold_writer.write_gold(
            f"{provider}.{entity}",
            _project_records_for_gold_schema([gold], schema=active_gold),
            schema=active_gold,
            primary_keys=["molecule_id"],
            mode="scd2",
            scd_config=domain.scd_config,
            ingestion_ts=_STAMP,
        )

    _assert_readers_and_restore(silver_path, *before["silver"], molecule_id)
    _assert_readers_and_restore(gold_path, *before["gold"], molecule_id)


def test_v1_guard_rejects_missing_and_incompatible_delta_tables(tmp_path: Path) -> None:
    path = tmp_path / "unmigrated"
    with pytest.raises(ValueError, match="Initialize the stereochemistry v1 table"):
        assert_stereochemistry_table_migrated(str(path))
    fields = list(stereochemistry_arrow_fields())
    fields[0] = fields[0].with_type(pa.string())
    write_deltalake(path, pa.Table.from_pylist([{}], schema=pa.schema(fields)))
    with pytest.raises(
        ValueError, match="missing or incompatible columns enantiomer_pairs"
    ):
        assert_stereochemistry_table_migrated(str(path))
