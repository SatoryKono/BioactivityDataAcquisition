"""ADR-062: Re-execute the assay merge from sealed inputs with live reads disabled."""

from __future__ import annotations

from bioetl.composition.bootstrap.runtime.assay_replay_capture import (
    prepare_assay_replay,
)

from bioetl.domain.types.gold_contracts import GoldWriteReceipt, GoldWriteCategory
from datetime import UTC, datetime
from os.path import relpath
from pathlib import Path
from shutil import rmtree
from unittest.mock import AsyncMock, MagicMock

import pyarrow as pa
from bioetl.application.services.run_reports.artifact_digest import (
    canonical_report_sha256,
)
import json
import pytest

from bioetl.application.composite.merger_orchestration import (
    build_merge_execution_request,
)
from bioetl.application.composite.runtime_wiring_api import (
    JOIN_KEY_NORMALIZATION_POLICIES,
    EnrichmentCrossValidator,
)
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    CompositeTargetClassificationContext,
    build_composite_merge_service,
)
from bioetl.composition.factories.services.composite_support_services_factory import (
    CompositeSupportServicesFactory,
)
from bioetl.domain.composite.result import EnrichmentResult
from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.storage.composite_replay_inputs import (
    CompositeInputCapture,
    CompositeReplayInputReader,
)
from tests.helpers.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _successful_publication_enricher_inputs(config, tables, record):
    """Capture every configured publication enricher, including Semantic Scholar."""
    results = {}
    for item in config.enrichers:
        tables[item.silver_table or f"silver/{item.pipeline}"] = pa.Table.from_pylist(
            [record]
        )
        results[item.pipeline] = EnrichmentResult.success(item.pipeline, 1, 1)
    return results


def _activate_target_classifier(
    root, monkeypatch, *, mode="shadow", table_contract=None
):
    from bioetl.composition.bootstrap.assembly import target_classification_runtime
    from tests.helpers.iuphar_snapshot import (
        synthetic_reference_receipt,
        synthetic_snapshot_bundle,
        write_fixture_json,
    )

    snapshot, bundle = synthetic_snapshot_bundle(root)
    profile_path = snapshot / "profile.json"
    profile_hash = bundle.profile_sha256
    if mode == "enrich":
        profile = json.loads(profile_path.read_bytes())
        receipt_hash = write_fixture_json(
            snapshot / "synthetic-acceptance.json",
            synthetic_reference_receipt(
                bundle.snapshot_sha256, root=snapshot / "reference-fixture"
            ),
        )
        profile["acceptance"] = {
            "path": "synthetic-acceptance.json",
            "sha256": receipt_hash,
        }
        profile_path = snapshot / "enrich-profile.json"
        profile_hash = write_fixture_json(profile_path, profile)
    load = target_classification_runtime.load_pipeline_config

    def load_with_classifier(name):
        config = load(name)
        payload = config.model_dump(exclude_defaults=True)
        payload["target_classification"] = {
            "mode": mode,
            "snapshot_manifest": str(profile_path),
            "snapshot_manifest_sha256": profile_hash,
        }
        if table_contract is not None:
            payload["target_classification"]["table_contract"] = table_contract
        return type(config).model_validate(payload)

    monkeypatch.setattr(
        target_classification_runtime, "load_pipeline_config", load_with_classifier
    )
    return load_with_classifier("chembl_target")


def _pin_synthetic_admission(root, monkeypatch, classifier_config, composite_config):
    """Bind the isolated source and destinations through the real admission check."""
    from bioetl.application.composite.runtime_wiring_api import MergeService
    from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
        load_target_runtime_profile,
    )
    from bioetl.composition.runtime_builders import config_access
    from tests.helpers.iuphar_snapshot import write_fixture_json

    profile = load_target_runtime_profile(classifier_config)
    assert profile is not None and profile.acceptance_sha256 is not None
    configs_root = root / "configs"
    admission = configs_root / "reference/iuphar/operational-admission.json"
    admission.parent.mkdir(parents=True)
    merge = composite_config.merge
    write_fixture_json(
        admission,
        {
            "artifact": "bioetl_iuphar_operational_admission",
            "schema_version": 1,
            "authority": "issue-14009",
            "valid_until": "EX-014/EX-015 activation",
            "profile_sha256": profile.profile_sha256,
            "acceptance_sha256": profile.acceptance_sha256,
            "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
            "table_contract": classifier_config.target_classification.to_domain().contract_version,
            "composite_contract": composite_config.gold_contract_version,
            "destinations": {
                "composite_target": [
                    MergeService._path_to_table_name(merge.output_silver_path),
                    MergeService._path_to_table_name(merge.output_gold_path),
                ],
            },
        },
    )
    monkeypatch.setattr(config_access, "resolve_configs_root", lambda: configs_root)


async def _assert_mapping_after_failed_replays(
    root, digest, tmp_path, monkeypatch, default_mapping
):
    import asyncio
    import bioetl.composition.bootstrap.runtime.assay_replay as replay_module
    from bioetl.domain.mapping import protein_class_target_type as mapping

    assert mapping.current_protein_class_target_type_mapping() is default_mapping
    for failure in (ValueError, asyncio.CancelledError):
        monkeypatch.setattr(
            replay_module,
            "verify_replay_outputs",
            AsyncMock(side_effect=failure("replay verification failed")),
        )
        with pytest.raises(failure, match="replay verification failed"):
            await replay_module.replay_assay(root, digest, tmp_path / failure.__name__)
        assert mapping.current_protein_class_target_type_mapping() is default_mapping


@pytest.mark.parametrize("family", ["activity", "molecule", "publication", "target"])
@pytest.mark.parametrize(
    "relative_capture,relative_replay",
    [(False, False), (True, False), (False, True), (True, True)],
    ids=["absolute", "relative-capture", "relative-replay", "relative-both"],
)
async def test_other_composite_families_replay_physical_outputs(
    tmp_path, family, monkeypatch, request, relative_capture, relative_replay
):
    """Exercise each real family config and production writer without network I/O."""
    replay = await _replay_family(
        tmp_path, family, monkeypatch, request, relative_capture, relative_replay
    )
    assert replay["receipt"]["silver_equal"] and replay["receipt"]["gold_equal"]


