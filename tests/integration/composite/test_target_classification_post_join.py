"""Post-join target classification uses features that exist only after the join."""

from __future__ import annotations

import csv
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import polars as pl
from deltalake import DeltaTable
import pytest

from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)

from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.identifier_roles import MATCHING_POLICY_VERSION

from bioetl.application.composite.coalesce_policy import CoalescePolicyService
from bioetl.application.composite.conflict_resolver import ConflictResolverService
from bioetl.application.composite.helpers.merger_post_join_persist import (
    persist_and_build_result,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.composite.merger_post_join import (
    finalize_post_join_context,
)
from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    commit_joined_classification,
)
from bioetl.application.pipelines.chembl.target_protein_classification_summary import (
    agreed_chembl_release,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
)
from bioetl.domain.composite import MergeConfig
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    hierarchy_fields_are_equivalent,
)
from bioetl.domain.contracts.gold.composite import CompositeTargetGoldSchema
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)

from bioetl.domain.types.gold_contracts import GoldWriteCategory
from bioetl.domain.types.merged_transaction import MergedTransactionTargets
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter

pytestmark = pytest.mark.integration

_PROFILE = "a" * 64
_SOURCE_HASH = "b" * 64
_STARTED = datetime(2026, 11, 23, tzinfo=UTC)


class _Classifier:
    def __init__(self) -> None:
        self.seen: list[dict[str, object]] = []
        self.run_ids: list[str] = []
        self.profile_sha256 = _PROFILE
        self.snapshot_manifest_sha256 = "c" * 64
        self.snapshot_id = "snapshot"
        self.immutable_uri = "memory://snapshot"

    def classify_record(
        self,
        business_data: dict[str, object],
        *,
        input_row_id: str,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationResult:
        del run_started_at
        self.run_ids.append(run_id)
        self.seen.append(dict(business_data))
        ec = business_data.get("target_ec_numbers")
        local = "Enzyme" if isinstance(ec, str) and "3.4.21.5" in ec else None
        projection = dict.fromkeys(TARGET_CLASSIFICATION_FIELDS)
        projection["iuphar_match_status"] = "not_found"
        projection["local_class"] = local
        projection["effective_class"] = local
        projection["effective_source"] = "local" if local else None
        projection["decision_status"] = "resolved" if local else None
        projection["target_class_profile_sha256"] = self.profile_sha256
        projection["local_status"] = "resolved" if local else None
        return TargetClassificationResult(input_row_id, projection)


class _Evidence:
    def __init__(self) -> None:
        self.events: list[tuple[object, ...]] = []

    def begin_attempt(self, *, run_id: str, attempt_id: str) -> None:
        pass

    def prepare_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
        attempt_id: str,
    ) -> None:
        pass

    def seal_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        rows: tuple[tuple[str, str], ...],
        targets: MergedTransactionTargets,
    ) -> str:
        return "d" * 64

    def commit_attempt(self, *, run_id: str, attempt_id: str) -> None:
        pass

    def abandon_attempt(self, *, run_id: str, attempt_id: str) -> None:
        pass

    def recover_run(self, *, run_id: str, attempt_id: str) -> tuple[str, ...]:
        return ()

    def publish_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
    ) -> TargetClassificationArtifactReference:
        self.events.append(("publish", run_id, batch_id, result.input_row_id))
        return TargetClassificationArtifactReference("memory://row", "d" * 64)

    def finalize_run(
        self, *, run_id: str, expected_row_ids: tuple[str, ...]
    ) -> TargetClassificationArtifactReference:
        self.events.append(("finalize", run_id, expected_row_ids))
        return TargetClassificationArtifactReference("memory://run", "e" * 64)


def _stage(
    mode: str = "enrich",
    *,
    table_contract: str = "3.1.0",
    replay_capture: CompositeTargetReplayRecorder | None = None,
    target_ec_policy: str | None = None,
) -> tuple[CompositeTargetClassification, _Classifier, _Evidence]:
    classifier = _Classifier()
    evidence = _Evidence()
    session = TargetClassificationRunState(
        classifier=classifier,  # type: ignore[arg-type]
        evidence=evidence,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
        normalization_version="bioetl-iuphar-input-v1",
        rules_version="plan-v1-r8",
        classification_schema_version="3.1.0",
        matching_policy_version=MATCHING_POLICY_VERSION,
        occurrence_id_factory=lambda: "test-attempt",
    )
    return (
        CompositeTargetClassification(
            session,
            table_contract=table_contract,
            replay_capture=replay_capture,
            target_ec_policy=target_ec_policy,
        ),
        classifier,
        evidence,
    )


def _resolver() -> ConflictResolverService:
    config = MergeConfig(
        strategy="left_outer",
        conflict_resolution="seed_priority",
        output_silver_path="silver/composite/target",
        output_gold_path="gold/composite/target",
    )
    return ConflictResolverService(
        config,
        MagicMock(),
        CoalescePolicyService(MagicMock()),
    )


def _host(stage: CompositeTargetClassification) -> MagicMock:
    host = MagicMock()
    resolver = _resolver()
    host._config.output_silver_path = "silver/target"
    host._config.output_gold_path = "gold/target"
    host._storage.get_table_path.side_effect = lambda table, layer: (
        Path.cwd() / layer / table
    )
    host._target_classification_stage = stage
    host.target_post_join_classifier.side_effect = AssertionError(
        "duplicate classification"
    )
    host._logger = MagicMock()
    host._conflict_resolver.resolve_conflicts.side_effect = (
        lambda df, _enricher_dfs, enrichers, seed_pipeline=None: (
            resolver.resolve_conflicts(
                df=df,
                _enricher_dfs=_enricher_dfs,
                enrichers=enrichers,
                seed_pipeline=seed_pipeline,
            )
        )
    )
    host._order_service.order_columns.side_effect = lambda df: df
    host._run_cross_validation.side_effect = lambda **kwargs: (
        kwargs["merged_df"],
        None,
        [],
    )
    host._apply_field_mappings.side_effect = lambda df: df
    host._add_lineage.side_effect = lambda df, **kwargs: df
    host._drop_excluded_fields.side_effect = lambda df: df
    host._count_enriched_records.return_value = 1
    host._write_outputs = AsyncMock()
    host._build_merge_result.return_value = MagicMock(records_merged=1)
    return host


def _joined_frame() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "target_id": ["CHEMBL1"],
            "chembl.target.target_type": ["SINGLE PROTEIN"],
            "chembl.target.pref_name": ["Thrombin"],
            "chembl.target.taxonomy_id": ["9606"],
            "chembl.target.organism": ["Homo sapiens"],
            "chembl.target.effective_class": ["Receptor"],
            "chembl.target_protein_classification.target_protein_class_name_L1": [
                "Enzyme"
            ],
            "uniprot.idmapping.uniprot_accession": ["P00734"],
            "uniprot.protein.protein_ec_numbers": ['["3.4.21.5"]'],
            "uniprot.protein.keywords": ['[{"id":"KW-0645","name":"Hydrolase"}]'],
        }
    )


def _seed_frame() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "target_id": ["CHEMBL1"],
            "chembl.target.target_type": ["SINGLE PROTEIN"],
            "chembl.target.pref_name": ["Thrombin"],
            "chembl.target.taxonomy_id": ["9606"],
            "chembl.target.organism": ["Homo sapiens"],
            "chembl.target.effective_class": ["Receptor"],
        }
    )


def test_joined_feature_is_used_and_survives_seed_priority() -> None:
    stage, classifier, _evidence = _stage()
    before, before_classifier, _before_evidence = _stage()
    before.apply(
        _seed_frame(),
        run_id="run-before",
        started_at=_STARTED,
        dependency_frames=None,
    )
    assert "target_ec_numbers" not in before_classifier.seen[0]
    before_origins = {
        item["feature_id"]: item
        for item in before_classifier.seen[0]["feature_origins"]
    }
    assert before_origins["ec"]["present"] is False

    dependencies = {
        "uniprot_protein": pl.DataFrame(
            {
                "uniprot_accession": ["P00734"],
                "content_hash": [_SOURCE_HASH],
            }
        )
    }
    ctx = finalize_post_join_context(
        _host(stage),
        merged_df=_joined_frame(),
        enrichers=(),
        enrichment_results={},
        effective_seed_pipeline="chembl_target",
        run_id="run-1",
        metadata_timestamp=_STARTED,
        sources_used=["seed"],
        dependency_results=None,
        enricher_dfs={},
        dependency_dfs=dependencies,
        classification_started_at=_STARTED,
    )
    row = ctx.merged_df.to_dicts()[0]
    payload = classifier.seen[0]
    assert payload["target_ec_numbers"] == '["3.4.21.5"]'
    assert "predicted_l1" not in payload
    assert "chembl.target.effective_class" not in payload
    assert payload["controlled_keyword_ids"] == ["KW-0645"]
    assert payload["hierarchy_field_mapping"][0]["equivalent_by_name"] is False
    origins = {item["feature_id"]: item for item in payload["feature_origins"]}
    assert origins["ec"]["present"] is True
    assert origins["ec"]["source_content_hash"] == _SOURCE_HASH
    assert "P00734" in (project_target_fields(payload, "9606")["uniprot"] or "")
    assert row["effective_class"] == "Enzyme"
    assert row["target_classification_owner"] == COMPOSITE_CLASSIFICATION_OWNER
    assert row["target_classification_completeness"] == "full"
    assert row["content_hash"]


