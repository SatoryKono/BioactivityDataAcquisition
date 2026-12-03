"""ADR-062: Re-execute the assay merge from sealed inputs with live reads disabled."""

from __future__ import annotations

from bioetl.composition.bootstrap.runtime.assay_replay_capture import (
    prepare_assay_replay,
)

from bioetl.domain.types.gold_contracts import GoldWriteReceipt, GoldWriteCategory
from datetime import UTC, datetime
import hashlib
from os.path import relpath
from pathlib import Path
from shutil import copytree, rmtree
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
    root,
    monkeypatch,
    *,
    mode="shadow",
    table_contract=None,
    candidate_v33=False,
    candidate_source=None,
):
    from bioetl.composition.bootstrap.assembly import target_classification_runtime
    from tests.helpers.iuphar_snapshot import (
        synthetic_reference_receipt,
        synthetic_snapshot_bundle,
        write_fixture_json,
    )

    if candidate_v33 and candidate_source is not None:
        copytree(candidate_source, root)
        profile_path = root / "bundle" / "enrich-profile.json"
        profile_hash = hashlib.sha256(profile_path.read_bytes()).hexdigest()
    elif candidate_v33:
        profile_path, profile_hash = _candidate_v33_profile(root)
    else:
        snapshot, bundle = synthetic_snapshot_bundle(root)
        profile_path = snapshot / "profile.json"
        profile_hash = bundle.profile_sha256
    if mode == "enrich" and not candidate_v33:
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


def _candidate_v33_profile(root):
    """Real source-bound candidate with a synthetic receipt, not qualification."""
    from bioetl.infrastructure.adapters.iuphar import load_extended_candidate
    from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import (
        load_source_evidence,
    )
    from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
        EXTENDED_PROFILE_VERSIONS,
        acceptance_contract,
    )
    from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
        compile_extended_snapshot_bundle,
        publish_extended_snapshot_bundle,
    )
    from iuphar_target_class.stage0.io import canonical_json_bytes
    from tests.helpers.iuphar_snapshot import (
        synthetic_reference_receipt,
        write_fixture_json,
    )

    repository = Path(__file__).resolve().parents[3]
    release = repository / "configs/reference/iuphar/2026.3.1"
    review = repository / "configs/reference/iuphar/extended-v1"
    base = json.loads((release / "snapshot.json").read_bytes())
    acquisition, coverage = base["acquisition"], base["coverage"]
    evidence = load_source_evidence(
        release / acquisition["path"],
        acquisition["sha256"],
        release / coverage["path"],
        coverage["sha256"],
    )
    policy = json.loads((review / "admission-policy.json").read_bytes())
    policy.update(
        status="APPROVED",
        reviewer="owner decision p.302: https://github.com/SatoryKono/"
        "BioactivityDataAcquisition/issues/13518#issuecomment-7345174774",
    )
    names = ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=(review / "ex011-three-seeds-reviewed.json").read_bytes(),
        admission_policy=canonical_json_bytes(policy),
        supplemental_csvs={
            name: (release / "sources/reviewed" / name).read_bytes() for name in names
        },
    )
    output = root / "bundle"
    publish_extended_snapshot_bundle(bundle, output)
    candidate = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    reference_hash = write_fixture_json(
        output / "reference.json",
        {
            "artifact": "bioetl_iuphar_exact_scope_reference",
            "schema_version": 2,
            "snapshot_id": candidate.base.snapshot.snapshot_id,
            "snapshot_manifest_sha256": candidate.base.snapshot_manifest_sha256,
            "candidate": {"path": "profile.json", "sha256": bundle.profile_sha256},
        },
    )
    receipt = synthetic_reference_receipt(
        candidate.base.snapshot_manifest_sha256, root=output / "fixture-proof"
    )
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    receipt.update(dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)))
    receipt["reference_bundle_sha256"] = reference_hash
    contract = acceptance_contract(2, EXTENDED_PROFILE_VERSIONS)
    receipt["checks"].update(dict.fromkeys(contract.required_checks, "PASS"))
    receipt["capabilities"] = sorted(contract.capabilities)
    receipt_hash = write_fixture_json(output / "synthetic-acceptance.json", receipt)
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 3,
        "snapshot": {
            "path": "base-snapshot.json",
            "sha256": candidate.base.snapshot_manifest_sha256,
        },
        "reference_bundle": {"path": "reference.json", "sha256": reference_hash},
        "acceptance": {"path": "synthetic-acceptance.json", "sha256": receipt_hash},
        **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
    }
    profile_path = output / "enrich-profile.json"
    return profile_path, write_fixture_json(profile_path, profile)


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
    await _replay_family(
        tmp_path, family, monkeypatch, request, relative_capture, relative_replay
    )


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
    candidate_v33=False,
    candidate_source=None,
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
        classifier_config = _activate_target_classifier(
            classifier_root,
            monkeypatch,
            mode=mode,
            table_contract=table_contract,
            candidate_v33=candidate_v33,
            candidate_source=candidate_source,
        )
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
    if candidate_v33:
        record.update(
            taxonomy_id=9606,
            gene_symbol="EGFR",
            component_accessions='["P00533"]',
        )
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
        classification_settings=settings,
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
            if candidate_v33:
                gold_row = DeltaTable(str(gold)).to_pyarrow_table().to_pylist()[0]
                assert (gold_row["iuphar_target_id"], gold_row["iuphar_family_id"]) == (
                    "1797",
                    "320",
                )
                assert gold_row["iuphar_family_name"] == (
                    "Type I RTKs: ErbB (epidermal growth factor) receptor family"
                )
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
            assert DeltaTable(str(gold)).version() == before
        finally:
            await storage.aclose()
            if family == "target":
                reset_target_classification_dependency(token)
        return None
    try:
        result = await merger.execute_request(request)
        assert result.records_merged == 1
        if candidate_v33:
            evidence = merger._target_classification_stage._session.evidence
            manifest = (
                evidence._run_root(f"{run_id}.composite-target-classification")
                / "manifest.json"
            )
            assert json.loads(manifest.read_bytes())["status"] == "complete"
            assert json.loads(manifest.read_bytes())["row_count"] == 1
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
    receipt = await replay_assay(root, digest, replay_root / "offline")
    assert receipt["silver_equal"] is True and receipt["gold_equal"] is True
    assert receipt["records"] == 1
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
        assert silver_row["target_classification_owner"] is not None
        if table_contract == "3.3.0":
            values = {
                field: silver_row[field] for field in TARGET_CLASSIFICATION_V33_FIELDS
            }
            if candidate_v33:
                assert silver_row["iuphar_target_id"] == "1797"
                assert values["iuphar_family_id"] == "320"
                assert values["iuphar_family_name"] is not None
            else:
                assert all(value is None for value in values.values()), values
        if gold_version is not None:
            gold_path = storage.get_table_path(
                output_table_name(config.merge.output_gold_path, "gold"),
                layer="gold",
            )
            gold_table = DeltaTable(str(gold_path)).to_pyarrow_table()
            gold_columns = set(gold_table.column_names)
            classification_fields = set(COMPOSITE_CLASSIFICATION_V12_FIELDS)
            if gold_version == "1.2.0":
                assert classification_fields <= gold_columns
                if table_contract == "3.3.0":
                    gold_row = gold_table.to_pylist()[0]
                    assert all(
                        gold_row[field] == silver_row[field]
                        for field in TARGET_CLASSIFICATION_V33_FIELDS
                    )
            else:
                assert set(TARGET_CLASSIFICATION_FIELDS) <= gold_columns
                assert gold_columns.isdisjoint(TARGET_CLASSIFICATION_V33_FIELDS)
            if mode == "enrich":
                assert gold_table.to_pylist()[0]["target_class_profile_sha256"]
        return silver_row["content_hash"]