async def _replay_family(
    tmp_path,
    family,
    monkeypatch,
    request,
    relative_capture,
    relative_replay,
    source_hash="a" * 64,
    gold_version=None,
    evidence_failure=False,
    mode="shadow",
    table_contract=None,
):
    from dataclasses import replace
    from uuid import UUID
    import httpx
    from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
    from bioetl.composition.bootstrap.runtime.composite_support_helpers import (
        _load_field_group_registry,
    )
    from bioetl.composition.bootstrap.runtime.assay_replay import replay_assay
    from bioetl.domain.composite.result import (
        DependencyResult,
        DependencyStatus,
        EnrichmentStatus,
    )
    from bioetl.domain.ports.noop import NoOpMetrics, NoOpTracing
    from bioetl.domain.types import RunID, RunType
    from bioetl.domain.value_objects.run_context import RunContext
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.observability.noop_logger import NoOpLogger
    from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes

    config = load_composite_config(family)
    if gold_version is not None:
        config = replace(config, gold_contract_version=gold_version)
    classifier_root = tmp_path / "original-classifier"
    classify_target = family == "target" and not (relative_capture or relative_replay)
    if classify_target:
        if gold_version is None:
            # The synthetic classifier uses the baseline contract. Other paths
            # below retain the active Target and Composite contract pair.
            config = replace(config, gold_contract_version="1.1.0")
        classifier_config = _activate_target_classifier(
            classifier_root, monkeypatch, mode=mode, table_contract=table_contract
        )
        if mode == "enrich":
            _pin_synthetic_admission(tmp_path, monkeypatch, classifier_config, config)
    if family == "target":
        from bioetl.application.services.target_runtime.scope import (
            bind_target_classification_dependency,
            reset_target_classification_dependency,
        )
        from bioetl.composition.runtime_builders.config_access import (
            load_pipeline_config,
        )

        if not classify_target:
            classifier_config = load_pipeline_config("chembl_target")
        token = bind_target_classification_dependency(
            {"target_config": classifier_config.model_dump(mode="json")}
        )
    monkeypatch.setattr(
        httpx.AsyncClient,
        "request",
        AsyncMock(side_effect=AssertionError("HTTP during replay")),
    )
    timestamp = datetime(2026, 10, 3, tzinfo=UTC)
    run_id = "22222222-2222-4222-8222-222222222222"
    logger = NoOpLogger()
    registry = _load_field_group_registry(config.name, logger)
    physical_root = tmp_path
    if relative_capture or relative_replay:
        physical_root = Path.cwd() / "reports" / "test-scratch" / tmp_path.name
        request.addfinalizer(lambda: rmtree(physical_root, ignore_errors=True))
    capture_root = Path(relpath(physical_root)) if relative_capture else physical_root
    replay_root = Path(relpath(physical_root)) if relative_replay else physical_root
    settings = Settings.model_validate(
        {"data_dir": capture_root / "live", "report_root": capture_root / "reports"}
    )
    storage = bootstrap_storage_adapter(
        run_context=RunContext(
            run_id=RunID(UUID(run_id)),
            run_type=RunType.REBUILD,
            started_at=timestamp,
            pipeline_name=config.name,
            provider="composite",
            entity=family,
        ),
        logger=logger,
        metrics=NoOpMetrics(),
        tracing=NoOpTracing(),
        settings=settings,
    )
    record = {
        "entity_id": "1" * 64,
        "content_hash": source_hash,
        "activity_id": "1",
        "assay_id": "CHEMBL1",
        "molecule_id": "CHEMBL25",
        "publication_id": "CHEMBL1",
        "target_id": "CHEMBL1",
        "pref_name": "Example",
        "title": "Example publication",
        "doi": "10.1234/example",
        "pmid": "12345678",
        "publication_year": 2024,
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "inchi_key": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
        "canonical_smiles": "CC(=O)O",
    }
    if family == "target" and table_contract == "3.3.0":
        from bioetl.domain.composite.enriched_target_features import (
            TARGET_CLASSIFICATION_V33_FIELDS,
        )

        record.update(dict.fromkeys(TARGET_CLASSIFICATION_V33_FIELDS, "stale"))
    tables = {config.seed.silver_table: pa.Table.from_pylist([record])}
    enrichment_results = {
        item.pipeline: EnrichmentResult(item.pipeline, EnrichmentStatus.NOT_RUN)
        for item in config.enrichers
    }
    if family == "publication":
        enrichment_results = _successful_publication_enricher_inputs(
            config, tables, record
        )
    dependency_results = {}
    # Activity's dual-key dependency must be part of the sealed replay inputs.
    dependencies = config.dependencies if family == "activity" else ()
    for dependency in dependencies:
        tables[dependency.silver_table or f"silver/{dependency.pipeline}"] = (
            pa.Table.from_pylist([record])
        )
        dependency_results[dependency.pipeline] = DependencyResult.success(
            dependency.pipeline, 1, 1
        )
    if family == "target":
        from bioetl.domain.mapping import protein_class_target_type as mapping

        monkeypatch.setattr(
            mapping,
            "_mapping_data",
            mapping.ProteinClassTargetTypeMappingData(
                "captured-v1",
                (mapping.ProteinClassTopLevelMappingEntry("enzyme", "enzyme", True),),
            ),
        )
        dependencies = config.dependencies
        dependency_results = {
            item.pipeline: DependencyResult(item.pipeline, DependencyStatus.FAILED)
            for item in dependencies
        }
        name = "chembl_target_protein_classification"
        dependency_results[name] = DependencyResult.success(name, 1, 1)
        tables["silver/chembl/target_protein_classification"] = pa.Table.from_pylist(
            [
                {
                    "target_id": "CHEMBL1",
                    "classification_status": "resolved",
                    "protein_class_id": "1",
                    "canonical_l1": "enzyme",
                    "l1_counts_for_target_type": True,
                    "l1_mapping_version": "captured-v1",
                }
            ]
        )
    live = AsyncMock(read_table=AsyncMock(side_effect=lambda name: tables[name]))
    reader, hook = prepare_assay_replay(
        config=config,
        reader=live,
        storage=storage,
        settings=settings,
        logger=logger,
        field_group_registry=registry,
    )
    merger = build_composite_merge_service(
        config=config,
        storage=storage,
        resolve_gold_schema=resolve_composite_gold_schema,
        delta_reader=reader,
        classification=CompositeTargetClassificationContext(settings=settings),
        field_group_registry=registry,
        cross_validator=EnrichmentCrossValidator(
            config=config.cross_validation, logger=logger
        )
        if config.cross_validation.enabled
        else None,
        logger=logger,
        system_columns_to_drop=CompositeSupportServicesFactory._SYSTEM_COLUMNS_TO_DROP,
        normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
        execution_hook=hook,
        clock=FixedClock(timestamp),
    )
    if classify_target and table_contract == "3.3.0":
        from bioetl.domain.composite.enriched_target_features import (
            TARGET_CLASSIFICATION_V33_FIELDS,
        )

        assert set(TARGET_CLASSIFICATION_V33_FIELDS).issubset(
            merger._target_classification_stage._classification_fields
        )
    request = build_merge_execution_request(
        seed_table=config.seed.silver_table,
        seed_pipeline=config.seed.pipeline,
        enrichers=config.enrichers,
        enrichment_results=enrichment_results,
        dependencies=dependencies,
        dependency_results=dependency_results,
        run_id=run_id,
        metadata_timestamp=timestamp,
    )
    if evidence_failure:
        from deltalake import DeltaTable
        from bioetl.application.composite.helpers.replay_context import (
            output_table_name,
        )

        stage = merger._target_classification_stage
        assert stage is not None
        evidence = stage._session.evidence
        publish = evidence.publish_result
        monkeypatch.setattr(
            evidence,
            "publish_result",
            MagicMock(side_effect=OSError("evidence unavailable")),
        )
        try:
            with pytest.raises(OSError, match="evidence unavailable"):
                await merger.execute_request(request)
            gold = storage.get_table_path(
                output_table_name(config.merge.output_gold_path, "gold"), layer="gold"
            )
            before = DeltaTable(str(gold)).version()
            manifest = (
                evidence._run_root(f"{run_id}.composite-target-classification")
                / "manifest.json"
            )
            assert not manifest.exists()
            monkeypatch.setattr(evidence, "publish_result", publish)
            stage.commit(run_id)
            published = manifest.read_bytes()
            assert json.loads(published)["status"] == "complete"
            assert json.loads(published)["row_count"] == 1
            stage.commit(run_id)
            assert manifest.read_bytes() == published
            after = DeltaTable(str(gold)).version()
        finally:
            await storage.aclose()
        return {"gold_version_before_retry": before, "gold_version_after_retry": after}
    try:
        result = await merger.execute_request(request)
        assert result.records_merged == 1
    finally:
        await storage.aclose()
        if family == "target":
            reset_target_classification_dependency(token)
    root = settings.report_root / "pipeline" / config.name / run_id / "replay"
    digest = digest_bytes((root / "parent.json").read_bytes())
    if classify_target:
        profile_name = "enrich-profile.json" if mode == "enrich" else "profile.json"
        assert (root / "target-classifier" / profile_name).is_file()
        classifier_root.rename(tmp_path / "unavailable-at-original-path")
        root = root.rename(tmp_path / "relocated-replay")
        # The current configuration is now disabled; replay must use the sealed one.
        from bioetl.composition.bootstrap.assembly import target_classification_runtime
        from bioetl.composition.runtime_builders.config_access import (
            load_pipeline_config,
        )

        latest = load_pipeline_config("chembl_target")
        latest = latest.model_copy(
            update={
                "target_classification": latest.target_classification.model_copy(
                    update={"mode": "off"}
                )
            }
        )
        monkeypatch.setattr(
            target_classification_runtime, "load_pipeline_config", lambda _: latest
        )
        assert latest.target_classification.mode == "off"

        profile = root / "target-classifier" / profile_name
        saved_profile = profile.read_bytes()
        profile.unlink()
        missing_destination = replay_root / "missing-classifier"
        with pytest.raises((ValueError, FileNotFoundError)):
            await replay_assay(root, digest, missing_destination)
        assert not list(missing_destination.rglob("_delta_log"))
        profile.write_bytes(saved_profile)

        dependency = root / "target-dependency.json"
        parent = root / "parent.json"
        original_dependency, original_parent = (
            dependency.read_bytes(),
            parent.read_bytes(),
        )
        altered = json.loads(original_dependency)
        altered["target_config"]["target_classification"][
            "snapshot_manifest_sha256"
        ] = "0" * 64
        dependency.write_text(json.dumps(altered), encoding="utf-8")
        envelope = json.loads(original_parent)
        envelope["objects"]["target-dependency.json"] = digest_bytes(
            dependency.read_bytes()
        )
        parent.write_text(json.dumps(envelope), encoding="utf-8")
        mismatch_destination = replay_root / "mismatched-classifier"
        with pytest.raises(ValueError, match="dependency_mismatch"):
            await replay_assay(
                root, digest_bytes(parent.read_bytes()), mismatch_destination
            )
        assert not list(mismatch_destination.rglob("_delta_log"))
        dependency.write_bytes(original_dependency)
        parent.write_bytes(original_parent)
    assert {call.args[0] for call in live.read_table.await_args_list} == set(tables)
    tables.clear()
    live.read_table.side_effect = AssertionError("Live input during replay")
    if family == "target":
        default_mapping = mapping.ProteinClassTargetTypeMappingData(
            "current-v2",
            (
                mapping.ProteinClassTopLevelMappingEntry(
                    "enzyme", "current-enzyme", True
                ),
            ),
        )
        monkeypatch.setattr(mapping, "_mapping_data", default_mapping)
    diagnostic_capture = None
    if classify_target and mode == "enrich" and table_contract == "3.3.0":
        from bioetl.application.composite.helpers.target_classification_replay import (
            CompositeTargetReplayRecorder,
        )

        diagnostic_capture = CompositeTargetReplayRecorder(max_rows=1)
    if diagnostic_capture is None:
        receipt = await replay_assay(root, digest, replay_root / "offline")
    else:
        receipt = await replay_assay(
            root,
            digest,
            replay_root / "offline",
            classification_capture=diagnostic_capture,
        )
    assert receipt["silver_equal"] is True and receipt["gold_equal"] is True
    assert receipt["records"] == 1
    replay = {"receipt": receipt}
    if diagnostic_capture is not None:
        from deltalake import DeltaTable
        from bioetl.infrastructure.storage.target_migration_composite_validation import (
            validate_composite_target_v33_silver_hashes,
        )

        trace = diagnostic_capture.snapshot()
        silver_logs = [
            path
            for path in (replay_root / "offline" / "output").rglob("_delta_log")
            if "silver" in path.parts
        ]
        assert len(silver_logs) == 1
        replay_silver = DeltaTable(str(silver_logs[0].parent)).to_pyarrow_table()
        validate_composite_target_v33_silver_hashes(
            trace.pre_classification.to_dicts(),
            trace.sealed_before_hash.to_dicts(),
            replay_silver.to_pylist(),
        )
        assert trace.run_id == run_id
        assert len(trace.classifier_inputs) == 1

        import asyncio
        import bioetl.composition.bootstrap.runtime.assay_replay as replay_module

        for error_type in (ValueError, asyncio.CancelledError):
            failed_capture = CompositeTargetReplayRecorder(max_rows=1)

            async def reject_output(*args, capture=failed_capture, error=error_type):
                with pytest.raises(ValueError, match="capture is incomplete"):
                    capture.snapshot()
                raise error("replay output rejected")

            with monkeypatch.context() as scoped:
                scoped.setattr(replay_module, "verify_replay_outputs", reject_output)
                with pytest.raises(error_type, match="replay output rejected"):
                    await replay_assay(
                        root,
                        digest,
                        replay_root / f"rejected-{error_type.__name__}",
                        classification_capture=failed_capture,
                    )
            with pytest.raises(ValueError, match="capture is incomplete"):
                failed_capture.snapshot()
            with pytest.raises(ValueError, match="capture is single-use"):
                await replay_assay(
                    root,
                    digest,
                    replay_root / f"reuse-{error_type.__name__}",
                    classification_capture=failed_capture,
                )
        invalid_capture = CompositeTargetReplayRecorder(max_rows=1)
        with pytest.raises(ValueError, match="composite_replay_digest_mismatch"):
            await replay_assay(
                root,
                "0" * 64,
                replay_root / "invalid-envelope",
                classification_capture=invalid_capture,
            )
        assert not (replay_root / "invalid-envelope").exists()
        with pytest.raises(ValueError, match="capture is incomplete"):
            invalid_capture.snapshot()
    if family == "activity" and not (relative_capture or relative_replay):
        from bioetl.application.composite.helpers.target_classification_replay import (
            CompositeTargetReplayRecorder,
        )

        foreign_capture = CompositeTargetReplayRecorder(max_rows=1)
        with pytest.raises(ValueError, match="requires composite_target"):
            await replay_assay(
                root,
                digest,
                replay_root / "foreign-capture",
                classification_capture=foreign_capture,
            )
        assert not (replay_root / "foreign-capture").exists()
        with pytest.raises(ValueError, match="capture is incomplete"):
            foreign_capture.snapshot()
    if family == "target":
        await _assert_mapping_after_failed_replays(
            root, digest, tmp_path, monkeypatch, default_mapping
        )
    if classify_target:
        from deltalake import DeltaTable
        from bioetl.application.composite.helpers.replay_context import (
            output_table_name,
        )
        from bioetl.domain.composite.enriched_target_features import (
            COMPOSITE_CLASSIFICATION_V12_FIELDS,
            TARGET_CLASSIFICATION_FIELDS,
            TARGET_CLASSIFICATION_V33_FIELDS,
        )

        path = storage.get_table_path(
            output_table_name(config.merge.output_silver_path, "silver"),
            layer="silver",
        )
        silver_row = DeltaTable(str(path)).to_pyarrow_table().to_pylist()[0]
        replay["silver_row"] = silver_row
        assert silver_row["target_classification_owner"] is not None
        if table_contract == "3.3.0":
            values = {
                field: silver_row[field] for field in TARGET_CLASSIFICATION_V33_FIELDS
            }
            assert all(value is None for value in values.values()), values
        if gold_version is not None:
            gold_path = storage.get_table_path(
                output_table_name(config.merge.output_gold_path, "gold"),
                layer="gold",
            )
            gold_table = DeltaTable(str(gold_path)).to_pyarrow_table()
            replay["gold_row"] = gold_table.to_pylist()[0]
            gold_columns = set(gold_table.column_names)
            classification_fields = set(COMPOSITE_CLASSIFICATION_V12_FIELDS)
            if gold_version == "1.2.0":
                assert classification_fields <= gold_columns
                if table_contract == "3.3.0":
                    gold_row = gold_table.to_pylist()[0]
                    assert all(
                        gold_row[field] is None
                        for field in TARGET_CLASSIFICATION_V33_FIELDS
                    )
            else:
                assert set(TARGET_CLASSIFICATION_FIELDS) <= gold_columns
                assert gold_columns.isdisjoint(TARGET_CLASSIFICATION_V33_FIELDS)
            if mode == "enrich":
                assert gold_table.to_pylist()[0]["target_class_profile_sha256"]
    return replay