def test_missing_optional_dependencies_stay_limited() -> None:
    stage, classifier, _evidence = _stage()
    result = stage.apply(
        _seed_frame(),
        run_id="run-limited",
        started_at=_STARTED,
    )
    row = result.to_dicts()[0]
    assert row["target_classification_completeness"] == "limited"
    assert "ec" in row["target_classification_absent_features"]
    assert "target_ec_numbers" not in classifier.seen[0]
    assert "controlled_keyword_ids" not in classifier.seen[0]
    assert "protein_hierarchy" not in classifier.seen[0]


def test_uncontrolled_keyword_text_is_not_passed() -> None:
    stage, classifier, _evidence = _stage()
    frame = _seed_frame().with_columns(
        pl.lit('[{"name":"kinase"}]').alias("uniprot.protein.keywords")
    )
    result = stage.apply(frame, run_id="run-keywords", started_at=_STARTED)
    assert "controlled_keyword_ids" not in classifier.seen[0]
    origins = {
        item["feature_id"]: item for item in classifier.seen[0]["feature_origins"]
    }
    assert origins["keywords"]["status"] == "uncontrolled_ignored"
    assert "ec" in result["target_classification_absent_features"][0]


def test_repeat_run_is_deterministic() -> None:
    first, _classifier, _evidence = _stage()
    second, _other, _other_evidence = _stage()
    kwargs = {
        "run_id": "run-repeat",
        "started_at": _STARTED,
        "dependency_frames": None,
    }
    left = first.apply(_joined_frame(), **kwargs).sort("target_id")
    right = second.apply(_joined_frame(), **kwargs).sort("target_id")
    assert left.to_dicts() == right.to_dicts()


@pytest.mark.asyncio
async def test_v37_composite_rechecks_destination_under_the_pair_lock(
    tmp_path: Path,
) -> None:
    from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
        _bind_target_destination_guard,
    )

    legacy_stage, _, evidence = _stage()
    stage = CompositeTargetClassification(
        legacy_stage._session, table_contract="3.7.0", gold_contract_version="1.7.0"
    )
    host = _host(stage)
    config = SimpleNamespace(gold_contract_version="1.7.0", merge=host._config)
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    targets = MergedTransactionTargets(
        silver_table="target",
        gold_table="target",
        silver_uri=str(silver),
        gold_uri=str(gold),
    )
    host._storage.merged_transaction_targets.return_value = targets
    _bind_target_destination_guard(config, host._storage, stage)

    @asynccontextmanager
    async def lock_pair(silver_name: str, gold_name: str):
        assert (silver_name, gold_name) == ("target", "target")
        gold.mkdir()
        (gold / "unexpected").touch()
        yield

    host._storage.merged_write_pair_lock.side_effect = lock_pair
    with pytest.raises(ValueError, match="unrecognised target directory"):
        await persist_and_build_result(
            host,
            merged_df=_joined_frame(),
            enrichers=(),
            records_merged=1,
            records_from_seed=1,
            records_enriched=1,
            sources_used=["seed"],
            cv_stats=None,
            quarantine_payloads=[],
            metadata_timestamp=_STARTED,
            run_id="v37-destination-changed",
            started_at=_STARTED,
            started_monotonic=1.0,
        )
    assert host._storage.merged_transaction_targets.call_count == 2
    host._write_outputs.assert_not_awaited()
    assert evidence.events == []


@pytest.mark.asyncio
async def test_persistence_failure_does_not_publish_completion() -> None:
    capture = CompositeTargetReplayRecorder(max_rows=1)
    stage, _classifier, evidence = _stage(replay_capture=capture)
    host = _host(stage)
    host._write_outputs.side_effect = RuntimeError("disk full")
    frame = stage.apply(_joined_frame(), run_id="run-fail", started_at=_STARTED)
    frame = stage.refresh_content_hash(stage.seal_decision(frame))
    with pytest.raises(ValueError, match="capture is incomplete"):
        capture.snapshot()
    with pytest.raises(RuntimeError, match="disk full"):
        await persist_and_build_result(
            host,
            merged_df=frame,
            enrichers=(),
            records_merged=1,
            records_from_seed=1,
            records_enriched=1,
            sources_used=["seed"],
            cv_stats=None,
            quarantine_payloads=[],
            metadata_timestamp=_STARTED,
            run_id="run-fail",
            started_at=_STARTED,
            started_monotonic=1.0,
        )
    assert evidence.events == []
    with pytest.raises(ValueError, match="capture is incomplete"):
        capture.snapshot()
    with pytest.raises(ValueError, match="capture is single-use"):
        stage.apply(_joined_frame(), run_id="retry", started_at=_STARTED)


def test_replay_capture_requires_an_explicit_row_bound() -> None:
    with pytest.raises(ValueError, match="positive row limit"):
        CompositeTargetReplayRecorder(max_rows=0)
    capture = CompositeTargetReplayRecorder(max_rows=1)
    stage, _classifier, _evidence = _stage(replay_capture=capture)
    rows = pl.concat([_joined_frame(), _joined_frame()])
    with pytest.raises(ValueError, match="exceeds its row limit"):
        stage.apply(rows, run_id="oversize", started_at=_STARTED)
    with pytest.raises(ValueError, match="capture is incomplete"):
        capture.snapshot()


@pytest.mark.asyncio
async def test_successful_write_publishes_then_finalizes() -> None:
    stage, _classifier, evidence = _stage()
    host = _host(stage)
    frame = stage.apply(_joined_frame(), run_id="run-ok", started_at=_STARTED)
    await persist_and_build_result(
        host,
        merged_df=frame,
        enrichers=(),
        records_merged=1,
        records_from_seed=1,
        records_enriched=1,
        sources_used=["seed"],
        cv_stats=None,
        quarantine_payloads=[],
        metadata_timestamp=_STARTED,
        run_id="run-ok",
        started_at=_STARTED,
        started_monotonic=1.0,
    )
    assert [event[0] for event in evidence.events] == ["publish", "finalize"]
    occurrence = "run-ok.composite-target-classification"
    assert evidence.events[0][1] == occurrence
    assert evidence.events[1][1] == occurrence
    assert _classifier.run_ids == [occurrence]
    assert evidence.events[1][2] == ("composite.target:CHEMBL1",)


def test_shadow_mode_keeps_seed_class_columns() -> None:
    stage, classifier, _evidence = _stage("shadow")
    frame = _joined_frame()
    result = stage.apply(frame, run_id="run-shadow", started_at=_STARTED)
    assert "effective_class" not in result.columns
    assert result["chembl.target.effective_class"][0] == "Receptor"
    assert result["target_classification_owner"][0] == COMPOSITE_CLASSIFICATION_OWNER
    assert classifier.run_ids == ["run-shadow.composite-target-classification"]


def test_invalid_keyword_json_is_not_invented() -> None:
    stage, classifier, _evidence = _stage()
    frame = _seed_frame().with_columns(
        pl.lit("[not-json").alias("uniprot.protein.keywords")
    )
    result = stage.apply(frame, run_id="run-bad-json", started_at=_STARTED)
    origins = {
        item["feature_id"]: item for item in classifier.seen[0]["feature_origins"]
    }
    assert origins["keywords"]["status"] == "uncontrolled_ignored"
    assert "controlled_keyword_ids" not in classifier.seen[0]
    assert result["target_classification_completeness"][0] == "limited"


def test_historical_l1_is_not_the_modern_chembl_field() -> None:
    assert (
        hierarchy_fields_are_equivalent(
            "L1",
            "chembl.target_protein_classification.target_protein_class_name_L1",
            chembl_release="ChEMBL_36",
        )
        is False
    )
    assert agreed_chembl_release(["ChEMBL_36", "ChEMBL_36"]) == (
        "ChEMBL_36",
        "unique",
    )
    assert agreed_chembl_release(["ChEMBL_35", "ChEMBL_36"]) == (None, "conflict")
    assert agreed_chembl_release([None, 36]) == (None, "unbound")


