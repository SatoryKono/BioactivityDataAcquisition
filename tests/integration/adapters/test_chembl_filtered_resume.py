"""Resume a deduplicated ChEMBL ID stream from the persisted Bronze boundary."""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bioetl.application.core._runner_dependency_support import load_runner_checkpoint
from bioetl.application.core.batch_checkpoint_recovery_service import (
    BatchCheckpointRecoveryService,
)
from bioetl.application.core.batch_execution import (
    BatchExecutionLifecycleService,
    BatchExecutionRunService,
    prepare_execution_context,
)
from bioetl.application.core.batch_executor_runtime_state import (
    BatchExecutorRuntimeState,
)
from bioetl.application.core.batch_extraction_loop_service import (
    BatchExtractionLoopService,
)
from bioetl.application.core.data_sources.filtered import FilteredDataSource
from bioetl.application.core.lifecycle.checkpoint_manager import (
    CheckpointRuntimeParams,
    CheckpointRuntimeService,
)
from bioetl.application.core.lifecycle.shutdown import ShutdownSignal
from bioetl.application.core.runner_flow import resolve_execution_offset
from bioetl.application.services.checkpoint.checkpoint_compatibility_service import (
    CheckpointCompatibilityService,
)
from bioetl.domain.filtering import InputFilterConfig
from bioetl.domain.resilience import AdapterConfig
from bioetl.domain.types.checkpoint_metadata import CheckpointMetadata
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.http.circuit_breaker import CircuitBreakerGuard
from tests.helpers.deterministic_ids import deterministic_run_uuid_from_callsite


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_PIPELINE = "chembl_target_component"
_IDS = tuple(str(i) for i in range(10, 20))
_EXPECTED = [
    {"component_id": key, "value": key}
    for key in ("10", "12", "13", "14", "15", "16", "17")
]
_LIMIT = len(_EXPECTED)


class _Storage:
    """Only acknowledged writes survive a fresh runner and source instance."""

    def __init__(self):
        self.checkpoint = None
        self.rows = []

    async def save(self, pipeline, run_id, metadata):
        assert pipeline == _PIPELINE
        self.checkpoint = run_id, metadata

    async def load(self, pipeline):
        assert pipeline == _PIPELINE
        return self.checkpoint


def _source(ids, field, *, interrupt, drift):
    client = AsyncMock(circuit_breaker=CircuitBreakerGuard("chembl"))
    adapter = ChemblAdapter(client, MagicMock(), AdapterConfig(batch_size=5))

    async def page(_url, params, entity_type):
        assert entity_type == "target_component"
        group = params["component_id__in"].split(",")
        if interrupt == "group" and "15" in group:
            raise RuntimeError("group interrupted")
        if interrupt == "page":
            assert group == list(_IDS[:5])
            if params.get("offset"):
                raise RuntimeError("page interrupted")
            return [
                {"component_id": key, "value": key} for key in ("10", "12", "13")
            ], True
        if drift == "shorter":
            return (
                [{"component_id": "10", "value": "10"}] if "10" in group else []
            ), False
        # Missing ID 11 and a duplicate in each response decouple row/ID counts.
        rows = [
            {
                "component_id": key,
                "value": "changed" if drift == "value" and key == "10" else key,
            }
            for key in group
            if key != "11"
        ]
        return [*rows, rows[0].copy()], False

    adapter._fetch_page = AsyncMock(side_effect=page)
    return FilteredDataSource(
        adapter,
        filter_reader=None,
        filter_config=InputFilterConfig(
            enabled=True, direct_filter_ids=ids, filter_field=field
        ),
        pipeline_name=_PIPELINE,
    )


async def _run(
    storage,
    batch_size,
    *,
    ids=_IDS,
    field="component_id",
    limit=_LIMIT,
    query=None,
    start_offset=None,
    interrupt=None,
    drift=None,
):
    log = MagicMock()
    manager = CheckpointRuntimeService(
        storage,
        log,
        CheckpointRuntimeParams(
            pipeline_name=_PIPELINE,
            run_id=deterministic_run_uuid_from_callsite(
                "filtered-resume" if storage.checkpoint else "filtered-start"
            ),
            resume=storage.checkpoint is not None,
            current_metadata=CheckpointMetadata(
                records_processed=0,
                pipeline_name=_PIPELINE,
                execution_fingerprint="stable-execution",
                run_context={"source": "preserve-context"},
            ),
        ),
        checkpoint_compatibility_service=CheckpointCompatibilityService(logger=log),
    )
    async with _source(ids, field, interrupt=interrupt, drift=drift) as source:
        host = SimpleNamespace(
            _runtime=SimpleNamespace(
                limit=limit, query=query, start_offset=start_offset
            ),
            _services=SimpleNamespace(data_source=source),
            _checkpoint_manager=manager,
            _logger=log,
            _config=SimpleNamespace(
                pipeline_name=_PIPELINE, entity_type="target_component"
            ),
        )
        offset = await resolve_execution_offset(host, load_runner_checkpoint)
        context = prepare_execution_context(
            limit=host._runtime.limit, query=host._runtime.query, offset=offset
        )
        await _extract(source, storage, manager, context, batch_size)