async def test_target_production_replay_preserves_upstream_digest_sensitivity(
    tmp_path, monkeypatch, request
):
    hashes = []
    for source_hash in ("a" * 64, "b" * 64):
        with monkeypatch.context() as scoped:
            hashes.append(
                await _replay_family(
                    tmp_path / source_hash[0],
                    "target",
                    scoped,
                    request,
                    False,
                    False,
                    source_hash,
                )
            )
    assert hashes[0] != hashes[1]


async def test_target_replay_across_gold_contract_projections(
    tmp_path, monkeypatch, request
):
    hashes = []
    for version in ("1.1.0", "1.2.0"):
        with monkeypatch.context() as scoped:
            hashes.append(
                await _replay_family(
                    tmp_path / version,
                    "target",
                    scoped,
                    request,
                    False,
                    False,
                    gold_version=version,
                )
            )
    assert hashes[0] == hashes[1]


@pytest.mark.parametrize(
    ("mode", "table_contract"), [("shadow", None), ("enrich", "3.3.0")]
)
async def test_target_merge_gold_survives_evidence_failure(
    tmp_path, monkeypatch, request, mode, table_contract
):
    await _replay_family(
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


async def test_target_candidate_v33_recovers_evidence_after_gold_write(
    tmp_path, monkeypatch, request
):
    """A source-bound candidate exercises recovery with a synthetic receipt."""
    await _replay_family(
        tmp_path,
        "target",
        monkeypatch,
        request,
        False,
        False,
        gold_version="1.2.0",
        evidence_failure=True,
        mode="enrich",
        table_contract="3.3.0",
        candidate_v33=True,
    )


async def test_target_enrich_replay_with_gold_v120(tmp_path, monkeypatch, request):
    await _replay_family(
        tmp_path,
        "target",
        monkeypatch,
        request,
        False,
        False,
        gold_version="1.2.0",
        mode="enrich",
    )


async def test_target_v33_enrich_replay_seals_stale_values(
    tmp_path, monkeypatch, request
):
    """Synthetic V33 exercises the physical path, not biological qualification."""
    await _replay_family(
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


@pytest.mark.timeout(240)
async def test_target_candidate_v33_merge_evidence_and_offline_replay(
    tmp_path, monkeypatch, request
):
    """Compare both Gold projections using one source-bound test profile.

    The receipt is synthetic, so this is engineering evidence, not admission.
    """
    source = tmp_path / "shared-classifier"
    _candidate_v33_profile(source)
    hashes = []
    for version, source_hash in (
        ("1.1.0", "a" * 64),
        ("1.2.0", "a" * 64),
        ("1.2.0", "b" * 64),
    ):
        with monkeypatch.context() as scoped:
            hashes.append(
                await _replay_family(
                    tmp_path / f"{version}-{source_hash[0]}",
                    "target",
                    scoped,
                    request,
                    False,
                    False,
                    source_hash,
                    gold_version=version,
                    mode="enrich",
                    table_contract="3.3.0",
                    candidate_v33=True,
                    candidate_source=source,
                )
            )
    assert hashes[0] == hashes[1]
    assert hashes[1] != hashes[2]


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
    cli = await asyncio.to_thread(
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
    await _verify_production_http_chain(
        tmp_path, settings, run_id, artifacts, monkeypatch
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
    from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes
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
    await server.start()
    try:
        port = server._server.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(trust_env=False) as client:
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
