"""Physical recovery of a short ChEMBL page at the Bronze commit boundary."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import zstandard as zstd
from deltalake import DeltaTable

from bioetl.application.core.data_sources.filtered import FilteredDataSource
from bioetl.application.services.execution._pipeline_runner_support import (
    build_pipeline_run_result,
    finalize_pipeline_run_report,
)
from bioetl.application.services.execution.pipeline_run_execution_service import (
    PipelineRunExecutionService,
)
from bioetl.composition.factories.pipeline.registry import (
    chembl_target_component_factory,
)
from bioetl.composition.factories.pipeline.runner import MetricsExtractor
from bioetl.domain.exceptions import ServiceUnavailableError
from bioetl.domain.exceptions.network.service import ProviderRequestFailure
from bioetl.domain.filtering import InputFilterConfig
from bioetl.domain.ports import HealthCheckResult
from bioetl.domain.ports.runtime.runner import (
    PipelineControlPlaneArtifacts,
    PipelineCreateRunnerRequest,
)
from bioetl.domain.types import HealthStatus
from bioetl.infrastructure.config.pipeline_config_api import load_pipeline_config
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.run_report_store_adapter import (
    FileRunReportStoreAdapter,
)
from tests.helpers.clock import FIXED_TEST_TIME, fixed_test_clock
from tests.helpers.deterministic_ids import deterministic_run_uuid
from tests.integration.pipelines.base import IntegrationPipelineTestCase
from tests.integration.pipelines.observability import build_test_observability_bundle

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_PIPELINE = "chembl_target_component"
_IDS = tuple(str(i) for i in range(1, 821))


def _row(key: int):
    return {
        "component_id": key,
        "component_type": "PROTEIN",
        "accession": f"P{key:05d}",
        "description": f"component {key}",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "protein_classifications": [],
        "target_component_synonyms": [],
        "target_component_xrefs": [],
    }


def _page_reader(interrupt):
    async def read_page(_url, params, entity_type):
        assert entity_type == "target_component"
        ids = list(map(int, params["component_id__in"].split(",")))
        assert len(ids) == 20
        if ids[0] == 801 and interrupt:
            error = ServiceUnavailableError("ChEMBL unavailable", service_name="chembl")
            error.request_failure = ProviderRequestFailure(
                terminal_reason="circuit_open",
                requests_sent=3,
                retries_scheduled=2,
                last_http_status=504,
                circuit_state="OPEN",
                circuit_cooldown_seconds=3000,
            )
            raise error
        return [_row(key) for key in ids if key not in (799, 800)], False

    return read_page


def _runner(settings, runtime_config, label, *, resume, interrupt):
    config = load_pipeline_config(_PIPELINE).model_copy(update={"batch_size": 20})
    request = PipelineCreateRunnerRequest(
        run_id=deterministic_run_uuid(label),
        runtime=replace(runtime_config, resume=resume, limit=1000),
        started_at=FIXED_TEST_TIME,
        settings=settings,
        observability=build_test_observability_bundle(),
        config=config,
        # Stable fixture anchors exercise the normal hard-fail compatibility policy.
        control_plane=PipelineControlPlaneArtifacts(
            manifest_id="target-component-recovery-fixture",
            effective_config_hash="a" * 64,
            effective_config_artifact_id="target-component-configuration",
            dq_contract_compatibility_hash="b" * 64,
        ),
        filter_config=InputFilterConfig(
            enabled=True,
            direct_filter_ids=_IDS,
            filter_field="component_id",
            batch_size=20,
        ),
    )
    runner = chembl_target_component_factory.create_runner(request)
    source = runner.services.data_source
    assert isinstance(source, FilteredDataSource)
    source.check_health = AsyncMock(
        return_value=HealthCheckResult(
            status=HealthStatus.HEALTHY, latency_ms=0, provider="chembl"
        )
    )
    # Keep network requests and writes at 20 even when defaults change.
    source._data_source._filter_batch_size = 20
    source._data_source._fetch_page = _page_reader(interrupt)
    return runner


async def _interrupted_run(runner, root, expected_fetched, expected_written):
    outcome = await PipelineRunExecutionService(clock=fixed_test_clock()).execute(
        runner=runner, run_logger=NoOpLogger(), metrics_extractor=MetricsExtractor()
    )
    assert outcome.status == "failed"
    assert outcome.error_type == "ServiceUnavailableError", outcome.error_message
    store = FileRunReportStoreAdapter()
    result = build_pipeline_run_result(
        outcome=outcome,
        runner=runner,
        pipeline_name=_PIPELINE,
        run_id=runner.run_id,
        run_type="incremental",
        started_at=FIXED_TEST_TIME,
        store=store,
        write_report=False,
    )
    result = finalize_pipeline_run_report(result=result, report_root=root, store=store)
    assert result.run_report_error is None
    report = json.loads(Path(result.run_report_json_path).read_text(encoding="utf-8"))
    failure = report["failure"]
    assert failure["failed_stage"] == "extract"
    assert failure["terminal_reason"] == "circuit_open"
    assert failure["records_fetched"] == expected_fetched
    for layer in ("bronze", "silver", "gold"):
        assert failure[f"records_{layer}"] == expected_written
    extract = next(row for row in report["funnel"] if row["stage_id"] == "extract")
    assert extract["records_in"] == expected_fetched
    assert extract["records_out"] == expected_written
    assert extract["unaccounted"] == 18
    assert extract["removed_total"] == 0
    assert not extract["removals"]
    for key in (
        "silver_filtered_out",
        "silver_quarantined",
        "gold_quarantined",
        "gold_excluded_by_contract",
    ):
        assert report["layers"][key] == 0
    checkpoint = await runner.services.checkpoint.load(_PIPELINE)
    assert checkpoint[1]["records_processed"] == 780
    assert checkpoint[1]["run_context"]["filtered_id_cursor"]["confirmed"] == 780


def _physical_snapshot(case, expected_keys):
    batches = []
    for path in Path(case.bronze_path).rglob("*.jsonl.zst"):
        with zstd.open(path, "rt", encoding="utf-8") as stream:
            batches.append([json.loads(line) for line in stream])
    bronze = [row for batch in batches for row in batch]
    if len(expected_keys) == 780:
        assert [len(batch) for batch in batches] == [20] * 39
    layers = [bronze]
    for layer in (case.silver_path, case.gold_path):
        (log,) = Path(layer).rglob("_delta_log")
        records = read_delta_records(DeltaTable(str(log.parent)))
        layers.append(records)
    for records in layers:
        records.sort(key=lambda row: row["component_id"])
        assert [row["component_id"] for row in records] == expected_keys
    return layers


class TestTargetComponentBronzeRecovery(IntegrationPipelineTestCase):
    async def test_resume_uncommitted_tail(self, settings, runtime_config):
        first = _runner(
            settings, runtime_config, "tail-first", resume=False, interrupt=True
        )
        await _interrupted_run(first, self.storage_root, 798, 780)
        committed = _physical_snapshot(self, list(range(1, 781)))

        second = _runner(
            settings, runtime_config, "tail-again", resume=True, interrupt=True
        )
        await _interrupted_run(second, self.storage_root, 18, 0)
        assert _physical_snapshot(self, list(range(1, 781))) == committed

        final = _runner(
            settings, runtime_config, "tail-final", resume=True, interrupt=False
        )
        await final.run()
        assert final.execution_metrics["records_bronze"] == 38
        assert await final.services.checkpoint.load(_PIPELINE) is None
        expected = [*range(1, 799), *range(801, 821)]
        resumed = _physical_snapshot(self, expected)
        # The harness resolves writers and checkpoints from these paths per runner.
        for layer in ("bronze", "silver", "gold", "checkpoints", "json"):
            path = self.storage_root / "continuous" / layer
            path.mkdir(parents=True)
            setattr(self, f"{layer}_path", str(path))
        control = _runner(
            settings, runtime_config, "tail-control", resume=False, interrupt=False
        )
        await control.run()
        assert control.execution_metrics["records_bronze"] == 818
        baseline = _physical_snapshot(self, expected)
        # Silver _index is local to each run. Check both sequences explicitly.
        assert [row["_index"] for row in resumed[1]] == [*range(780), *range(38)]
        assert [row["_index"] for row in baseline[1]] == list(range(818))
        assert resumed[0] == baseline[0]
        assert resumed[2] == baseline[2]
        for row, reference in zip(resumed[1], baseline[1], strict=True):
            assert {**row, "_index": reference["_index"]} == reference