async def test_target_production_replay_preserves_upstream_digest_sensitivity(
    tmp_path, monkeypatch, request
):
    hashes = []
    for source_hash in ("a" * 64, "b" * 64):
        with monkeypatch.context() as scoped:
            replay = await _replay_family(
                tmp_path / source_hash[0],
                "target",
                scoped,
                request,
                False,
                False,
                source_hash,
            )
            hashes.append(replay["silver_row"]["content_hash"])
    assert hashes[0] != hashes[1]


async def test_target_replay_across_gold_contract_projections(
    tmp_path, monkeypatch, request
):
    hashes = []
    for version in ("1.1.0", "1.2.0"):
        with monkeypatch.context() as scoped:
            replay = await _replay_family(
                tmp_path / version,
                "target",
                scoped,
                request,
                False,
                False,
                gold_version=version,
            )
            hashes.append(replay["silver_row"]["content_hash"])
    assert hashes[0] == hashes[1]


@pytest.mark.parametrize(
    ("mode", "table_contract"), [("shadow", None), ("enrich", "3.3.0")]
)
async def test_target_merge_gold_survives_evidence_failure(
    tmp_path, monkeypatch, request, mode, table_contract
):
    replay = await _replay_family(
        tmp_path,
        "target",
        monkeypatch,
        request,
        False,
        False,
        gold_version="1.2.0",
        evidence_failure=True,
        mode=mode,
        table_contract=table_contract,
    )
    assert replay["gold_version_after_retry"] == replay["gold_version_before_retry"]