def test_null_classification_fields_are_not_restored_from_seed() -> None:
    stage, _classifier, _evidence = _stage()
    frame = _seed_frame().with_columns(
        pl.lit("123").alias("chembl.target.iuphar_target_id"),
        pl.lit("Receptor").alias("chembl.target.local_class"),
        pl.lit("matched").alias("chembl.target.iuphar_match_status"),
    )
    ctx = finalize_post_join_context(
        _host(stage),
        merged_df=frame,
        enrichers=(),
        enrichment_results={},
        effective_seed_pipeline="chembl_target",
        run_id="run-null",
        metadata_timestamp=_STARTED,
        sources_used=["seed"],
        dependency_results=None,
        enricher_dfs={},
    )
    row = ctx.merged_df.to_dicts()[0]
    assert row["iuphar_target_id"] is None
    assert row["local_class"] is None
    assert row["iuphar_match_status"] == "not_found"
    assert row["target_classification_owner"] == COMPOSITE_CLASSIFICATION_OWNER


def test_cross_validation_null_is_seen_before_classification() -> None:
    stage, classifier, _evidence = _stage()
    host = _host(stage)
    host._run_cross_validation.side_effect = lambda **kwargs: (
        kwargs["merged_df"].with_columns(
            pl.lit(None, dtype=pl.String).alias("uniprot.protein.protein_ec_numbers")
        ),
        None,
        [],
    )
    dependencies = {
        "uniprot_protein": pl.DataFrame(
            {
                "uniprot_accession": ["P00734"],
                "content_hash": [_SOURCE_HASH],
                "protein_ec_numbers": ['["3.4.21.5"]'],
            }
        )
    }
    ctx = finalize_post_join_context(
        host,
        merged_df=_joined_frame(),
        enrichers=(),
        enrichment_results={},
        effective_seed_pipeline="chembl_target",
        run_id="run-nullified",
        metadata_timestamp=_STARTED,
        sources_used=["seed"],
        dependency_results=None,
        enricher_dfs={},
        dependency_dfs=dependencies,
    )
    assert "target_ec_numbers" not in classifier.seen[0]
    assert ctx.merged_df["effective_class"][0] is None


def test_historical_replay_binding_skips_live_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bioetl.application.services.target_runtime.scope import (
        bind_target_classification_dependency,
        reset_target_classification_dependency,
    )
    from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
        build_composite_target_classification_stage,
    )

    def fail(name: str) -> None:
        raise AssertionError(name)

    monkeypatch.setattr(
        "bioetl.composition.bootstrap.assembly.target_classification_runtime.load_pipeline_config",
        fail,
    )
    # Unpinned historical replay fails closed without touching live config
    token = bind_target_classification_dependency({"replay_mode": "historical"})
    try:
        with pytest.raises(ValueError, match="requires a pinned target_config"):
            build_composite_target_classification_stage(
                SimpleNamespace(name="composite_target")
            )
    finally:
        reset_target_classification_dependency(token)

    # Pinned legacy 1.1.0 + mode=off skips live profile and returns None
    pinned_off = {
        "pipeline_name": "chembl_target",
        "provider": "chembl",
        "entity_type": "target",
        "business_primary_keys": ["target_id"],
        "silver_table": "chembl.target",
        "target_classification": {"mode": "off", "table_contract": "3.0.0"},
    }
    token = bind_target_classification_dependency(
        {"replay_mode": "historical", "target_config": pinned_off}
    )
    try:
        assert (
            build_composite_target_classification_stage(
                SimpleNamespace(name="composite_target", gold_contract_version="1.1.0")
            )
            is None
        )
    finally:
        reset_target_classification_dependency(token)


def test_gold_projection_keeps_unknown_columns_fail_closed() -> None:
    frame = pl.DataFrame(
        {
            "chembl.target.target_id": ["CHEMBL1"],
            **{column: ["value"] for column in TARGET_CLASSIFICATION_FIELDS},
            "target_class_profile_sha256": [_PROFILE],
            "target_classification_owner": [COMPOSITE_CLASSIFICATION_OWNER],
            "other": ["keep"],
        }
    )

    schema = CompositeTargetGoldSchema.to_schema()
    projected = project_gold_classification_frame(frame, CompositeTargetGoldSchema)

    assert "target_classification_owner" not in projected.columns
    assert projected["target_id"][0] == "CHEMBL1"
    assert projected.select(TARGET_CLASSIFICATION_FIELDS).equals(
        frame.select(TARGET_CLASSIFICATION_FIELDS)
    )
    assert all(
        schema.columns[column].nullable and not schema.columns[column].required
        for column in TARGET_CLASSIFICATION_FIELDS
    )
    assert schema.strict
    assert projected["other"][0] == "keep"


@pytest.mark.asyncio
@pytest.mark.parametrize("classified", [False, True])
async def test_composite_gold_persists_target_and_nullable_classification(
    tmp_path: Path, classified: bool
) -> None:
    classification = (
        dict.fromkeys(TARGET_CLASSIFICATION_FIELDS, "value") if classified else {}
    )
    if classified:
        classification["target_class_profile_sha256"] = _PROFILE
    row = {
        "entity_id": "chembl:CHEMBL1",
        "chembl.target.target_id": "CHEMBL1",
        "_source_providers": '["chembl"]',
        "_enrichment_status": "complete",
        **classification,
    }
    schema = CompositeTargetGoldSchema.to_schema()
    projected = project_gold_classification_frame(pl.DataFrame([row]), schema)
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())

    receipt = await writer.write_gold_merged(
        "composite/target", projected.to_dicts(), schema=schema
    )

    assert receipt.category == GoldWriteCategory.COMPLETE
    assert receipt.contract_version == "1.1.0"
    persisted = (
        DeltaTable(str(tmp_path / "composite/target")).to_pyarrow_table().to_pylist()
    )
    assert len(persisted) == 1
    assert persisted[0]["target_id"] == "CHEMBL1"
    assert {field: persisted[0][field] for field in TARGET_CLASSIFICATION_FIELDS} == {
        field: classification.get(field) for field in TARGET_CLASSIFICATION_FIELDS
    }


@pytest.mark.asyncio
async def test_v120_gold_projection_and_delta_write(tmp_path: Path) -> None:
    from bioetl.domain.composite.enriched_target_features import (
        COMPOSITE_CLASSIFICATION_V12_FIELDS,
    )
    from bioetl.domain.contracts.gold import CompositeTargetGoldSchemaV120

    classification = dict.fromkeys(COMPOSITE_CLASSIFICATION_V12_FIELDS)
    classification.update(
        iuphar_target_id="1",
        iuphar_match_status="matched",
        iuphar_family_name="Family",
        iuphar_family_id="0320",
        iuphar_type_name="Type",
        iuphar_type_index="1-02",
    )
    frame = pl.DataFrame(
        [
            {
                "entity_id": "chembl:CHEMBL1",
                "chembl.target.target_id": "CHEMBL1",
                "_source_providers": '["chembl"]',
                "_enrichment_status": "complete",
                **dict.fromkeys(TARGET_CLASSIFICATION_DETAIL_FIELDS, "detail"),
                **classification,
            }
        ]
    )
    schema = CompositeTargetGoldSchemaV120.to_schema()
    projected = project_gold_classification_frame(frame, schema)
    assert not set(TARGET_CLASSIFICATION_DETAIL_FIELDS) & set(projected.columns)
    receipt = await GoldWriter(
        base_path=tmp_path, logger=NoOpLogger()
    ).write_gold_merged("composite/target", projected.to_dicts(), schema=schema)
    assert receipt.category == GoldWriteCategory.COMPLETE
    assert receipt.contract_version == "1.2.0"
    persisted = (
        DeltaTable(str(tmp_path / "composite/target")).to_pyarrow_table().to_pylist()
    )
    assert len(persisted) == 1
    assert {field: persisted[0][field] for field in classification} == classification
    assert not set(TARGET_CLASSIFICATION_DETAIL_FIELDS) & persisted[0].keys()


