# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Direct unit tests for runtime input resolution helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from tests.helpers.deterministic_ids import (
    deterministic_run_uuid_from_callsite,
    deterministic_uuid_from_callsite,
)

import pytest
import zstandard

from bioetl.composition.factories.observability_api import (
    create_data_source_with_observability,
)

import bioetl.infrastructure.control_plane.file_run_ledger_store as run_ledger_store_module
from bioetl.domain.context import InputFilterContext
from bioetl.composition.runtime_builders import inputs_resolver
from bioetl.composition.runtime_builders import inputs_runtime_assembly as _assembly
from bioetl.application.services.control_plane import RunLedgerService
from bioetl.infrastructure.control_plane import FileRunLedgerStore, FileRunManifestStore
from bioetl.infrastructure.config.source_config_loader import SourceConfigNotFoundError
from tests.unit.application.services.run_manifest_test_support import (
    make_run_manifest,
)


pytestmark = pytest.mark.unit


def _resolver_callables(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "assemble_vacuum_settings_fn": _assembly.assemble_vacuum_settings,
        "assemble_runtime_config_fn": _assembly.assemble_runtime_config,
        "assemble_filter_config_fn": _assembly.assemble_filter_config,
        "assemble_cached_bronze_context_fn": _assembly.assemble_cached_bronze_context,
        "load_source_config_fn": lambda *_args, **_kwargs: SimpleNamespace(),
        "validate_pk_contract_fn": _assembly.validate_pk_contract,
        "adjust_batch_size_for_filter_fn": _assembly.adjust_batch_size_for_filter,
    }
    payload.update(overrides)
    return payload