async def test_target_enrich_replay_with_gold_v120(tmp_path, monkeypatch, request):
    replay = await _replay_family(
        tmp_path,
        "target",
        monkeypatch,
        request,
        False,
        False,
        gold_version="1.2.0",
        mode="enrich",
    )
    assert (
        replay["gold_row"]["target_class_profile_sha256"]
        == replay["silver_row"]["target_class_profile_sha256"]
    )


async def test_target_v33_enrich_replay_seals_stale_values(
    tmp_path, monkeypatch, request
):
    """Exercise the physical V33 replay with synthetic target rows."""
    from bioetl.domain.composite.enriched_target_features import (
        TARGET_CLASSIFICATION_V33_FIELDS,
    )

    replay = await _replay_family(
        tmp_path,
        "target",
        monkeypatch,
        request,
        False,
        False,
        gold_version="1.2.0",
        mode="enrich",
        table_contract="3.3.0",
    )
    assert all(
        replay["gold_row"][key] is None for key in TARGET_CLASSIFICATION_V33_FIELDS
    )


async def test_assay_merge_replays_nullable_foreign_keys_without_live_reads(tmp_path):
    config = load_composite_config("assay")
    tables = {
        "silver/chembl/assay": pa.table(
            {
                "entity_id": ["1", "2", "3"],
                "assay_id": ["A1", "A2", "A3"],
                "cell_id": ["C1", None, None],
                "tissue_id": [None, "T1", None],
                "assay_type": ["B", "F", "B"],
            }
        ),
        "silver/chembl/cell_line": pa.table({"cell_id": ["C1"], "cell_name": ["Cell"]}),
        "silver/chembl/tissue": pa.table(
            {"tissue_id": ["T1"], "pref_name": ["Tissue"]}
        ),
    }
    live = AsyncMock(read_table=AsyncMock(side_effect=lambda name: tables[name]))
    capture = CompositeInputCapture(tmp_path / "inputs", live)
    timestamp = datetime(2026, 10, 3, tzinfo=UTC)
    request = build_merge_execution_request(
        seed_table=config.seed.silver_table,
        seed_pipeline=config.seed.pipeline,
        enrichers=config.enrichers,
        enrichment_results={
            enricher.pipeline: EnrichmentResult.success(enricher.pipeline, 1, 1)
            for enricher in config.enrichers
        },
        run_id="11111111-1111-4111-8111-111111111111",
        metadata_timestamp=timestamp,
    )

    def service(reader, storage):
        from contextlib import nullcontext

        storage.merged_write_pair_lock = MagicMock(return_value=nullcontext())
        return build_composite_merge_service(
            config=config,
            storage=storage,
            resolve_gold_schema=resolve_composite_gold_schema,
            delta_reader=reader,
            field_group_registry=None,
            cross_validator=None,
            logger=MagicMock(),
            system_columns_to_drop=CompositeSupportServicesFactory._SYSTEM_COLUMNS_TO_DROP,
            normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
            clock=FixedClock(timestamp),
        )

    table_name = config.merge.output_gold_path.replace("\\", "/").split("gold/", 1)[-1]
    original_output = AsyncMock()
    original_output.write_gold_merged.return_value = GoldWriteReceipt(
        table_name, "0.0.0", GoldWriteCategory.COMPLETE, (table_name,)
    )
    original = await service(capture, original_output).execute_request(request)
    assert original.records_merged == 3
    digest = capture.seal(required_tables=frozenset(tables))
    tables.clear()
    live.read_table.side_effect = AssertionError("Live access during offline replay")
    replay_reader = CompositeReplayInputReader(
        tmp_path / "inputs", envelope_sha256=digest
    )
    replay_output = AsyncMock()
    replay_output.write_gold_merged.return_value = (
        original_output.write_gold_merged.return_value
    )
    replay = await service(replay_reader, replay_output).execute_request(request)
    assert replay.records_merged == 3
    for layer in ("silver", "gold"):
        original_write = getattr(original_output, f"write_{layer}_merged")
        replay_write = getattr(replay_output, f"write_{layer}_merged")
        original_write.assert_awaited_once()
        replay_write.assert_awaited_once()
        if layer == "gold":
            assert original_write.call_args.args[0] == table_name
        assert replay_write.call_args == original_write.call_args
        records = replay_write.call_args.args[1]
        assert len(records) == 3
        assert {record["chembl.assay.assay_id"] for record in records} == {
            "A1",
            "A2",
            "A3",
        }
    assert live.read_table.await_count == 3