@pytest.mark.asyncio
async def test_v130_official_family_paths_survive_gold_export(tmp_path: Path) -> None:
    from bioetl.domain.normalization.target_classification_values import (
        canonical_family_paths,
    )
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        load_profile,
    )
    from bioetl.infrastructure.config._composite_gold_schema_registry import (
        resolve_composite_target_gold_schema,
    )
    from bioetl.infrastructure.export.export_writer_adapter import (
        ExportWriterAdapter,
        restore_xlsx_table,
    )

    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    contract = "3.2.0"
    session = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(profile, table_contract=contract),
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "family-path-test",
    )
    rows = pl.DataFrame(
        {
            "entity_id": ["chembl:CHEMBL1", "chembl:CHEMBL2", "chembl:CHEMBL3"],
            "chembl.target.target_id": ["CHEMBL1", "CHEMBL2", "CHEMBL3"],
            "chembl.target.target_type": ["SINGLE PROTEIN"] * 3,
            "chembl.target.pref_name": ["SLC9A1", "SLC9A2", "Exchanger"],
            "chembl.target.taxonomy_id": ["9606"] * 3,
            "uniprot.idmapping.uniprot_accession": ["P19634", "Q9UBY0", None],
            "_source_providers": ['["chembl"]'] * 3,
            "_enrichment_status": ["complete"] * 3,
            "content_hash": [_SOURCE_HASH] * 3,
        }
    )
    stage = CompositeTargetClassification(
        session, table_contract=contract, gold_contract_version="1.3.0"
    )
    classified = stage.apply(rows, run_id="family-paths", started_at=_STARTED)
    sealed = stage.refresh_content_hash(stage.seal_decision(classified))
    schema = resolve_composite_target_gold_schema("1.3.0").to_schema()
    projected = project_gold_classification_frame(sealed, schema)
    expected = [{"family_id": "181", "root_to_leaf": ["691", "863", "181"]}]
    field = "iuphar_family_paths"

    assert projected["iuphar_target_id"].to_list() == ["948", "949", None]
    assert projected["iuphar_family_id"].null_count() == 3
    assert all(
        field
        not in project_gold_classification_frame(
            sealed, resolve_composite_target_gold_schema(version)
        ).columns
        for version in ("1.1.0", "1.2.0")
    )
    assert projected["content_hash"].to_list() == sealed["content_hash"].to_list()
    assert json.loads(projected[field][0]) == expected
    assert json.loads(projected[field][1]) == expected
    assert projected[field][2] == "[]"

    multiple = canonical_family_paths(
        (("0181", ("9", "0181")), ("0181", ("02", "0181")), ("0181", ("9", "0181")))
    )
    assert json.loads(multiple) == [
        {"family_id": "0181", "root_to_leaf": ["02", "0181"]},
        {"family_id": "0181", "root_to_leaf": ["9", "0181"]},
    ]
    candidate = projected.to_dicts()
    for target, value in (("CHEMBL4", None), ("CHEMBL5", multiple)):
        candidate.append(
            {
                **candidate[2],
                "target_id": target,
                "entity_id": f"chembl:{target}",
                field: value,
            }
        )
    save = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    receipt = await save.write_gold_merged("composite/target", candidate, schema=schema)
    assert receipt.category == GoldWriteCategory.COMPLETE
    assert receipt.contract_version == "1.3.0"
    table = DeltaTable(str(tmp_path / "composite/target")).to_pyarrow_table()
    expected_rows = {
        "CHEMBL1": expected,
        "CHEMBL2": expected,
        "CHEMBL3": [],
        "CHEMBL4": None,
        "CHEMBL5": json.loads(multiple),
    }

    def paths(records, *, null_encoding=None):
        return {
            row["target_id"]: None
            if row[field] == null_encoding
            else json.loads(row[field])
            for row in records
        }

    assert paths(table.to_pylist()) == expected_rows
    writer = ExportWriterAdapter()
    for fmt, delimiter in (("xlsx", None), ("tsv", "\t"), ("csv", ",")):
        export = writer.write_export(
            table=table,
            table_name="composite.target",
            layer="gold",
            fmt=fmt,
            output_dir=str(tmp_path / "exports"),
        )
        if delimiter is None:
            assert paths(restore_xlsx_table(export).to_pylist()) == expected_rows
        else:
            with Path(export).open(encoding="utf-8", newline="") as handle:
                assert (
                    paths(csv.DictReader(handle, delimiter=delimiter), null_encoding="")
                    == expected_rows
                )


@pytest.mark.parametrize("empty_ec", [[], "[]", '["  ", "unknown"]'])
def test_ec_fallback_uses_seed_provenance_and_keeps_synonyms(empty_ec: object) -> None:
    seed_hash, protein_hash = "a" * 64, "b" * 64
    bundle = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "uniprot_accession": "P00734",
            "uniprot.protein.protein_ec_numbers": empty_ec,
            "chembl.target.target_ec_numbers": ["3.4.21.5"],
            "chembl.target.target_protein_synonyms": "Protein alias",
            "chembl.target.target_gene_synonyms": "Gene alias",
        },
        {
            ("chembl_target", "CHEMBL1"): seed_hash,
            ("uniprot_protein", "P00734"): protein_hash,
        },
    )
    business = bundle["business"]
    assert (
        project_target_fields(business, None)["synonyms"] == "Protein alias|Gene alias"
    )
    assert project_target_fields(business, None)["ec"] == "3.4.21.5"
    ec = next(
        origin for origin in business["feature_origins"] if origin["feature_id"] == "ec"
    )
    assert ec["qualified_column"] == "chembl.target.target_ec_numbers"
    assert ec["source_pipeline"] == "chembl_target"
    assert ec["source_content_hash"] == seed_hash


@pytest.mark.parametrize(
    "xref_column",
    ["target_xref_uniprot_ids", "chembl.target.target_xref_uniprot_ids"],
)
def test_seed_auxiliary_xrefs_remain_diagnostic_after_join(xref_column: str) -> None:
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import RawTargetRow, RunProvenance
    from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch

    bundle = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "chembl.target.component_accessions": ["P11111"],
            xref_column: ["P11111", "Q88888"],
        },
        {},
    )
    fields = project_target_fields(bundle["business"], "9606")
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P11111",), None, None, "9606", (), ()),
            CatalogTarget("2", ("Q88888",), None, None, "9606", (), ()),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    result = (
        classify_batch(
            (RawTargetRow("joined", fields, "protein"),),
            snapshot=snapshot,
            provenance=RunProvenance("fixture", "base", "rules", "schema", "t", "t"),
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "auxiliary_uniprot_divergence" in {
        entry.code for entry in result.diagnostics
    }
    assert fields["uniprot_equivalent"] == "P11111"
    assert fields["uniprot"] == "P11111"


@pytest.mark.parametrize(
    "column", ["target_xref_hgnc_ids", "chembl.target.target_xref_hgnc_ids"]
)
def test_seed_hgnc_remains_an_identity_anchor_after_join(column: str) -> None:
    from iuphar_target_class.identifier_roles import ANCHOR_PRIORITY_POLICY_VERSION
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import RawTargetRow, RunProvenance
    from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch

    bundle = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "chembl.target.taxonomy_id": "9606",
            column: "HGNC:101",
        },
        {},
    )
    fields = project_target_fields(bundle["business"], "9606")
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("1", (), None, None, "9606", (), (), hgnc_ids=("101",)),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    provenance = RunProvenance(
        "fixture",
        "base",
        "rules",
        "schema",
        "t",
        "t",
        matching_policy_version=ANCHOR_PRIORITY_POLICY_VERSION,
    )
    row = classify_batch(
        (RawTargetRow("joined", fields, "protein"),),
        snapshot=snapshot,
        provenance=provenance,
        run_id="fixture",
    ).rows[0]
    assert row.result.match_status == "matched"
    assert row.result.matched_target_id == "1"
    assert row.match_methods == ("hgnc",)


def test_hierarchy_origins_use_level_columns_and_all_relation_hashes() -> None:
    pipeline = "chembl_target_protein_classification"
    frame = pl.DataFrame(
        {"target_id": ["CHEMBL1", "CHEMBL1"], "content_hash": ["a" * 64, "b" * 64]}
    )
    hashes = source_hashes({pipeline: frame})
    assert hashes == source_hashes({pipeline: frame.reverse()})
    assert hashes[(pipeline, "CHEMBL1")] not in ("a" * 64, "b" * 64)
    prefix = "chembl.target_protein_classification.target_protein_class_"
    columns = {prefix + "id_L2": "21", prefix + "desc_L2": "Class label"}
    business = feature_bundle({"target_id": "CHEMBL1", **columns}, hashes)["business"]
    hierarchy = [
        origin
        for origin in business["feature_origins"]
        if origin["feature_id"] == "protein_hierarchy"
    ]
    assert {origin["qualified_column"] for origin in hierarchy} == set(columns)
    assert {origin["source_content_hash"] for origin in hierarchy} == {
        hashes[(pipeline, "CHEMBL1")]
    }


def test_enrich_v32_seals_detail_values_and_nulls() -> None:
    stage, _classifier, _evidence = _stage(table_contract="3.2.0")
    result = stage.apply(_joined_frame(), run_id="run-v32", started_at=_STARTED)
    coalesced = result.with_columns(
        pl.lit("seed-status").alias("local_status"),
        pl.lit('["seed-rule"]').alias("local_rule_ids"),
    )
    sealed = stage.seal_decision(coalesced).row(0, named=True)
    assert sealed["local_status"] == "resolved"
    assert sealed["local_rule_ids"] is None


