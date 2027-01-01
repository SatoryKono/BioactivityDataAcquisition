"""Синтетическая сверка Protein в Composite Target."""

from unittest.mock import MagicMock

import polars as pl
import pytest

from bioetl.application.composite.helpers.target_composite_lineage import (
    PROTEIN_FIELDS,
)
from bioetl.application.composite.merger_metrics_mixin import (
    log_target_protein_coverage,
)
from bioetl.application.composite.merger_post_join import finalize_post_join_context
from bioetl.domain.composite.config import DependencyConfig, MergeConfig
from bioetl.domain.composite.result import DependencyResult, DependencyStatus
from bioetl.domain.composite.strategy import ConflictResolution, MergeStrategy
from tests.unit.application.composite.merge_test_support import build_merge_service

pytestmark = pytest.mark.unit
MAPPING = "uniprot_idmapping"
PROTEIN = "uniprot_protein"


def _inputs() -> tuple[pl.DataFrame, dict[str, pl.DataFrame]]:
    mapping = pl.DataFrame(
        {
            "target_id": [f"CHEMBL{i}" for i in range(1, 8)],
            "mapping_status": ["found"] * 5 + ["not_found", "multiple"],
            "uniprot_accession": [
                "P00001",
                "P00002",
                "P00003",
                "P00004",
                "P00005",
                None,
                "P00001",
            ],
        }
    )
    proteins = pl.DataFrame(
        {
            "accession": ["P00001", "P00002", "P00003", "P00004"],
            **{name: [None] * 4 for name in PROTEIN_FIELDS},
            "publication_count": [0, None, None, None],
            "reviewed": [None, False, None, None],
            "keywords": [None, None, "[]", None],
        }
    )
    silver = (
        mapping.join(
            proteins, how="left", left_on="uniprot_accession", right_on="accession"
        )
        .rename(
            {
                "target_id": "chembl.target.target_id",
                "mapping_status": "uniprot.idmapping.mapping_status",
                "uniprot_accession": "uniprot.idmapping.uniprot_accession",
                **{name: f"uniprot.protein.{name}" for name in PROTEIN_FIELDS},
            }
        )
        .with_columns(pl.lit("foreign").alias("uniprot.idmapping.protein_name"))
    )
    return silver, {MAPPING: mapping, PROTEIN: proteins}


def _report(
    silver: pl.DataFrame,
    frames: dict[str, pl.DataFrame],
    status: DependencyStatus | None = DependencyStatus.SUCCESS,
):
    logger = MagicMock()
    results = {MAPPING: DependencyResult(MAPPING)}
    if status is not None:
        results[PROTEIN] = DependencyResult(PROTEIN, status)
    log_target_protein_coverage(logger, silver, "run", frames, results)
    groups = {
        call.kwargs["category"]: call.kwargs["target_ids"]
        for call in logger.debug.call_args_list
    }
    return logger.info.call_args.kwargs, groups


def test_partition_replay_and_provenance() -> None:
    silver, frames = _inputs()
    facts, groups = _report(silver, frames)
    assert groups == {
        "found_values": ("CHEMBL1", "CHEMBL2", "CHEMBL3"),
        "found_all_null": ("CHEMBL4",),
        "found_no_record": ("CHEMBL5",),
        "not_found": ("CHEMBL6",),
        "multiple": ("CHEMBL7",),
    }
    assert facts["state"] == "MEASURED"
    assert facts["numerator"] == 3 and facts["denominator"] == 5
    assert sum(facts["counts"].values()) == facts["scope_ids"] == 7
    assert facts["gold"] == "N/A" and facts["layer"] == "silver"
    assert set(facts["projection_sha256"]) == {PROTEIN, MAPPING, "composite_target"}
    assert facts["run_id"] == "run"
    assert _report(silver, frames) == (facts, groups)
    assert _report(
        silver.vstack(silver).reverse(),
        {name: df.vstack(df).reverse() for name, df in frames.items()},
    ) == (facts, groups)


@pytest.mark.parametrize(
    "status",
    [None, DependencyStatus.FAILED, DependencyStatus.SKIPPED, DependencyStatus.TIMEOUT],
)
def test_dependency_unknown(status: DependencyStatus | None) -> None:
    silver, frames = _inputs()
    facts, groups = _report(silver, frames, status)
    assert facts["state"] == "UNKNOWN"
    assert facts["numerator"] is facts["denominator"] is None
    assert len(groups["unknown"]) == facts["scope_ids"] == 7