async def _extract(source, storage, manager, context, batch_size):
    state = BatchExecutorRuntimeState()

    async def write(records, _start_index):
        storage.rows.extend(records)
        state.records_bronze += len(records)

    recovery = BatchCheckpointRecoveryService(
        checkpoint_manager=manager, logger=MagicMock(), pipeline_name=_PIPELINE
    )
    memory = MagicMock()
    memory.get_check_interval.return_value = 100
    memory.check_pressure.side_effect = lambda size, *_: size
    memory.maybe_recover.side_effect = lambda size: size
    progress = MagicMock(initialize_tracking=AsyncMock())
    loop = BatchExtractionLoopService(
        batch_processing_service=SimpleNamespace(
            extract_records=partial(source.fetch, "target_component")
        ),
        shutdown_signal=ShutdownSignal(),
        memory_manager=memory,
        progress_service=progress,
        checkpoint_recovery_service=recovery,
        checkpoint_interval=100,
    )
    runner = BatchExecutionRunService(
        execution_lifecycle_service=BatchExecutionLifecycleService(
            progress_service=progress,
            tracing_manager=MagicMock(),
            checkpoint_recovery_service=recovery,
        ),
    )
    await runner.execute(
        execution_context=context,
        run_loop=partial(
            loop.run, batch_size=batch_size, process_batch=write, progress_state=state
        ),
        execution_state=state,
        memory_state=memory,
    )


@pytest.mark.parametrize(
    ("batch_size", "interrupt"),
    [(3, "page"), (3, "group"), (4, "group")],
    ids=["inside-group", "unconfirmed-tail", "group-boundary"],
)
async def test_filtered_checkpoint_resumes_only_unconfirmed_rows(batch_size, interrupt):
    continuous = _Storage()
    await _run(continuous, batch_size)
    assert continuous.rows == _EXPECTED

    resumed = _Storage()
    with pytest.raises(RuntimeError, match=f"{interrupt} interrupted"):
        await _run(resumed, batch_size, interrupt=interrupt)
    assert resumed.rows == continuous.rows[:batch_size]
    assert resumed.checkpoint[1]["records_processed"] == len(resumed.rows)
    await _run(resumed, batch_size)
    assert resumed.rows == continuous.rows
    assert resumed.checkpoint[1]["records_processed"] == _LIMIT


@pytest.mark.parametrize(
    "change",
    [
        {"ids": (*_IDS[:-1], "99")},
        {"ids": (*_IDS[:-2], "19", "18")},
        {"field": "accession"},
        {"limit": _LIMIT - 1},
        {"query": "other"},
        {"drift": "value"},
        {"drift": "shorter"},
    ],
    ids=[
        "input",
        "order",
        "field",
        "limit",
        "query",
        "confirmed-value",
        "short-prefix",
    ],
)
async def test_filtered_checkpoint_refuses_input_or_confirmed_prefix_drift(change):
    storage = _Storage()
    with pytest.raises(RuntimeError, match="group interrupted"):
        await _run(storage, 3, interrupt="group")
    before = list(storage.rows)
    with pytest.raises(ValueError, match=r"(?i)filtered.*checkpoint"):
        await _run(storage, 3, **change)
    assert storage.rows == before
    await _run(storage, 3)
    assert storage.rows == _EXPECTED


async def test_manual_offset_cannot_skip_the_filtered_prefix():
    storage = _Storage()
    with pytest.raises(ValueError, match="Manual offsets cannot resume"):
        await _run(storage, 3, start_offset=3)
    assert storage.rows == []
    assert storage.checkpoint is None


async def test_filtered_checkpoint_rejects_missing_identity():
    storage = _Storage()
    with pytest.raises(RuntimeError, match="group interrupted"):
        await _run(storage, 3, interrupt="group")
    prior = list(storage.rows)
    context = storage.checkpoint[1]["run_context"]
    assert context["source"] == "preserve-context"
    cursor = context.pop("filtered_id_cursor")
    assert cursor["confirmed"] == len(prior)
    with pytest.raises(ValueError, match="incompatible filtered ID checkpoint"):
        await _run(storage, 3)
    assert storage.rows == prior