def test_enrich_v33_seals_new_fields_and_legacy_gold_hides_them() -> None:
    stage, _classifier, _evidence = _stage(table_contract="3.3.0")
    result = stage.apply(_joined_frame(), run_id="run-v33", started_at=_STARTED)
    coalesced = result.with_columns(
        *(pl.lit("stale").alias(field) for field in TARGET_CLASSIFICATION_V33_FIELDS)
    )
    sealed = stage.seal_decision(coalesced)
    assert all(sealed[field][0] is None for field in TARGET_CLASSIFICATION_V33_FIELDS)
    projected = project_gold_classification_frame(sealed, CompositeTargetGoldSchema)
    assert not set(TARGET_CLASSIFICATION_V33_FIELDS).intersection(projected.columns)


def test_v33_seals_scalars_and_hashes_deterministically() -> None:
    stage, _classifier, _evidence = _stage(table_contract="3.3.0")
    frame = stage.apply(_joined_frame(), run_id="run-v33", started_at=_STARTED)
    frame = frame.with_columns(
        pl.lit("stale").alias("iuphar_family_name"),
        pl.lit("stale").alias("iuphar_family_id"),
        pl.lit("original").alias("content_hash"),
    )
    sealed = stage.seal_decision(frame)
    assert sealed["iuphar_family_name"][0] is None
    assert sealed["iuphar_family_id"][0] is None
    once = stage.refresh_content_hash(sealed)
    twice = stage.refresh_content_hash(sealed)
    assert once["content_hash"].to_list() == twice["content_hash"].to_list()


def test_classified_hash_survives_physical_replay_and_tracks_business_values(
    tmp_path,
) -> None:
    stage, _classifier, _evidence = _stage(table_contract="3.3.0")
    source = _joined_frame().with_columns(pl.lit("a" * 64).alias("content_hash"))
    frame = stage.apply(source, run_id="run-v33", started_at=_STARTED)
    frame = stage.refresh_content_hash(stage.seal_decision(frame))
    path = tmp_path / "classified.parquet"
    frame.write_parquet(path)
    replay = pl.read_parquet(path)
    digest = frame["content_hash"][0]
    assert stage.refresh_content_hash(replay)["content_hash"][0] == digest
    projected = project_gold_classification_frame(replay, CompositeTargetGoldSchema)
    assert "_target_classification_source_hash" not in projected.columns
    with pytest.raises(ValueError, match="lacks source hash provenance"):
        stage.refresh_content_hash(replay.drop("_target_classification_source_hash"))
    other_stage, _, _ = _stage(table_contract="3.3.0")
    other_source = source.with_columns(pl.lit("b" * 64).alias("content_hash"))
    other = other_stage.apply(other_source, run_id="run-v33", started_at=_STARTED)
    other = other_stage.refresh_content_hash(other_stage.seal_decision(other))
    assert other["content_hash"][0] != digest
    for column, value in (
        ("chembl.target.pref_name", "Changed"),
        ("effective_class", "Changed"),
    ):
        changed = replay.with_columns(pl.lit(value).alias(column))
        assert stage.refresh_content_hash(changed)["content_hash"][0] != digest
    legacy = replay.with_columns(
        pl.lit("legacy").alias("target_classification_owner"),
        pl.lit("legacy-hash").alias("content_hash"),
    )
    assert stage.refresh_content_hash(legacy)["content_hash"][0] == "legacy-hash"


@pytest.mark.asyncio
async def test_captured_seed_digest_is_preserved_through_delta_and_gold_projection(
    tmp_path: Path,
) -> None:
    from deltalake import write_deltalake

    from bioetl.domain.contracts.gold import CompositeTargetGoldSchemaV120
    from bioetl.infrastructure.storage.composite_replay_inputs import (
        CompositeInputCapture,
        CompositeReplayInputReader,
    )

    table_name = "silver/chembl/target"
    digests = []
    for source_hash in ("a" * 64, "b" * 64):
        seed = _joined_frame().with_columns(pl.lit(source_hash).alias("content_hash"))
        live = AsyncMock()
        live.read_table.return_value = seed.to_arrow()
        root = tmp_path / source_hash[0]
        capture = CompositeInputCapture(root / "captured", live)
        await capture.read_table(table_name)
        envelope = capture.seal(required_tables=frozenset({table_name}))
        replay = CompositeReplayInputReader(root / "captured", envelope_sha256=envelope)
        replayed_seed = pl.from_arrow(await replay.read_table(table_name))
        stage, _, _ = _stage(table_contract="3.3.0")
        classified = stage.apply(replayed_seed, run_id="run-v33", started_at=_STARTED)
        classified = stage.refresh_content_hash(stage.seal_decision(classified))
        write_deltalake(root / "classified", classified.to_arrow())
        restored = pl.from_arrow(DeltaTable(root / "classified").to_pyarrow_table())
        digest = restored["content_hash"][0]
        assert stage.refresh_content_hash(restored)["content_hash"][0] == digest
        replay_stage, _, _ = _stage(table_contract="3.3.0")
        rerun = replay_stage.apply(replayed_seed, run_id="run-v33", started_at=_STARTED)
        rerun = replay_stage.refresh_content_hash(replay_stage.seal_decision(rerun))
        assert rerun["content_hash"][0] == digest
        for schema in (CompositeTargetGoldSchema, CompositeTargetGoldSchemaV120):
            projected = project_gold_classification_frame(restored, schema)
            assert projected["content_hash"][0] == digest
            assert "_target_classification_source_hash" not in projected.columns
        digests.append(digest)
    assert digests[0] != digests[1]


def test_scoped_gene_input_is_versioned_for_legacy_replay() -> None:
    frame = _joined_frame().with_columns(
        pl.lit("GENE1").alias("uniprot.protein.gene_primary"),
        pl.lit(9606).alias("uniprot.protein.taxonomy_id"),
    )
    legacy, legacy_classifier, _ = _stage()
    legacy.apply(frame, run_id="legacy", started_at=_STARTED)
    assert "scoped_identifiers" not in legacy_classifier.seen[0]
    extended, extended_classifier, _ = _stage(table_contract="3.3.0")
    extended._session.classification_schema_version = "3.3.0"
    extended.apply(frame, run_id="extended", started_at=_STARTED)
    assert extended_classifier.seen[0]["scoped_identifiers"][0]["raw_token"] == "GENE1"


def test_unknown_classification_contract_fails_before_classification() -> None:
    stage, _classifier, _evidence = _stage()
    with pytest.raises(ValueError, match="unknown target classification contract"):
        CompositeTargetClassification(stage._session, table_contract="9.9.9")


@pytest.mark.asyncio
async def test_evidence_publication_failure_keeps_failed_and_pending_rows(
    tmp_path: Path,
) -> None:
    stage, _classifier, evidence = _stage()
    frame = pl.DataFrame({"target_id": ["CHEMBL1", "CHEMBL2", "CHEMBL3"]})
    stage.apply(frame, run_id="partial", started_at=_STARTED)
    original = evidence.publish_result
    output = tmp_path / "written.parquet"
    writes = 0

    async def write() -> None:
        nonlocal writes
        writes += 1
        frame.write_parquet(output)

    def fail_second(result: TargetClassificationResult, **kwargs: str):
        if result.input_row_id == "composite.target:CHEMBL2":
            raise OSError("evidence write error")
        return original(result, **kwargs)

    evidence.publish_result = fail_second
    with pytest.raises(OSError, match="evidence write error"):
        await commit_joined_classification(
            stage,
            "partial",
            write,
            targets=MergedTransactionTargets(
                str(tmp_path / "silver"), str(tmp_path / "gold"), "silver", "gold"
            ),
        )
    assert pl.read_parquet(output).equals(frame)
    assert not any(event[0] == "finalize" for event in evidence.events)
    evidence.publish_result = original
    stage.commit("partial")
    assert writes == 1
    assert pl.read_parquet(output).equals(frame)
    assert [event[3] for event in evidence.events if event[0] == "publish"] == [
        "composite.target:CHEMBL1",
        "composite.target:CHEMBL2",
        "composite.target:CHEMBL3",
    ]
    events_before_retry = list(evidence.events)
    stage.commit("partial")
    assert [event for event in evidence.events if event[0] == "publish"] == [
        event for event in events_before_retry if event[0] == "publish"
    ]
    assert evidence.events[-1] == events_before_retry[-1]
    assert writes == 1