def test_conflicting_sources_and_missing_inputs() -> None:
    silver, frames = _inputs()
    original, _ = _report(silver, frames)
    proteins = frames[PROTEIN]
    frames[PROTEIN] = proteins.vstack(
        proteins.head(1).with_columns(
            pl.lit(1, dtype=pl.Int64).alias("publication_count")
        )
    )
    facts, groups = _report(silver, frames)
    assert groups["unknown"] == ("CHEMBL1",)
    assert facts["projection_sha256"][PROTEIN] != original["projection_sha256"][PROTEIN]
    assert facts["numerator"] is None
    assert _report(silver, {MAPPING: frames[MAPPING]})[0]["counts"]["unknown"] == 7
    assert (
        _report(silver.select("chembl.target.target_id"), frames)[0]["state"]
        == "UNKNOWN"
    )
    assert _report(pl.DataFrame(), frames)[0]["scope_ids"] is None


@pytest.mark.parametrize("status", ["error", None, "unexpected"])
def test_mapping_failure(status: str | None) -> None:
    silver, frames = _inputs()
    frames[MAPPING] = frames[MAPPING].with_columns(
        pl.lit(status).alias("mapping_status")
    )
    facts, groups = _report(
        silver.with_columns(pl.lit(status).alias("uniprot.idmapping.mapping_status")),
        frames,
    )
    assert facts["state"] == "UNKNOWN"
    assert len(groups["error" if status == "error" else "unknown"]) == 7


@pytest.mark.asyncio
async def test_actual_dependency_joins_keep_execution_status() -> None:
    _, frames = _inputs()
    logger = MagicMock()
    service = build_merge_service(
        merge_config=MergeConfig(
            strategy=MergeStrategy.LEFT_OUTER,
            conflict_resolution=ConflictResolution.SEED_PRIORITY,
            output_silver_path="silver/composite/target",
            output_gold_path="gold/composite/target",
            exclude_fields=("uniprot.protein.accession",),
        ),
        logger=logger,
        storage=MagicMock(),
    )
    seed = frames[MAPPING].select(pl.col("target_id").alias("chembl.target.target_id"))
    joined = await service._apply_dependency_joins_if_needed(
        merged_df=seed,
        dependency_dfs=frames,
        seed_pipeline="chembl_target",
        dependencies=[
            DependencyConfig(MAPPING, ("target_id",)),
            DependencyConfig(
                PROTEIN,
                ("uniprot_accession",),
                key_source=MAPPING,
                filter_field="accession",
                key_filter="mapping_status = 'found'",
            ),
        ],
    )
    context = finalize_post_join_context(
        service,
        merged_df=joined,
        enrichers=[],
        enrichment_results={},
        effective_seed_pipeline="chembl_target",
        run_id="run",
        metadata_timestamp=None,
        sources_used=list(frames),
        dependency_results={name: DependencyResult(name) for name in frames},
        enricher_dfs={},
        dependency_dfs=frames,
    )
    assert context.merged_df["_enrichment_status"].unique().to_list() == [
        '{"uniprot_idmapping": "success", "uniprot_protein": "success"}'
    ]
    assert logger.info.call_args.args == ("target_protein_coverage",)
    assert logger.info.call_args.kwargs["numerator"] == 3, context.merged_df.columns


def test_unrelated_rows_and_absent_found_denominator() -> None:
    silver, frames = _inputs()
    subset = silver.tail(2)
    facts, groups = _report(subset, frames)
    assert facts["state"] == "N/A"
    assert facts["denominator"] == 0
    assert groups == {"not_found": ("CHEMBL6",), "multiple": ("CHEMBL7",)}
    assert _report(
        subset, {MAPPING: frames[MAPPING].tail(2), PROTEIN: frames[PROTEIN].head(1)}
    ) == (facts, groups)


def test_missing_and_disagreeing_evidence() -> None:
    silver, frames = _inputs()
    frames[MAPPING] = frames[MAPPING].slice(1)
    frames[PROTEIN] = frames[PROTEIN].with_columns(pl.lit(True).alias("reviewed"))
    facts, groups = _report(silver, frames)
    assert groups["unknown"] == ("CHEMBL1", "CHEMBL2", "CHEMBL3", "CHEMBL4")
    assert facts["state"] == "UNKNOWN"
    assert sum(facts["counts"].values()) == 7
    assert (
        _report(silver.with_columns(pl.lit("CHEMBL8").alias("target_id")), frames)[0][
            "scope_ids"
        ]
        is None
    )