async def test_assay_replay_compares_physical_production_outputs(tmp_path, monkeypatch):
    import asyncio
    import httpx
    from click.testing import CliRunner
    from bioetl.interfaces.cli.commands.replay_assay import replay_assay_command
    from uuid import UUID
    from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
    from bioetl.composition.bootstrap.runtime.assay_replay import (
        replay_assay,
    )
    from bioetl.infrastructure.storage.composite_replay_evidence import (
        replay_artifacts,
        project_assay_replay,
    )
    from bioetl.domain.ports.noop import NoOpMetrics, NoOpTracing
    from bioetl.domain.types import RunID, RunType
    from bioetl.domain.value_objects.run_context import RunContext
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.observability.noop_logger import NoOpLogger
    from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes

    timestamp = datetime(2026, 10, 3, tzinfo=UTC)
    run_id = "11111111-1111-4111-8111-111111111111"
    config = load_composite_config("assay")
    settings = Settings.model_validate(
        {"data_dir": tmp_path / "live", "report_root": tmp_path / "reports"}
    )
    logger = NoOpLogger()
    storage = bootstrap_storage_adapter(
        run_context=RunContext(
            run_id=RunID(UUID(run_id)),
            run_type=RunType.REBUILD,
            started_at=timestamp,
            pipeline_name=config.name,
            provider="composite",
            entity="assay",
        ),
        logger=logger,
        metrics=NoOpMetrics(),
        tracing=NoOpTracing(),
        settings=settings,
    )
    tables = {
        config.seed.silver_table: pa.table(
            {
                "entity_id": ["1" * 64, "2" * 64, "3" * 64],
                "content_hash": ["a" * 64, "b" * 64, "c" * 64],
                "assay_id": ["CHEMBL1", "CHEMBL2", "CHEMBL3"],
                "cell_id": ["CHEMBL10", None, None],
                "tissue_id": [None, "CHEMBL20", None],
                "assay_type": ["B", "F", "B"],
            }
        ),
        "silver/chembl/cell_line": pa.table(
            {"cell_id": ["CHEMBL10"], "cell_name": ["Cell"]}
        ),
        "silver/chembl/tissue": pa.table(
            {"tissue_id": ["CHEMBL20"], "pref_name": ["Tissue"]}
        ),
    }
    reader, hook = prepare_assay_replay(
        config=config,
        reader=AsyncMock(read_table=AsyncMock(side_effect=lambda name: tables[name])),
        storage=storage,
        settings=settings,
        logger=logger,
    )
    merger = build_composite_merge_service(
        config=config,
        storage=storage,
        resolve_gold_schema=resolve_composite_gold_schema,
        delta_reader=reader,
        field_group_registry=None,
        cross_validator=None,
        logger=logger,
        system_columns_to_drop=CompositeSupportServicesFactory._SYSTEM_COLUMNS_TO_DROP,
        normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
        execution_hook=hook,
        clock=FixedClock(timestamp),
    )
    request = build_merge_execution_request(
        seed_table=config.seed.silver_table,
        seed_pipeline=config.seed.pipeline,
        enrichers=config.enrichers,
        enrichment_results={
            item.pipeline: EnrichmentResult.success(item.pipeline, 1, 1)
            for item in config.enrichers
        },
        run_id=run_id,
        metadata_timestamp=timestamp,
    )
    try:
        result = await merger.execute_request(request)
        assert result.records_merged == 3
    finally:
        await storage.aclose()
    run_root = settings.report_root / "pipeline" / config.name / run_id
    root = run_root / "replay"
    digest = digest_bytes((root / "parent.json").read_bytes())
    artifacts = replay_artifacts(settings.report_root, config.name, run_id)
    manifest, probe = project_assay_replay(
        run_root, run_id, {"artifacts": list(artifacts)}, {"objects": {}}
    )
    assert probe["result"] == "pass"
    assert manifest["exact_replay_supported"] is True
    tables.clear()
    monkeypatch.setattr(
        httpx.AsyncClient,
        "request",
        AsyncMock(side_effect=AssertionError("HTTP during offline replay")),
    )
    receipt = await replay_assay(root, digest, tmp_path / "standalone", logger=logger)
    assert receipt["silver_equal"] and receipt["gold_equal"]
    assert receipt["records"] == 3
    # The CLI calls asyncio.run() and needs a separate thread under WSL too.
    cli = await asyncio.get_running_loop().run_in_executor(
        None,
        CliRunner().invoke,
        replay_assay_command,
        [
            "--envelope",
            str(root / "parent.json"),
            "--sha256",
            digest,
            "--output",
            str(tmp_path / "cli-replay"),
        ],
    )
    assert cli.exit_code == 0, cli.output
    assert "Silver/Gold equal" in cli.output
    # Re-enable HTTP only for the real local production health server below.
    monkeypatch.undo()
    with monkeypatch.context() as http_patches:
        await _verify_production_http_chain(
            tmp_path, settings, run_id, artifacts, http_patches
        )
    (root / "expected/gold.arrow").unlink()
    _, probe = project_assay_replay(
        run_root, run_id, {"artifacts": list(artifacts)}, {"objects": {}}
    )
    assert probe["result"] == "fail"
    with pytest.raises(FileNotFoundError):
        await replay_assay(root, digest, tmp_path / "missing-input", logger=logger)


async def _verify_production_http_chain(
    tmp_path, settings, run_id, artifacts, monkeypatch
):
    from dataclasses import replace
    from uuid import UUID
    import httpx
    from bioetl.application.services.run_reports.writer import write_pipeline_run_report
    from bioetl.composition.bootstrap.assembly import health_server as assembly
    from bioetl.domain.control_plane import (
        ReplayCapability,
        RunInputSnapshotRef,
        RunSourceRef,
    )
    from bioetl.domain.normalization.json import stable_json_hash
    from bioetl.domain.run_reports.pipeline_report_assembly import (
        build_pipeline_run_report,
    )
    from bioetl.domain.run_reports.selected_status import DOMAINS
    from bioetl.domain.types import RunID
    from bioetl.infrastructure.control_plane.file_effective_config_artifact_store import (
        FileEffectiveConfigArtifactStore,
    )
    from bioetl.infrastructure.storage.composite_replay_bundle import (
        digest_bytes,
        implementation_fingerprint,
    )
    from bioetl.interfaces.cli.commands.domains.health import (
        server_integration_deps as cli,
    )
    from bioetl.interfaces.http._selected_run_status_cache import (
        SelectedRunStatusCache,
    )
    from bioetl.interfaces.http import run_report_ops
    from tests.unit.application.services.run_manifest_test_support import (
        RunManifestOverrides,
        make_run_manifest,
    )

    monkeypatch.setattr(assembly, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(
        run_report_ops, "_effective_root", lambda root: settings.report_root
    )
    deps = assembly.create_health_server_dependencies(
        metrics=MagicMock(),
        checkpoint_port_factory=lambda _: AsyncMock(),
        data_root=settings.data_dir,
    )
    control = settings.data_dir / "output/control"
    config = {"identity_version": "effective-config-v1", "config_data": {"limit": 100}}
    FileEffectiveConfigArtifactStore(control / "effective_config").save(
        artifact_id="assay-config",
        run_id=RunID(UUID(run_id)),
        payload={
            "artifact_id": "assay-config",
            "semantic_artifact": {"effective_execution_config": config},
        },
    )
    lock = b"locked dependency fixture"
    lock_hash = digest_bytes(lock)
    lock_path = control / "dependency_locks" / lock_hash
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(lock)
    child_artifacts = []
    identities = []
    child_paths = []
    for index, entity in enumerate(("assay", "cell_line", "tissue", "parent"), 1):
        parent = entity == "parent"
        selected_id = run_id if parent else f"00000000-0000-4000-8000-{index:012d}"
        pipeline = "composite_assay" if parent else f"chembl_{entity}"
        artifact_id = f"config-{entity}"
        FileEffectiveConfigArtifactStore(control / "effective_config").save(
            artifact_id=artifact_id,
            run_id=RunID(UUID(selected_id)),
            payload={
                "artifact_id": artifact_id,
                "semantic_artifact": {"effective_execution_config": config},
            },
        )
        bronze = settings.data_dir / f"output/bronze/chembl/{entity}/batch.jsonl"
        bronze.parent.mkdir(parents=True, exist_ok=True)
        bronze.write_bytes(b'{"saved":true}\n')
        manifest = make_run_manifest(
            run_id=RunID(UUID(selected_id)),
            limit=100,
            replay_capability=ReplayCapability.REBUILD_ONLY
            if parent
            else ReplayCapability.EXACT_REPLAY_SUPPORTED,
            source_refs=()
            if parent
            else (
                RunSourceRef(
                    provider="chembl",
                    entity=entity,
                    pipeline_name=pipeline,
                    input_snapshots=(
                        RunInputSnapshotRef(
                            snapshot_id="batch",
                            content_hash=digest_bytes(bronze.read_bytes()),
                            immutable_uri="bronze://batch.jsonl",
                        ),
                    ),
                ),
            ),
            overrides=RunManifestOverrides(
                pipeline_name=pipeline,
                provider="composite" if parent else "chembl",
                effective_config_hash=stable_json_hash(config),
                effective_config_artifact_id=artifact_id,
                dependency_lock_hash="sha256:" + lock_hash,
            ),
        )
        manifest = replace(manifest, manifest_id=f"manifest-{entity}", entity=entity)
        deps.run_manifest_port.save(manifest)
        draft = build_pipeline_run_report(
            identity={
                "pipeline_name": pipeline,
                "run_id": selected_id,
                "manifest_id": manifest.manifest_id,
                "status": "success",
                "run_type": "incremental",
                "started_at": "2026-10-03T00:00:00+00:00",
                "completed_at": "2026-10-03T00:01:00+00:00",
            },
            metrics={},
        )
        report = replace(
            draft,
            observations={
                name: {"verdict": "OK", "reason": "checked", "facts": {}}
                for name in DOMAINS[1:]
            },
            artifacts=tuple(child_artifacts) + artifacts if parent else (),
        )
        path = write_pipeline_run_report(
            report, root=settings.report_root, store=deps.run_report_store
        ).json_path
        if not parent:
            child_paths.append(path)
            child_artifacts.append(
                {
                    "kind": "composite_child_run_report",
                    "pipeline_name": pipeline,
                    "run_id": selected_id,
                    "manifest_id": manifest.manifest_id,
                    "ref": f"pipeline/{pipeline}/{selected_id}/pipeline-run-report.json",
                    "sha256": canonical_report_sha256(
                        json.loads(path.read_text(encoding="utf-8"))
                    ),
                }
            )
        identities.append((pipeline, selected_id))
    server = cli.build_health_server(
        host="127.0.0.1", port=0, deps=deps, quarantine_service=None
    )
    # The source tree is fixed across this test's cold HTTP reads.
    fingerprint = implementation_fingerprint()
    monkeypatch.setattr(
        "bioetl.infrastructure.storage.composite_replay_bundle.implementation_fingerprint",
        lambda: fingerprint,
    )
    # Keep unrelated recent-run catalog scans out of the selected-run HTTP check.
    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.run_periodic_run_explorer_snapshot",
        AsyncMock(return_value=None),
    )
    await server.start()
    try:
        port = server._server.sockets[0].getsockname()[1]
        # Evidence reads can take longer on WSL-mounted source trees.
        timeout = httpx.Timeout(5.0, read=30.0)
        async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
            for pipeline, selected_id in identities:
                response = await client.get(
                    f"http://127.0.0.1:{port}/ops/observability/selected-run-status",
                    params={"pipeline": pipeline, "run_id": selected_id},
                )
                response.raise_for_status()
                status = response.json()
                assert status["replay_readiness"][0]["verdict"] == "READY", status[
                    "replay_readiness"
                ][0]["explanation"]
                assert status["verdict"] == "OK", status
                assert status["evidence_completeness"] == "COMPLETE", status
            for path in child_paths:
                original = path.read_bytes()
                path.write_bytes(b"corrupted child")
                # Force a cold read: this contract checks integrity projection,
                # while the selected-run cache intentionally serves snapshots
                # for its configured TTL.
                server._selected_run_status_cache = SelectedRunStatusCache()
                response = await client.get(
                    f"http://127.0.0.1:{port}/ops/observability/selected-run-status",
                    params={"pipeline": "composite_assay", "run_id": run_id},
                )
                assert response.json()["replay_readiness"][0]["verdict"] == "BLOCKED"
                path.write_bytes(original)
    finally:
        await server.stop()