@pytest.mark.asyncio
async def test_gold_write_survives_evidence_failure_and_repair(tmp_path: Path) -> None:
    from bioetl.domain.contracts.gold import CompositeTargetGoldSchemaV120

    stage, _classifier, evidence = _stage(table_contract="3.3.0")
    host = _host(stage)
    frame = pl.DataFrame(
        {
            "target_id": ["CHEMBL1"],
            "chembl.target.target_id": ["CHEMBL1"],
            "entity_id": ["chembl:CHEMBL1"],
            "_source_providers": ['["chembl"]'],
            "_enrichment_status": ["complete"],
        }
    )
    frame = stage.apply(frame, run_id="repair", started_at=_STARTED)
    schema = CompositeTargetGoldSchemaV120.to_schema()
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())

    async def write_outputs(merged_df, **kwargs):
        del kwargs
        projected = project_gold_classification_frame(merged_df, schema)
        await writer.write_gold_merged(
            "composite/target", projected.to_dicts(), schema=schema
        )

    host._write_outputs.side_effect = write_outputs
    original = evidence.publish_result
    evidence.publish_result = MagicMock(side_effect=OSError("evidence unavailable"))
    with pytest.raises(OSError, match="evidence unavailable"):
        await persist_and_build_result(
            host,
            merged_df=frame,
            enrichers=(),
            records_merged=1,
            records_from_seed=1,
            records_enriched=1,
            sources_used=["seed"],
            cv_stats=None,
            quarantine_payloads=[],
            metadata_timestamp=_STARTED,
            run_id="repair",
            started_at=_STARTED,
            started_monotonic=1.0,
        )
    table = DeltaTable(str(tmp_path / "composite/target"))
    version = table.version()
    assert table.to_pyarrow_table().to_pylist()[0]["target_id"] == "CHEMBL1"
    assert not any(event[0] == "finalize" for event in evidence.events)
    evidence.publish_result = original
    stage.commit("repair")
    stage.commit("repair")
    assert [event[0] for event in evidence.events].count("publish") == 1
    assert DeltaTable(str(tmp_path / "composite/target")).version() == version
    host._write_outputs.assert_awaited_once()


def test_finalization_failure_discards_detached_evidence() -> None:
    stage, _classifier, evidence = _stage()
    host = _host(stage)
    host._apply_field_mappings.side_effect = RuntimeError("finalization failed")
    with pytest.raises(RuntimeError, match="finalization failed"):
        finalize_post_join_context(
            host,
            merged_df=_joined_frame(),
            enrichers=(),
            enrichment_results={},
            effective_seed_pipeline="chembl_target",
            run_id="pre-write",
            metadata_timestamp=_STARTED,
            sources_used=[],
            dependency_results={},
            enricher_dfs={},
        )
    with pytest.raises(RuntimeError, match="not sealed"):
        stage.commit("pre-write")
    assert [event for event in evidence.events if event[0] == "publish"] == []


def test_pinned_replay_classification_uses_supplied_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from bioetl.application.services.target_runtime.scope import (
        bind_target_classification_dependency,
        reset_target_classification_dependency,
    )
    from bioetl.composition.bootstrap.assembly import (
        target_classification_runtime as runtime,
    )
    from bioetl.infrastructure.config.settings_api import Settings

    stage, _classifier, _evidence = _stage()
    settings = Settings(data_dir=tmp_path / "replay")
    yaml_config = SimpleNamespace(
        target_classification=TargetClassificationYamlConfig(
            mode="enrich",
            table_contract="3.2.0",
            snapshot_manifest="profile.json",
            snapshot_manifest_sha256="0" * 64,
        )
    )
    monkeypatch.setattr(runtime, "hydrate_target_runtime_config", lambda _: yaml_config)
    monkeypatch.setattr(
        runtime,
        "resolve_target_classification_profile",
        lambda _: SimpleNamespace(resolved_yaml_config=yaml_config),
    )
    monkeypatch.setattr(
        runtime,
        "get_settings",
        MagicMock(side_effect=AssertionError("global settings")),
    )
    session = MagicMock(return_value=stage._session)
    monkeypatch.setattr(runtime, "build_target_classification_session", session)
    token = bind_target_classification_dependency(
        {
            "target_config": {"pipeline_name": "chembl_target"},
            "replay_mode": "historical",
        }
    )
    try:
        assert (
            runtime.build_composite_target_classification_stage(
                SimpleNamespace(
                    name="composite_target",
                    merge=SimpleNamespace(output_silver_path="silver/composite/target"),
                ),
                settings=settings,
            )
            is not None
        )
    finally:
        reset_target_classification_dependency(token)
    session.assert_called_once_with(
        yaml_config,
        settings,
        joined_ec_sources=False,
        reviewed_enzyme_sources=None,
        live_composite=None,
        composite_contract=None,
        require_new_admission=False,
    )


# These are bounded developer controls from the pinned ChEMBL/GtoPdb records.
_RECEPTOR_CONTROLS = {
    "CHEMBL210": ("A", "4"),
    "CHEMBL217": ("A", "20"),
    "CHEMBL214": ("A", "1"),
    "CHEMBL1784": ("B", "29"),
    "CHEMBL3227": ("C", "40"),
    "CHEMBL4523491": ("Frizzled", "25"),
    "CHEMBL4523929": ("Adhesion", "17"),
    "CHEMBL203": ("Receptor tyrosine kinases", "320"),
    "CHEMBL4439": ("Receptor serine/threonine kinases", "318"),
    "CHEMBL1988": ("Receptor guanylyl cyclases", "662"),
    "CHEMBL206": ("Estrogen receptors", "96"),
    "CHEMBL2034": ("3-Ketosteroid receptors", "98"),
}

_TRANSPORTER_CONTROLS = {
    "CHEMBL2781": ("SLC", "SLC9", "181"),
    "CHEMBL3133": ("SLC", "SLC9", "181"),
    "CHEMBL4302": ("ABC", "ABCB", "152"),
    "CHEMBL1807": ("P-type ATPases", None, "158"),
    "CHEMBL2062351": ("F-type ATPases", None, "156"),
    "CHEMBL4295756": ("V-type ATPases", None, "157"),
}

# Direct GtoPdb target/family IDs from the pinned 2026.3.1 release.
_CHANNEL_FAMILIES = {
    "CHEMBL2015": ("455", "75"),  # GRIN1
    "CHEMBL4805": ("484", "77"),  # P2RX7
    "CHEMBL4296": ("584", "82"),  # SCN9A
    "CHEMBL1940": ("529", "80"),  # CACNA1C
    "CHEMBL2476": ("561", "81"),  # KCNQ2
    "CHEMBL6007": ("485", "78"),  # TRPA1
    "CHEMBL4051": ("707", "129"),  # CFTR
    "CHEMBL4523210": ("688", "119"),  # AQP1
}


def _check_channel_family(target_id, result):
    provider_id, family_id = _CHANNEL_FAMILIES[target_id]
    assert result["iuphar_target_id"] == provider_id
    assert result["iuphar_class"] == result["effective_class"] == "Ion Channel"
    assert family_id in json.loads(result["iuphar_family_ids"])
    paths = json.loads(result["iuphar_family_paths"])
    assert any(
        path["family_id"] == family_id and path["root_to_leaf"][-1] == family_id
        for path in paths
    )
    evidence = json.loads(result["target_subclass_evidence"])
    assert evidence["source"] == "GtoPdb"
    assert evidence["provider_target_id"] == provider_id
    assert result["target_subgroup"] is None
    assert "gating_mechanism" not in result


_SUBCLASS_CONTROL_ROWS = (
    ("CHEMBL210", "P07550", "G protein-coupled receptors"),
    ("CHEMBL217", "P14416", "G protein-coupled receptors"),
    ("CHEMBL214", "P08908", "G protein-coupled receptors"),
    ("CHEMBL203", "P00533", "Catalytic receptors"),
    ("CHEMBL206", "P03372", "Nuclear hormone receptors"),
    ("CHEMBL2015", "Q05586", "Ligand-gated ion channels"),
    ("CHEMBL2476", "O43526", "Voltage-gated ion channels"),
    ("CHEMBL4051", "P13569", "Other ion channels"),
    ("CHEMBL1784", "P43220", "G protein-coupled receptors"),
    ("CHEMBL3227", "P41594", "G protein-coupled receptors"),
    ("CHEMBL4523491", "Q9ULV1", "G protein-coupled receptors"),
    ("CHEMBL4523929", "Q9Y653", "G protein-coupled receptors"),
    ("CHEMBL4439", "P36897", "Catalytic receptors"),
    ("CHEMBL1988", "P16066", "Catalytic receptors"),
    ("CHEMBL2034", "P04150", "Nuclear hormone receptors"),
    ("CHEMBL3133", "Q9UBY0", "Transporters"),
    ("CHEMBL4302", "P08183", "Transporters"),
    ("CHEMBL1807", "P05023", "Transporters"),
    ("CHEMBL2062351", "P25705", "Transporters"),
    ("CHEMBL4295756", "P38606", "Transporters"),
    ("CHEMBL4805", "Q99572", "Ligand-gated ion channels"),
    ("CHEMBL4296", "Q15858", "Voltage-gated ion channels"),
    ("CHEMBL1940", "Q13936", "Voltage-gated ion channels"),
    ("CHEMBL6007", "O75762", "Voltage-gated ion channels"),
    ("CHEMBL4523210", "P29972", "Other ion channels"),
    ("CHEMBL402", "P04035", "Enzymes"),
    ("CHEMBL2781", "P19634", "Transporters"),
    ("CHEMBL4860", "P10415", "Other protein targets"),
)