def _make_context(**overrides: object) -> SimpleNamespace:
    base = {
        "pipeline_name": "chembl_activity",
        "run_id": deterministic_uuid_from_callsite("test_inputs_resolver"),
        "log_level": "INFO",
        "vacuum": SimpleNamespace(enabled=None, retention_days=7),
        "run_type": "incremental",
        "resume": False,
        "limit": None,
        "query": None,
        "dry_run": False,
        "exact_replay": False,
        "skip_gold": False,
        "start_offset": None,
        "ignore_yaml_filter": False,
        "cached_bronze": SimpleNamespace(
            enabled=False,
            bronze_path=None,
            bronze_date=None,
        ),
        "input_filter": InputFilterContext.disabled(),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _make_yaml_config(**overrides: object) -> SimpleNamespace:
    base = {
        "pipeline_name": "chembl_activity",
        "maintenance": SimpleNamespace(auto_vacuum=False, vacuum_retention_days=7),
        "input_filter": SimpleNamespace(
            enabled=False,
            source_path=None,
            column_name=None,
            filter_field=None,
            fallback_column=None,
            batch_size=100,
        ),
        "business_primary_keys": ["activity_id"],
        "technical_primary_key": "entity_id",
        "batch_size": 100,
        "provider": "chembl",
        "sink": {"gold": SimpleNamespace(enabled=True)},
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _raise_value_error(_provider: str) -> object:
    raise ValueError("invalid provider config")


def _raise_missing(_provider: str) -> object:
    raise SourceConfigNotFoundError("missing provider config")


def _missing_pagination(_provider: str) -> object:
    return SimpleNamespace()


def _non_int_pagination(_provider: str) -> object:
    return SimpleNamespace(pagination=SimpleNamespace(id_batch_size="50"))


@pytest.mark.unit
def test_prepare_runner_inputs_projects_probe_mode_and_sink_disabled_skip_gold() -> (
    None
):
    logger = SimpleNamespace(info=lambda *_, **__: None)
    settings = SimpleNamespace(
        test_mode=True,
        data_dir="data",
        pipeline=SimpleNamespace(heartbeat_interval=30, health_check_mode="strict"),
    )
    yaml_config = _make_yaml_config(sink={"gold": SimpleNamespace(enabled=False)})

    result = inputs_resolver.prepare_runner_inputs(
        ctx=_make_context(),
        get_settings_fn=lambda: settings,
        load_pipeline_config_fn=lambda _pipeline: yaml_config,
        build_observability_bundle_fn=lambda **_: SimpleNamespace(logger=logger),
        **_resolver_callables(),
    )

    assert result.runtime_config.health_check_mode == "probe"
    assert result.runtime_config.skip_gold is True


@pytest.mark.unit
def test_prepare_runner_inputs_applies_tracing_override_before_bundle_build() -> None:
    logger = SimpleNamespace(info=lambda *_, **__: None)
    settings = SimpleNamespace(
        test_mode=False,
        data_dir="data",
        pipeline=SimpleNamespace(heartbeat_interval=30, health_check_mode="strict"),
        observability=SimpleNamespace(tracing_enabled=False),
    )
    yaml_config = _make_yaml_config()
    observed: dict[str, object] = {}

    def _build_observability_bundle(**kwargs: object) -> SimpleNamespace:
        observed["tracing_enabled"] = kwargs["settings"].observability.tracing_enabled
        return SimpleNamespace(logger=logger)

    result = inputs_resolver.prepare_runner_inputs(
        ctx=_make_context(tracing_enabled_override=True),
        get_settings_fn=lambda: settings,
        load_pipeline_config_fn=lambda _pipeline: yaml_config,
        build_observability_bundle_fn=_build_observability_bundle,
        **_resolver_callables(),
    )

    assert observed["tracing_enabled"] is True
    assert result.settings.observability.tracing_enabled is True


@pytest.mark.unit
@pytest.mark.parametrize("ids", [None, ("123", "456")])
@pytest.mark.asyncio
async def test_prepare_runner_inputs_auto_resolves_cached_bronze_for_exact_replay_parent(
    ids: tuple[str, ...] | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = SimpleNamespace(info=lambda *_, **__: None)
    bronze_root = tmp_path / "output" / "bronze"
    settings = SimpleNamespace(
        data_dir=tmp_path,
        bronze_path=bronze_root,
        test_mode=False,
        pipeline=SimpleNamespace(heartbeat_interval=30, health_check_mode="strict"),
        observability=SimpleNamespace(tracing_enabled=False),
    )
    yaml_config = _make_yaml_config(entity_type="activity")
    parent_manifest = make_run_manifest(
        manifest_id="manifest-parent",
        run_id=deterministic_run_uuid_from_callsite("test_inputs_resolver"),
        created_at=datetime(2026, 5, 8, 18, 0, tzinfo=UTC),
    )
    manifest_store = FileRunManifestStore(
        base_path=tmp_path / "output" / "control" / "run_manifest"
    )
    manifest_store.save(parent_manifest)
    ledger_store = FileRunLedgerStore(
        base_path=tmp_path / "output" / "control" / "run_ledger"
    )
    ledger_service = RunLedgerService(
        ledger_port=ledger_store,
        manifest_id=parent_manifest.manifest_id,
        run_id=parent_manifest.run_id,
        _entry_id_factory=lambda: "entry-input-snapshot",
        _occurred_at_factory=lambda: datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
    )
    # This resolver test needs ledger contents, not durable flush semantics.
    # Avoid WSL /mnt fsync latency causing sharded timeout noise.
    monkeypatch.setattr(run_ledger_store_module.os, "fsync", lambda _fd: None)
    ledger_service.record_input_snapshot_published(
        provider="chembl",
        entity="activity",
        pipeline_name="chembl_activity",
        snapshot_id="sha256:snapshot-1",
        content_hash="snapshot-1",
        immutable_uri="bronze://2026-05-08/batch_2026-05-08_abc.jsonl.zst",
        bronze_batch_ref=str(bronze_root / "chembl" / "activity"),
    )

    result = inputs_resolver.prepare_runner_inputs(
        ctx=_make_context(
            exact_replay=True,
            replay_of_manifest_id=parent_manifest.manifest_id,
            input_filter=InputFilterContext.disabled()
            if ids is None
            else InputFilterContext.from_ids(
                filter_ids=ids, filter_field="activity_id"
            ),
        ),
        get_settings_fn=lambda: settings,
        load_pipeline_config_fn=lambda _pipeline: yaml_config,
        build_observability_bundle_fn=lambda **_: SimpleNamespace(logger=logger),
        **_resolver_callables(),
    )

    assert result.cached_bronze.enabled is True
    assert result.cached_bronze.bronze_path == str(bronze_root / "chembl" / "activity")
    assert result.cached_bronze.bronze_date == "2026-05-08"
    assert result.runtime_config.replay_anchor_date == "2026-05-08"
    if ids is not None:
        assert result.filter_config is not None
        assert result.filter_config.direct_filter_ids == ids
        assert result.filter_config.filter_field == "activity_id"

    rows = [
        {"activity_id": 123, "component": 1},
        {"activity_id": 999, "component": 2},
        {"activity_id": 123, "component": 1},
        {"activity_id": 456, "component": 3},
    ]
    for date, suffix, batch in [
        ("2026-05-08", "abc", rows[:2]),
        ("2026-05-08", "def", rows[2:]),
        ("2026-05-09", "ghi", rows[:1]),
    ]:
        folder = bronze_root / "chembl" / "activity" / date
        folder.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(row) + "\n" for row in batch)
        (folder / f"batch_{date}_{suffix}.jsonl.zst").write_bytes(
            zstandard.ZstdCompressor().compress(payload.encode())
        )
    live_factory = MagicMock()
    source = create_data_source_with_observability(
        create_data_source_fn=live_factory,
        settings=settings,
        pipeline_config=yaml_config,
        logger=MagicMock(),
        filter_config=result.filter_config,
        shared_metrics=MagicMock(),
        pipeline_name="chembl_activity",
        cached_bronze=result.cached_bronze,
    )
    actual = [row async for row in source.fetch("activity")]
    assert actual == (rows if ids is None else [rows[0], rows[2], rows[3]])
    live_factory.assert_not_called()


@pytest.mark.unit
def test_assemble_runtime_config_propagates_replay_anchor_date_for_exact_replay() -> (
    None
):
    result = _assembly.assemble_runtime_config(
        ctx=_make_context(
            exact_replay=True,
            cached_bronze=SimpleNamespace(
                enabled=True,
                bronze_path="test-output/bronze",
                bronze_date="2026-04-10",
            ),
        ),
        heartbeat_interval=30,
        vacuum=inputs_resolver.ResolvedVacuumSettings(
            enabled=False,
            retention_days=7,
        ),
        health_check_mode="strict",
        skip_gold=False,
    )

    assert result.exact_replay is True
    assert result.replay_anchor_date == "2026-04-10"


@pytest.mark.unit
def test_resolve_health_check_mode_defaults_to_strict_when_pipeline_mode_missing() -> (
    None
):
    settings = SimpleNamespace(
        test_mode=False,
        pipeline=SimpleNamespace(),
    )

    result = _assembly.resolve_health_check_mode(settings=settings)

    assert result == "strict"


@pytest.mark.unit
def test_resolve_filter_batch_size_falls_back_to_source_config_pagination() -> None:
    calls: list[str] = []
    yaml_config = _make_yaml_config()

    result = _assembly.resolve_filter_batch_size(
        yaml_config,
        load_source_config_fn=lambda provider: (
            calls.append(provider)
            or SimpleNamespace(pagination=SimpleNamespace(id_batch_size=40))
        ),
    )

    assert result == 40
    assert calls == ["chembl"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "loader",
    [_raise_missing, _missing_pagination, _non_int_pagination],
)
def test_resolve_filter_batch_size_returns_none_on_loader_error_or_invalid_value(
    loader: object,
) -> None:
    yaml_config = _make_yaml_config()

    result = _assembly.resolve_filter_batch_size(
        yaml_config,
        load_source_config_fn=loader,
    )

    assert result is None


def test_resolve_filter_batch_size_propagates_invalid_configuration() -> None:
    with pytest.raises(ValueError, match="invalid provider config"):
        _assembly.resolve_filter_batch_size(
            _make_yaml_config(), load_source_config_fn=_raise_value_error
        )


@pytest.mark.unit
def test_adjust_batch_size_for_filter_mutates_yaml_and_logs_when_filter_is_active() -> (
    None
):
    events: list[tuple[str, dict[str, object]]] = []
    yaml_config = _make_yaml_config(batch_size=100)
    observability = SimpleNamespace(
        logger=SimpleNamespace(
            info=lambda event, **kwargs: events.append((event, kwargs))
        )
    )

    _assembly.adjust_batch_size_for_filter(
        yaml_config=yaml_config,
        filter_config=SimpleNamespace(source_path="ids.csv"),
        observability=observability,
        load_source_config_fn=lambda _provider: SimpleNamespace(
            pagination=SimpleNamespace(id_batch_size=25)
        ),
    )

    assert yaml_config.batch_size == 25
    assert events == [
        (
            "batch_size_auto_adjusted",
            {
                "original": 100,
                "adjusted": 25,
                "reason": "input_filter_active",
            },
        )
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("filter_config", "loader", "expected_batch_size"),
    [
        (
            None,
            lambda _provider: SimpleNamespace(
                pagination=SimpleNamespace(id_batch_size=25)
            ),
            100,
        ),
        (
            SimpleNamespace(source_path="ids.csv"),
            _non_int_pagination,
            100,
        ),
    ],
)
def test_adjust_batch_size_for_filter_noops_without_active_filter_or_resolved_size(
    filter_config: object,
    loader: object,
    expected_batch_size: int,
) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    yaml_config = _make_yaml_config(batch_size=100)
    observability = SimpleNamespace(
        logger=SimpleNamespace(
            info=lambda event, **kwargs: events.append((event, kwargs))
        )
    )

    _assembly.adjust_batch_size_for_filter(
        yaml_config=yaml_config,
        filter_config=filter_config,
        observability=observability,
        load_source_config_fn=loader,
    )

    assert yaml_config.batch_size == expected_batch_size
    assert events == []


@pytest.mark.unit
def test_prepare_runner_inputs_adjusts_batch_size_from_source_config_when_filter_enabled() -> (
    None
):
    events: list[tuple[str, dict[str, object]]] = []
    logger = SimpleNamespace(
        info=lambda event, **kwargs: events.append((event, kwargs)),
    )
    settings = SimpleNamespace(
        test_mode=False,
        data_dir="data",
        pipeline=SimpleNamespace(heartbeat_interval=30, health_check_mode="strict"),
    )
    yaml_config = _make_yaml_config(batch_size=100)
    filter_config = SimpleNamespace(
        source_path="ids.csv",
        column_name="chembl_id",
        filter_field="chembl_id",
    )

    result = inputs_resolver.prepare_runner_inputs(
        ctx=_make_context(
            input_filter=InputFilterContext.from_csv(
                "ids.csv", "chembl_id", "chembl_id"
            )
        ),
        get_settings_fn=lambda: settings,
        load_pipeline_config_fn=lambda _pipeline: yaml_config,
        build_observability_bundle_fn=lambda **_: SimpleNamespace(logger=logger),
        **_resolver_callables(
            assemble_filter_config_fn=lambda **_: filter_config,
            load_source_config_fn=lambda _provider: SimpleNamespace(
                pagination=SimpleNamespace(id_batch_size=25)
            ),
        ),
    )

    assert result.yaml_config.batch_size == 25
    assert [event for event, _payload in events] == [
        "input_filter_enabled",
        "batch_size_auto_adjusted",
    ]
    assert events[0][1] == {
        "csv_path": "ids.csv",
        "column": "chembl_id",
        "filter_field": "chembl_id",
        "source": "cli",
    }
    assert events[1][1] == {
        "original": 100,
        "adjusted": 25,
        "reason": "input_filter_active",
    }


def test_validate_pk_contract_requires_business_primary_keys() -> None:
    config = SimpleNamespace(
        business_primary_keys=[],
        technical_primary_key="entity_id",
    )

    with pytest.raises(ValueError, match="business_primary_keys must be non-empty"):
        _assembly.validate_pk_contract(config)


def test_validate_pk_contract_ignores_legacy_attribute_when_present() -> None:
    config = SimpleNamespace(
        business_primary_keys=["entity_id"],
        primary_keys=["legacy_id"],
        technical_primary_key="entity_id",
    )

    assert _assembly.validate_pk_contract(config) is None


def test_validate_pk_contract_requires_technical_primary_key() -> None:
    config = SimpleNamespace(
        business_primary_keys=["entity_id"],
        technical_primary_key="",
    )

    with pytest.raises(ValueError, match="technical_primary_key must be non-empty"):
        _assembly.validate_pk_contract(config)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("mode", "cached", "forward"),
    [
        ("enricher", True, False),
        ("enricher", False, True),
        ("dependency", True, True),
        ("isolated", True, True),
    ],
)
def test_cached_enricher_keeps_snapshot_and_filter_provenance(
    mode: str, cached: bool, forward: bool
) -> None:
    from bioetl.composition.runtime_builders._runner_builder_orchestration import (
        create_runner,
    )
    from bioetl.domain.context import CachedBronzeContext
    from bioetl.domain.types import ExecutionContext

    ctx, inputs, factory = MagicMock(), MagicMock(), MagicMock()
    ctx.execution_context = ExecutionContext(mode)
    inputs.cached_bronze = CachedBronzeContext(enabled=cached)
    original = inputs.filter_config
    create_runner(factory=factory, ctx=ctx, inputs=inputs)
    request = factory.create_runner.call_args.args[0]
    assert request.filter_config is (original if forward else None)
    assert inputs.filter_config is original
    assert request.cached_bronze is inputs.cached_bronze