def _target_v33_replay_inputs(profile_sha256):
    from bioetl.domain.composite.enriched_target_features import (
        TARGET_CLASSIFICATION_V33_FIELDS,
    )

    seed = {
        "entity_id": "1" * 64,
        "content_hash": "a" * 64,
        "target_id": "CHEMBL1",
        "pref_name": "known enzyme",
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "taxonomy_id": "9606",
        **dict.fromkeys(TARGET_CLASSIFICATION_V33_FIELDS, "stale"),
        "target_class_profile_sha256": profile_sha256,
    }
    return {
        "silver/chembl/target": seed,
        "silver/chembl/target_protein_classification": {
            "target_id": "CHEMBL1",
            "content_hash": "b" * 64,
            "classification_status": "resolved",
            "protein_class_id": "1",
            "canonical_l1": "enzyme",
            "l1_counts_for_target_type": True,
            "l1_mapping_version": "captured-v1",
        },
        "silver/uniprot/idmapping": {
            "target_id": "CHEMBL1",
            "uniprot_accession": "P12345",
            "mapping_status": "found",
            "content_hash": "c" * 64,
        },
        "silver/uniprot/protein": {
            "accession": "P12345",
            "protein_ec_numbers": '["3.4.21.5"]',
            "content_hash": "d" * 64,
        },
    }


def _assert_target_v33_replay(
    silver, gold, trace, classifier_config, run_id, timestamp
):
    from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
    from bioetl.infrastructure.storage.target_migration_composite_validation import (
        validate_composite_target_v33_classifier_replay,
        validate_composite_target_v33_silver_hashes,
    )

    assert len(silver) == len(gold) == len(trace.classifier_inputs) == 1
    item = trace.classifier_inputs[0]
    assert trace.run_id == run_id
    assert trace.started_at == timestamp.isoformat()
    assert json.loads(item.business_data["target_ec_numbers"]) == ["3.4.21.5"]
    assert any(
        origin["feature_id"] == "ec"
        and origin["source_pipeline"] == "uniprot_protein"
        and origin["present"]
        for origin in item.business_data["feature_origins"]
    )
    profile_config = classifier_config.target_classification
    profile = load_profile(
        Path(profile_config.snapshot_manifest),
        profile_config.snapshot_manifest_sha256,
    )
    assert profile.classification_schema_version == "3.3.0"
    validate_composite_target_v33_classifier_replay(
        silver,
        trace.classifier_inputs,
        profile=profile,
        run_id=trace.run_id,
        run_started_at=trace.started_at,
    )
    validate_composite_target_v33_silver_hashes(
        trace.pre_classification.to_dicts(),
        trace.sealed_before_hash.to_dicts(),
        silver,
    )
    assert "description" not in trace.pre_classification.columns
    sealed = trace.sealed_before_hash.to_dicts()[0]
    assert sealed["description"] is silver[0]["description"] is None
    assert type(sealed["taxonomy_id"]) is type(silver[0]["taxonomy_id"]) is float
    assert sealed["taxonomy_id"] == silver[0]["taxonomy_id"] == 9606.0
    assert (
        sealed["target_id"]
        == silver[0]["target_id"]
        == gold[0]["target_id"]
        == "CHEMBL1"
    )
    assert silver[0]["iuphar_family_id"] == gold[0]["iuphar_family_id"] == "1"
    assert (
        silver[0]["iuphar_family_name"]
        == gold[0]["iuphar_family_name"]
        == "synthetic family"
    )
    assert silver[0]["iuphar_type_name"] is None
    assert silver[0]["iuphar_type_index"] is None
    with pytest.raises(ValueError, match="classifier replay differs: iuphar_family_id"):
        validate_composite_target_v33_classifier_replay(
            [{**silver[0], "iuphar_family_id": "forged"}],
            [item],
            profile=profile,
            run_id=run_id,
            run_started_at=trace.started_at,
        )
    with pytest.raises(ValueError, match="source hash binding differs"):
        validate_composite_target_v33_silver_hashes(
            trace.pre_classification.to_dicts(),
            trace.sealed_before_hash.to_dicts(),
            [{**silver[0], "_target_classification_source_hash": "b" * 64}],
        )


def _target_v33_replay_config():
    from dataclasses import replace

    config = load_composite_config("target")
    return replace(
        config,
        gold_contract_version="1.2.0",
        merge=replace(
            config.merge,
            field_mappings={
                **config.merge.field_mappings,
                "chembl.target.taxonomy_id": "taxonomy_id",
            },
        ),
    )