def _subclass_snapshot(records):
    keys = (
        "iuphar_subclasses",
        "iuphar_family_ids",
        "iuphar_family_paths",
        "target_working_subclass",
        "target_subgroup",
        "target_subclass_status",
        "target_subclass_evidence",
    )
    return {
        row["target_id"]: tuple(None if row[k] == "" else row[k] for k in keys)
        for row in records
    }


def _check_subclass_exports(table, expected, directory):
    from bioetl.infrastructure.export.export_writer_adapter import (
        ExportWriterAdapter,
        restore_xlsx_table,
    )

    assert _subclass_snapshot(table.to_pylist()) == expected
    writer = ExportWriterAdapter()
    for fmt, delimiter in (("xlsx", None), ("tsv", "\t"), ("csv", ",")):
        path = writer.write_export(
            table=table,
            table_name="target",
            layer="gold",
            fmt=fmt,
            output_dir=str(directory),
        )
        if delimiter is None:
            restored = restore_xlsx_table(path).to_pylist()
        else:
            with Path(path).open(encoding="utf-8", newline="") as stream:
                restored = list(csv.DictReader(stream, delimiter=delimiter))
        assert _subclass_snapshot(restored) == expected


@pytest.mark.asyncio
async def test_v140_real_provider_subclasses_survive_standalone_and_composite_writers(
    tmp_path: Path,
) -> None:
    from bioetl.domain.contracts.gold.chembl_target_classification import (
        ChEMBLTargetGoldSchemaV34,
    )
    from bioetl.domain.normalization.target_subclass_decision import (
        valid_subclass_decision,
    )
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        load_profile,
    )
    from bioetl.infrastructure.config._composite_gold_schema_registry import (
        resolve_composite_target_gold_schema,
    )

    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    for name in (
        "7TM protein",
        "transcription factor",
        "receptor ligand",
        "nuclear receptor-binding protein",
    ):
        control = adapter.classify_record(
            {
                "target_id": "name-control",
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "component_accessions": '["Q00000"]',
                "pref_name": name,
            },
            input_row_id="name-control",
            run_id="receptor-controls",
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert control["target_subgroup"] is None
        assert not json.loads(control["iuphar_subclasses"] or "[]")
    for input_id, accession, entity, taxon, name in (
        ("CHEMBL6066835", "A0A1D5QMT1", "SINGLE PROTEIN", 9544, "TRPA1"),
        ("complex-control", "Q99572", "PROTEIN COMPLEX", 9606, "P2X receptor complex"),
        ("name-control", "Q00000", "SINGLE PROTEIN", 9606, "ABC receptor ligand"),
    ):
        control = adapter.classify_record(
            {
                "target_id": input_id,
                "target_type": entity,
                "taxonomy_id": taxon,
                "component_accessions": json.dumps([accession]),
                "pref_name": name,
            },
            input_row_id=input_id,
            run_id="channel-controls",
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert control["target_working_subclass"] is None
        assert control["target_subclass_status"] in {"unassigned", "out_of_scope"}
    standalone_schema = ChEMBLTargetGoldSchemaV34.to_schema()
    standalone = []
    joined = []
    for index, (target_id, accession, label) in enumerate(_SUBCLASS_CONTROL_ROWS):
        inputs = {
            "target_id": target_id,
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "component_accessions": json.dumps([accession]),
        }
        result = adapter.classify_record(
            inputs,
            input_row_id=target_id,
            run_id="subclass-readback",
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert json.loads(result["iuphar_subclasses"]) == [label]
        if target_id in _CHANNEL_FAMILIES:
            _check_channel_family(target_id, result)
        if target_id in _TRANSPORTER_CONTROLS:
            working, subgroup, family = _TRANSPORTER_CONTROLS[target_id]
            assert result["target_working_subclass"] == working
            assert result["target_subgroup"] == subgroup
            assert result["target_subclass_status"] == "local"
            assert family in json.loads(result["iuphar_family_ids"])
            assert (
                json.loads(result["target_subclass_evidence"])["reason"]
                == "reviewed_transporter_branch"
            )
        else:
            assert result["target_working_subclass"] == label
            assert result["target_subclass_status"] == "official"
        if target_id in _RECEPTOR_CONTROLS:
            group, family_id = _RECEPTOR_CONTROLS[target_id]
            assert result["target_subgroup"] == group
            assert family_id in json.loads(result["iuphar_family_ids"])
            assert (
                json.loads(result["target_subclass_evidence"])["subgroup_rule_version"]
                == "gtopdb-2026.3.1-receptor-groups-v2"
            )
        assert json.loads(result["target_subclass_evidence"])["release"] == "2026.3.1"
        assert valid_subclass_decision({**inputs, **result})
        assert not valid_subclass_decision(
            {**inputs, **result, "target_id": "CHEMBL99999"}
        )
        assert not valid_subclass_decision(
            {**inputs, **result, "iuphar_subclasses": '["local candidate"]'}
        )
        identity = f"chembl:{target_id}"
        standalone.append(
            {
                **dict.fromkeys(standalone_schema.columns),
                **inputs,
                **result,
                "entity_id": identity,
                "content_hash": _SOURCE_HASH,
                "species_group_flag": False,
                "_dq_warn": False,
                "_dq_error": False,
                "_index": index,
            }
        )
        joined.append(
            {
                **{f"chembl.target.{key}": value for key, value in inputs.items()},
                "uniprot.idmapping.uniprot_accession": accession,
                "entity_id": identity,
                "_source_providers": '["chembl"]',
                "_enrichment_status": "complete",
                "content_hash": _SOURCE_HASH,
            }
        )
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold(
        table_name="chembl.target",
        records=standalone,
        schema=standalone_schema,
        primary_keys=["target_id"],
        mode="overwrite",
    )
    expected = _subclass_snapshot(standalone)
    _check_subclass_exports(
        DeltaTable(tmp_path / "gold/chembl/target").to_pyarrow_table(),
        expected,
        tmp_path / "standalone-exports",
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "subclass-readback",
    )
    stage = CompositeTargetClassification(
        session, table_contract="3.4.0", gold_contract_version="1.4.0"
    )
    classified = stage.apply(
        pl.DataFrame(joined), run_id="subclass-readback", started_at=_STARTED
    )
    sealed = stage.refresh_content_hash(stage.seal_decision(classified))
    schema = resolve_composite_target_gold_schema("1.4.0").to_schema()
    records = project_gold_classification_frame(sealed, schema).to_dicts()
    receipt = await writer.write_gold_merged("composite/target", records, schema=schema)
    assert (
        receipt.contract_version == "1.4.0"
        and receipt.category == GoldWriteCategory.COMPLETE
    )
    _check_subclass_exports(
        DeltaTable(tmp_path / "gold/composite/target").to_pyarrow_table(),
        expected,
        tmp_path / "composite-exports",
    )


def _transporter_fallback_profile():
    from dataclasses import replace
    from iuphar_target_class.hierarchy import FamilyNode
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import ProviderAnnotation
    from iuphar_target_class.pipeline import IndexedSnapshot
    from bioetl.infrastructure.adapters.iuphar import load_profile

    cases = (
        ("990001", "P12345", (), "transporter_class_only"),
        ("990002", "Q12345", ("999",), "other_transporter_branch"),
        ("990003", "O12345", ("181", "152"), "conflicting_transporter_branches"),
    )
    from hashlib import sha256

    annotations = {}
    for provider_id, _, leaves, _ in cases:
        payload = json.dumps(
            {"id": provider_id, "type": "transporter", "familyIds": list(leaves)}
        )
        annotations[provider_id] = ProviderAnnotation(
            provider_id,
            "transporter",
            leaves,
            sha256(payload.encode()).hexdigest(),
            "9606",
            payload,
        )
    snap = IndexedSnapshot.build(
        snapshot_id="synthetic-transporter-fallback",
        mapping_version="2026.3.1",
        complete=True,
        catalog=tuple(
            CatalogTarget(i, (acc,), None, None, "9606", (), ())
            for i, acc, _, _ in cases
        ),
        annotations=annotations,
        family_nodes=tuple(
            FamilyNode(node, parents, "")
            for node, parents in (
                ("691", ()),
                ("999", ("691",)),
                ("863", ("691",)),
                ("136", ("691",)),
                ("181", ("863",)),
                ("152", ("136",)),
            )
        ),
        type_to_class={"transporter": "Transporter"},
        family_to_class={
            "999": "Transporter",
            "181": "Transporter",
            "152": "Transporter",
        },
        type_to_subclass={"transporter": "Transporters"},
    )
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    return replace(profile, snapshot=replace(profile.snapshot, snapshot=snap)), cases


@pytest.mark.asyncio
async def test_transporter_fallback_reasons_read_back_on_controlled_source(
    tmp_path: Path,
) -> None:
    """The pinned release has no human direct family outside the five branches."""
    from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
    from bioetl.domain.contracts.gold.chembl_target_classification import (
        ChEMBLTargetGoldSchemaV34,
    )

    profile, cases = _transporter_fallback_profile()
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    schema = ChEMBLTargetGoldSchemaV34.to_schema()
    records = []
    for index, (provider, accession, leaves, reason) in enumerate(cases):
        target_id = "CHEMBL" + provider
        business = {
            "target_id": target_id,
            "component_accessions": json.dumps([accession]),
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
        }
        result = adapter.classify_record(
            business,
            input_row_id=target_id,
            run_id="fixture-fallback",
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert result["target_working_subclass"] == "Other Transporter"
        assert result["target_subclass_status"] == "fallback"
        assert json.loads(result["target_subclass_evidence"])["reason"] == reason
        assert set(json.loads(result["iuphar_family_ids"] or "[]")) == set(leaves)
        records.append(
            {
                **dict.fromkeys(schema.columns),
                **business,
                **result,
                "entity_id": "chembl:" + target_id,
                "content_hash": _SOURCE_HASH,
                "species_group_flag": False,
                "_dq_warn": False,
                "_dq_error": False,
                "_index": index,
            }
        )
    for name, accession in (
        ("generic exchanger", "P00001"),
        ("CFTR ATP-binding cassette channel", "P00002"),
    ):
        result = adapter.classify_record(
            {
                "target_id": "negative",
                "component_accessions": json.dumps([accession]),
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "pref_name": name,
            },
            input_row_id=accession,
            run_id="negative",
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert result["target_working_subclass"] not in {
            "SLC",
            "ABC",
            "Other Transporter",
        }
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold(
        table_name="chembl.target",
        records=records,
        schema=schema,
        primary_keys=["target_id"],
        mode="overwrite",
    )
    _check_subclass_exports(
        DeltaTable(tmp_path / "gold/chembl/target").to_pyarrow_table(),
        _subclass_snapshot(records),
        tmp_path / "exports",
    )


@pytest.mark.parametrize("type_token", ["gpcr", "GPCR", " GPCR "])
def test_subclass_projection_detects_bound_family_disagreement(type_token: str) -> None:
    from dataclasses import replace
    from hashlib import sha256

    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        load_profile,
    )
    from iuphar_target_class.hierarchy import FamilyNode
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import ProviderAnnotation
    from iuphar_target_class.pipeline import IndexedSnapshot

    payload = json.dumps({"id": "1234", "type": type_token, "familyIds": ["84"]})
    snapshot = IndexedSnapshot.build(
        snapshot_id="synthetic-receptor-conflict",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("1234", ("P12345",), None, None, "9606", (), ()),),
        annotations={
            "1234": ProviderAnnotation(
                "1234",
                type_token,
                ("84",),
                sha256(payload.encode()).hexdigest(),
                "9606",
                payload,
            )
        },
        family_nodes=(FamilyNode("84", (), ""),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={"84": "Receptor"},
        type_to_subclass={"gpcr": "G protein-coupled receptors"},
        family_to_subclass={"84": "Nuclear hormone receptors"},
    )
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(
        replace(profile, snapshot=replace(profile.snapshot, snapshot=snapshot)),
        table_contract="3.4.0",
    )
    projection = adapter.classify_record(
        {
            "target_id": "CHEMBL1234",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "component_accessions": '["P12345"]',
        },
        input_row_id="family-disagreement",
        run_id="family-disagreement",
        run_started_at=_STARTED.isoformat(),
    ).projection
    assert projection["iuphar_class"] == "Receptor"
    assert projection["target_working_subclass"] is None
    assert projection["target_subclass_status"] == "conflicting"
    assert json.loads(projection["target_subclass_evidence"])["reason"] == (
        "provider_type_and_family_disagree"
    )


@pytest.mark.parametrize(
    ("uniprot", "chembl", "protein", "expected_ec", "status", "groups"),
    [
        ("8.1.1.1", "3.4.21.5", "P00734", "3.4.21.5", "single_group", [3]),
        ("invalid", "3.4.21.5", "P00734", "3.4.21.5", "single_group", [3]),
        ("unknown", "3.4.21.5", "P00734", "3.4.21.5", "single_group", [3]),
        (None, "3.4.21.5", "P00734", "3.4.21.5", "single_group", [3]),
        ("[]", "unknown", "P00734", None, "unassigned", []),
        ("3.-.-.-", "3.4.21.5", "P00734", "3.-.-.-|3.4.21.5", "single_group", [3]),
        ("2.-.-.-", "3.4.21.5", "P00734", None, "conflicting_sources", [2, 3]),
        ("2.-.-.-", "3.4.21.5", "P19634", "3.4.21.5", "single_group", [3]),
        (
            "3.4.21.5|invalid|3.-.-.-|3.-.-.-",
            None,
            "P00734",
            "3.-.-.-|3.4.21.5",
            "single_group",
            [3],
        ),
        ("8.1.1.1", None, "P00734", None, "unassigned", []),
        ("#unavailable", None, "P00734", "unavailable", "unassigned", []),
        (None, "unavailable", "P00734", "unavailable", "unassigned", []),
        ("unavailable", "3.4.21.5", "P00734", "3.4.21.5", "single_group", [3]),
        ("#unavailable", None, "P19634", None, "unassigned", []),
    ],
)
def test_candidate_ec_validates_each_joined_source(
    uniprot: str | None,
    chembl: str | None,
    protein: str,
    expected_ec: str | None,
    status: str,
    groups: list[int],
) -> None:
    import json

    stage, classifier, _evidence = _stage(target_ec_policy="validated_sources_v1")
    joined = _joined_frame().with_columns(
        pl.lit(protein).alias("uniprot.protein.accession"),
        pl.lit('["P00734"]').alias("chembl.target.component_accessions"),
        pl.lit(uniprot, dtype=pl.String).alias("uniprot.protein.protein_ec_numbers"),
        pl.lit(chembl, dtype=pl.String).alias("chembl.target.target_ec_numbers"),
    )
    stage.apply(joined, run_id="validated-ec", started_at=_STARTED)
    projected = project_target_fields(classifier.seen[0], "9606")
    assert projected["ec"] == expected_ec
    data = json.loads(projected["source_business_data"])
    reconciled = data["target_ec_reconciliation_v1"]
    assert reconciled["status"] == status
    assert reconciled["groups"] == groups
    chembl_evidence, uniprot_evidence = reconciled["sources"]
    assert chembl_evidence.get("raw") == chembl
    assert uniprot_evidence.get("raw") == uniprot
    assert uniprot_evidence["component_bound"] == (protein == "P00734")
    assert chembl_evidence["target_id"] == "CHEMBL1"
    assert chembl_evidence["accession"] == "P00734"
    ec_origins = [
        item for item in data["feature_origins"] if item["feature_id"] == "ec"
    ]
    assert [item["source_pipeline"] for item in ec_origins] == [
        "chembl_target",
        "uniprot_protein",
    ]
    assert [item["present"] for item in ec_origins] == [
        chembl not in {None, "unknown", "[]"},
        uniprot not in {None, "unknown", "[]"},
    ]
    assert "target_ec_numbers" not in classifier.seen[0]
    if uniprot == "3.4.21.5|invalid|3.-.-.-|3.-.-.-":
        assert {
            item["depth"] for item in uniprot_evidence["parsed"] if item["valid"]
        } == {1, 4}

    legacy, original_classifier, _evidence = _stage()
    legacy.apply(joined, run_id="legacy-ec", started_at=_STARTED)
    assert "target_ec_sources_v1" not in original_classifier.seen[0]