async def test_target_v33_replay_validates_real_join_and_physical_outputs(
    tmp_path, monkeypatch
):
    """Replay checks consume the actual post-join inputs and persisted Silver.

    All data and the acceptance receipt are synthetic; this is not a migration
    admission, production rehearsal, or biological qualification.
    """
    from uuid import UUID

    from deltalake import DeltaTable, write_deltalake

    from bioetl.application.composite.helpers.replay_context import (
        output_table_name,
        required_replay_tables,
    )
    from bioetl.application.composite.helpers.target_classification_replay import (
        CompositeTargetReplayRecorder,
    )
    from bioetl.application.services.target_runtime.scope import (
        bind_target_classification_dependency,
        reset_target_classification_dependency,
    )
    from bioetl.composition.bootstrap.assembly.storage import bootstrap_storage_adapter
    from bioetl.composition.bootstrap.runtime.composite_support_helpers import (
        _load_field_group_registry,
    )
    from bioetl.composition.runtime_builders.config_access import load_pipeline_config
    from bioetl.domain.composite.enriched_target_features import (
        composite_classification_run_id,
    )
    from bioetl.domain.composite.result import DependencyResult, DependencyStatus
    from bioetl.domain.mapping import protein_class_target_type as mapping
    from bioetl.domain.ports.noop import NoOpMetrics, NoOpTracing
    from bioetl.domain.types import RunID, RunType
    from bioetl.domain.value_objects.run_context import RunContext
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.observability.noop_logger import NoOpLogger
    from bioetl.infrastructure.storage.delta_reader import DeltaReader
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.infrastructure.adapters.iuphar.test_exact_scope_bundle import (
        _fixture as synthetic_v33_fixture,
    )

    config = _target_v33_replay_config()
    profile_root, _, profile_document, _ = synthetic_v33_fixture(
        tmp_path / "classifier"
    )
    profile_path = profile_root / "v33-profile.json"
    profile_sha256 = write_fixture_json(profile_path, profile_document)
    classifier_config = load_pipeline_config("chembl_target")
    payload = classifier_config.model_dump(exclude_defaults=True)
    payload["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": str(profile_path),
        "snapshot_manifest_sha256": profile_sha256,
    }
    classifier_config = type(classifier_config).model_validate(payload)
    _pin_synthetic_admission(tmp_path, monkeypatch, classifier_config, config)
    token = bind_target_classification_dependency(
        {"target_config": classifier_config.model_dump(mode="json")}
    )
    try:
        monkeypatch.setattr(
            mapping,
            "_mapping_data",
            mapping.ProteinClassTargetTypeMappingData(
                "captured-v1",
                (mapping.ProteinClassTopLevelMappingEntry("enzyme", "enzyme", True),),
            ),
        )
        timestamp = datetime(2026, 10, 3, tzinfo=UTC)
        run_id = "22222222-2222-4222-8222-222222222222"
        logger = NoOpLogger()
        source = tmp_path / "source"
        inputs = _target_v33_replay_inputs(profile_sha256)
        for table, row in inputs.items():
            write_deltalake(source / table, pa.Table.from_pylist([row]))
        successful = {
            "chembl_target_protein_classification",
            "uniprot_idmapping",
            "uniprot_protein",
        }
        dependencies = {
            dep.pipeline: (
                DependencyResult.success(dep.pipeline, 1, 1)
                if dep.pipeline in successful
                else DependencyResult(dep.pipeline, DependencyStatus.FAILED)
            )
            for dep in config.dependencies
        }
        merge_request = build_merge_execution_request(
            seed_table=config.seed.silver_table,
            seed_pipeline=config.seed.pipeline,
            enrichers=config.enrichers,
            enrichment_results={},
            dependencies=config.dependencies,
            dependency_results=dependencies,
            run_id=run_id,
            metadata_timestamp=timestamp,
        )
        required = required_replay_tables(merge_request)
        assert required == set(inputs)
        capture_root = tmp_path / "captured"
        capture = CompositeInputCapture(capture_root, DeltaReader(source, logger))
        for table in sorted(required):
            await capture.read_table(table)
        digest = capture.seal(required_tables=required)
        reader = CompositeReplayInputReader(capture_root, envelope_sha256=digest)
        reader.validate_required_tables(required)
        settings = Settings.model_validate(
            {"data_dir": tmp_path / "output", "report_root": tmp_path / "reports"}
        )
        storage = bootstrap_storage_adapter(
            run_context=RunContext(
                run_id=RunID(UUID(run_id)),
                run_type=RunType.REBUILD,
                started_at=timestamp,
                pipeline_name=config.name,
                provider="composite",
                entity="target",
            ),
            logger=logger,
            metrics=NoOpMetrics(),
            tracing=NoOpTracing(),
            settings=settings,
        )
        try:
            capture = CompositeTargetReplayRecorder(max_rows=1)
            with pytest.raises(ValueError, match="capture is incomplete"):
                capture.snapshot()
            field_groups = _load_field_group_registry(config.name, logger)
            reader, replay_hook = prepare_assay_replay(
                config=config,
                reader=reader,
                storage=storage,
                settings=settings,
                logger=logger,
                field_group_registry=field_groups,
            )
            merger = build_composite_merge_service(
                config=config,
                storage=storage,
                resolve_gold_schema=resolve_composite_gold_schema,
                delta_reader=reader,
                classification=CompositeTargetClassificationContext(
                    settings=settings, capture=capture
                ),
                field_group_registry=field_groups,
                cross_validator=None,
                logger=logger,
                system_columns_to_drop=CompositeSupportServicesFactory._SYSTEM_COLUMNS_TO_DROP,
                normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
                execution_hook=replay_hook,
                clock=FixedClock(timestamp),
            )
            stage = merger._target_classification_stage
            assert stage is not None
            result = await merger.execute_request(merge_request)
            assert result.records_merged == 1
            trace = capture.snapshot()
            silver_path = storage.get_table_path(
                output_table_name(config.merge.output_silver_path, "silver"),
                layer="silver",
            )
            gold_path = storage.get_table_path(
                output_table_name(config.merge.output_gold_path, "gold"), layer="gold"
            )
            silver = DeltaTable(str(silver_path)).to_pyarrow_table().to_pylist()
            gold = DeltaTable(str(gold_path)).to_pyarrow_table().to_pylist()
            _assert_target_v33_replay(
                silver, gold, trace, classifier_config, run_id, timestamp
            )
            manifest = (
                stage._session.evidence._run_root(
                    composite_classification_run_id(run_id)
                )
                / "manifest.json"
            )
            assert json.loads(manifest.read_bytes())["status"] == "complete"
            replay_root = (
                settings.report_root / "pipeline" / config.name / run_id / "replay"
            )
            await _assert_composite_rehearsal_candidates(
                tmp_path,
                profile_path,
                profile_sha256,
                trace,
                silver_path,
                gold_path,
                replay_root,
                monkeypatch,
            )
        finally:
            await storage.aclose()
    finally:
        reset_target_classification_dependency(token)


async def _assert_composite_rehearsal_candidates(
    workspace,
    profile_path,
    profile_sha256,
    trace,
    silver_path,
    gold_path,
    replay_root,
    monkeypatch,
):
    """Materialize captured V33 rows without losing earlier Delta versions."""
    import asyncio
    from contextvars import copy_context
    from dataclasses import asdict

    import yaml
    from deltalake import DeltaTable, write_deltalake

    from bioetl.composition.bootstrap.cli.metrics import (
        build_target_rehearsal_from_replay,
    )
    from bioetl.domain.composite.enriched_target_features import (
        target_classification_fields_for_version,
    )
    from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
        _tree_hashes,
        sha256_file,
    )
    from bioetl.infrastructure.storage.target_composite_rehearsal_candidates import (
        CompositeTargetRehearsalReplay,
        build_composite_target_rehearsal_candidates,
    )
    from bioetl.infrastructure.storage.target_deployment_binding import (
        TargetDeploymentBinding,
    )

    root = workspace / "reports/local/candidate-build"
    root.mkdir(parents=True)
    paths = TargetMigrationPaths(
        workspace=workspace,
        silver=root / "target-silver",
        gold=root / "target-gold",
        assay=root / "assay",
        config=root / "target.yaml",
        candidate_silver=root / "candidate-target-silver",
        candidate_gold=root / "candidate-target-gold",
        candidate_config=root / "candidate-target.yaml",
        backup=root / "backup",
        composite_silver=root / "composite-silver",
        composite_gold=root / "composite-gold",
        candidate_composite_silver=root / "candidate-composite-silver",
        candidate_composite_gold=root / "candidate-composite-gold",
        composite_config=root / "composite.yaml",
        candidate_composite_config=root / "candidate-composite.yaml",
    )
    config = {"pipeline": {"target_classification": {"mode": "off"}}}
    paths.config.write_text(yaml.safe_dump(config), encoding="utf-8")
    config["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": profile_path.relative_to(workspace).as_posix(),
        "snapshot_manifest_sha256": profile_sha256,
    }
    paths.candidate_config.write_text(yaml.safe_dump(config), encoding="utf-8")
    paths.composite_config.write_text("composite: synthetic\n", encoding="utf-8")
    paths.candidate_composite_config.write_text(
        "composite: candidate\n", encoding="utf-8"
    )
    binding = TargetDeploymentBinding(
        config_path=str(paths.config),
        original_config_sha256=sha256_file(paths.config),
        deployment_config_sha256=sha256_file(paths.candidate_config),
        silver_path=str(paths.silver),
        gold_path=str(paths.gold),
        profile_sha256=profile_sha256,
        settings_sha256="synthetic",
        role="rehearsal",
        rehearsal_root=str(root),
        approved_workspace=str(workspace),
        composite_silver_path=str(paths.composite_silver),
        composite_gold_path=str(paths.composite_gold),
        composite_config_path=str(paths.composite_config),
        composite_config_sha256=sha256_file(paths.composite_config),
        candidate_composite_config_sha256=sha256_file(paths.candidate_composite_config),
    )
    silver = DeltaTable(str(silver_path)).to_pyarrow_table()
    gold = DeltaTable(str(gold_path)).to_pyarrow_table()
    added = {
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    }
    for source, table in (
        (paths.composite_silver, silver),
        (paths.composite_gold, gold),
    ):
        assert source is not None
        previous = table.drop([name for name in table.column_names if name in added])
        if source == paths.composite_gold:
            row = previous.to_pylist()[0]
            previous = pa.Table.from_pylist(
                [
                    {**row, "_version": 1, "_is_current": False},
                    {**row, "_version": 2, "_is_current": True},
                ],
                schema=previous.schema.append(pa.field("_version", pa.int64())).append(
                    pa.field("_is_current", pa.bool_())
                ),
            )
        write_deltalake(str(source), previous)
        write_deltalake(str(source), previous, mode="overwrite")
    seed = silver.to_pylist()[0]
    target = {
        "entity_id": seed["entity_id"],
        "target_id": seed["chembl.target.target_id"],
        **{
            field: seed.get(f"chembl.target.{field}", "synthetic")
            for field in target_classification_fields_for_version("3.3.0")
        },
    }
    target["target_class_profile_sha256"] = profile_sha256
    write_deltalake(str(paths.candidate_silver), pa.Table.from_pylist([target]))
    replay = CompositeTargetRehearsalReplay(
        silver=silver.to_pylist(),
        gold=gold.to_pylist(),
        classifier_inputs=trace.classifier_inputs,
        pre_classification=trace.pre_classification.to_dicts(),
        sealed_before_hash=trace.sealed_before_hash.to_dicts(),
        run_id=trace.run_id,
        run_started_at=trace.started_at,
    )
    originals = {
        name: _tree_hashes(getattr(paths, name))
        for name in ("composite_silver", "composite_gold")
    }
    from dataclasses import replace

    forged = replace(replay, silver=[{**replay.silver[0], "iuphar_family_id": "wrong"}])
    with pytest.raises(ValueError, match="classifier replay differs"):
        build_composite_target_rehearsal_candidates(paths, binding, forged)
    forged = replace(replay, silver=[{**replay.silver[0], "content_hash": "f" * 64}])
    with pytest.raises(ValueError, match="content hash verification failed"):
        build_composite_target_rehearsal_candidates(paths, binding, forged)
    forged = replace(replay, gold=[{**replay.gold[0], "iuphar_family_id": "wrong"}])
    with pytest.raises(ValueError, match="Silver/Gold classification differs"):
        build_composite_target_rehearsal_candidates(paths, binding, forged)
    with pytest.raises(ValueError, match="restricted to rehearsal"):
        build_composite_target_rehearsal_candidates(
            paths, replace(binding, role="deployment"), replay
        )
    with pytest.raises(ValueError, match="workspace differs"):
        build_composite_target_rehearsal_candidates(
            paths, replace(binding, approved_workspace=str(root)), replay
        )
    assert not paths.candidate_composite_silver.exists()
    digest = digest_bytes((replay_root / "parent.json").read_bytes())
    with pytest.raises(ValueError, match="overlaps a migration resource"):
        await build_target_rehearsal_from_replay(
            replay_root,
            digest,
            paths.candidate_composite_silver,
            paths=paths,
            deployment=binding,
            max_rows=1,
        )
    with pytest.raises(ValueError, match="digest_mismatch"):
        await build_target_rehearsal_from_replay(
            replay_root,
            "0" * 64,
            root / "bad-replay",
            paths=paths,
            deployment=binding,
            max_rows=1,
        )
    assert not paths.candidate_composite_silver.exists()
    # Exercise the CLI through the real replay and Delta builder. This fixture
    # supplies a synthetic binding; real binding admission is tested separately.
    from scripts.ops import target_classification_migration as cli

    plan = root / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "paths": {name: str(value) for name, value in asdict(paths).items()},
                "source_profile": "V31",
                "destination_profile": "V33",
            }
        )
    )
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: workspace / "configs")
    monkeypatch.setattr(cli, "bind_target_rehearsal", lambda *args, **kwargs: binding)
    assert (
        await asyncio.get_running_loop().run_in_executor(
            None,
            copy_context().run,
            cli.main,
            [
                "rehearsal-build-composite",
                "--plan",
                str(plan),
                "--rehearsal-root",
                str(root),
                "--rehearsal-configs",
                str(root / "configs"),
                "--rehearsal-data",
                str(root / "data"),
                "--replay-bundle",
                str(replay_root),
                "--replay-sha256",
                digest,
                "--max-replay-rows",
                "1",
                "--output",
                str(root / "verified-replay"),
            ],
        )
        == 0
    )
    receipt = json.loads((root / "verified-replay/verification.json").read_text())
    assert receipt["silver_equal"] is True
    assert receipt["gold_equal"] is True
    with pytest.raises(ValueError, match="destination already exists"):
        build_composite_target_rehearsal_candidates(paths, binding, replay)
    for name in ("composite_silver", "composite_gold"):
        source, candidate = getattr(paths, name), getattr(paths, "candidate_" + name)
        original, built = DeltaTable(str(source)), DeltaTable(str(candidate))
        assert built.metadata().id == original.metadata().id
        assert built.version() == original.version() + 1
        assert (
            DeltaTable(str(candidate), version=0)
            .to_pyarrow_table()
            .equals(DeltaTable(str(source), version=0).to_pyarrow_table())
        )
        assert _tree_hashes(source) == originals[name]
    rows = (
        DeltaTable(str(paths.candidate_composite_gold)).to_pyarrow_table().to_pylist()
    )
    closed = next(row for row in rows if row["_is_current"] is False)
    current = next(row for row in rows if row["_is_current"] is True)
    assert closed["iuphar_family_id"] is None
    assert current["iuphar_family_id"] == "1"


@pytest.mark.parametrize("remove_table", [False, True], ids=["undeclared", "missing"])
async def test_target_replay_rejects_request_with_unbound_successful_dependency(
    tmp_path, monkeypatch, request, remove_table
):
    """An internally valid snapshot must still cover the restored merge request."""
    from bioetl.composition.bootstrap.runtime.assay_replay import replay_assay
    from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes

    with monkeypatch.context() as scoped:
        await _replay_family(
            tmp_path, "target", scoped, request, False, False, gold_version="1.2.0"
        )
    root = tmp_path / "relocated-replay"
    inputs_path = root / "inputs" / "inputs.json"
    inputs = json.loads(inputs_path.read_bytes())
    table = "silver/chembl/target_protein_classification"
    removed = next(entry for entry in inputs["inputs"] if entry["table"] == table)
    if remove_table:
        inputs["inputs"].remove(removed)
    inputs["required_tables"].remove(table)
    inputs_path.write_bytes(json.dumps(inputs).encode())
    input_digest = digest_bytes(inputs_path.read_bytes())
    parent_path = root / "parent.json"
    parent = json.loads(parent_path.read_bytes())
    parent["input_snapshot_fingerprint"] = input_digest
    parent["objects"]["inputs/inputs.json"] = input_digest
    if remove_table:
        del parent["objects"]["inputs/" + removed["file"]]
    parent_path.write_bytes(json.dumps(parent).encode())
    destination = tmp_path / "incomplete-replay"
    with pytest.raises(ValueError, match="composite_replay_required_tables_mismatch"):
        await replay_assay(root, digest_bytes(parent_path.read_bytes()), destination)
    assert not destination.exists()
