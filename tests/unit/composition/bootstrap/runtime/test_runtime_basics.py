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
"""Unit tests for runtime_basics bootstrap helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from bioetl.application.composite.runtime_models import CompositeRuntimeConfig
from bioetl.composition.bootstrap.runtime.runtime_basics import (
    bootstrap_runtime_basics,
    build_support_services,
)
from bioetl.composition.bootstrap.composite_infrastructure_context import (
    CompositeInfrastructureContext,
)
from bioetl.domain.composite import CompositeConfig


_FIXED_UUID = UUID("12345678-1234-5678-1234-567812345678")


def _make_config(name: str = "test_pipeline") -> CompositeConfig:
    return cast(
        CompositeConfig,
        SimpleNamespace(
            name=name,
            seed=SimpleNamespace(pipeline=f"{name}_seed"),
            enrichers=[],
            dependencies=[],
            join_key_normalization={},
            dependency_key_normalization={},
        ),
    )


def _make_runtime() -> CompositeRuntimeConfig:
    return CompositeRuntimeConfig()


@pytest.mark.unit
class TestBootstrapRuntimeBasics:
    """Tests for bootstrap_runtime_basics."""

    @pytest.mark.parametrize("level", ["INFO", "DEBUG"])
    def test_logger_receives_runtime_log_level(self, level: str) -> None:
        logger_bootstrapper = MagicMock(return_value=MagicMock())
        bootstrap_runtime_basics(
            config=_make_config(),
            run_id=str(_FIXED_UUID),
            settings_provider=lambda: SimpleNamespace(metrics_enabled=False),
            logger_bootstrapper=logger_bootstrapper,
            tracer_bootstrapper=lambda _: MagicMock(),
            storage_bootstrapper=lambda **_: MagicMock(),
            lock_factory=MagicMock,
            uuid_factory=lambda: _FIXED_UUID,
            log_level=level,
        )
        logger_bootstrapper.assert_called_once_with("test_pipeline", _FIXED_UUID, level)

    def test_returns_infrastructure_context(self) -> None:
        """bootstrap_runtime_basics returns the typed infrastructure context."""
        config = _make_config()
        settings = SimpleNamespace(metrics_enabled=False)
        logger = MagicMock()
        tracer = MagicMock()
        storage = MagicMock()
        lock = MagicMock()

        result = bootstrap_runtime_basics(
            config=config,
            run_id=None,
            settings_provider=lambda: settings,
            logger_bootstrapper=lambda _n, _u, _l: logger,
            tracer_bootstrapper=lambda _settings: tracer,
            storage_bootstrapper=lambda **kw: storage,
            lock_factory=lambda: lock,
            uuid_factory=lambda: _FIXED_UUID,
        )

        assert isinstance(result, CompositeInfrastructureContext)
        assert result.run_id == str(_FIXED_UUID)
        assert result.settings is settings
        assert result.logger is logger
        assert result.metrics is not None
        assert result.tracer is tracer
        assert result.storage is storage
        assert result.lock is lock
        assert result.clock is not None

    def test_runtime_basics__uses_provided_run_id__fbc0f291(self) -> None:
        """When run_id is provided, it is used instead of generating a new one."""
        config = _make_config()
        provided_run_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

        result = bootstrap_runtime_basics(
            config=config,
            run_id=provided_run_id,
            settings_provider=MagicMock(
                return_value=SimpleNamespace(metrics_enabled=False)
            ),
            logger_bootstrapper=lambda _n, _u, _l: MagicMock(),
            tracer_bootstrapper=lambda _settings: MagicMock(),
            storage_bootstrapper=lambda **kw: MagicMock(),
            lock_factory=MagicMock(return_value=MagicMock()),
            uuid_factory=MagicMock(),
        )

        assert result.run_id == provided_run_id

    def test_runtime_basics__run_id_when_none__0ad92364(self) -> None:
        """When run_id is None, uuid_factory is called to generate one."""
        uuid_factory = MagicMock(return_value=_FIXED_UUID)

        result = bootstrap_runtime_basics(
            config=_make_config("p"),
            run_id=None,
            settings_provider=MagicMock(
                return_value=SimpleNamespace(metrics_enabled=False)
            ),
            logger_bootstrapper=lambda _n, _u, _l: MagicMock(),
            tracer_bootstrapper=lambda _settings: MagicMock(),
            storage_bootstrapper=lambda **kw: MagicMock(),
            lock_factory=MagicMock(return_value=MagicMock()),
            uuid_factory=uuid_factory,
        )

        uuid_factory.assert_called_once()
        assert result.run_id == str(_FIXED_UUID)

    def test_storage_bootstrapper_called_with_csv_export(self) -> None:
        """storage_bootstrapper receives explicit runtime context and ports."""
        storage_bootstrapper = MagicMock(return_value=MagicMock())
        settings = SimpleNamespace(metrics_enabled=False)
        logger = MagicMock()
        tracer = MagicMock()

        bootstrap_runtime_basics(
            config=_make_config("p"),
            run_id=str(_FIXED_UUID),
            settings_provider=MagicMock(return_value=settings),
            logger_bootstrapper=lambda _n, _u, _l: logger,
            tracer_bootstrapper=lambda _settings: tracer,
            storage_bootstrapper=storage_bootstrapper,
            lock_factory=MagicMock(return_value=MagicMock()),
            uuid_factory=MagicMock(),
        )

        storage_bootstrapper.assert_called_once()
        kwargs = storage_bootstrapper.call_args.kwargs
        assert kwargs["enable_csv_export"] is True
        assert kwargs["settings"] is settings
        assert kwargs["logger"] is logger
        assert kwargs["tracing"] is tracer
        assert kwargs["run_context"].run_id == _FIXED_UUID
        assert kwargs["run_context"].pipeline_name == "p"

    def test_runtime_basics_uses_injected_clock_factory(self) -> None:
        """clock_factory owns runtime time instead of hidden wall-clock reads."""
        started_at = datetime(2026, 7, 2, 8, 30, tzinfo=UTC)
        clock = SimpleNamespace(now=MagicMock(return_value=started_at))
        storage_bootstrapper = MagicMock(return_value=MagicMock())

        result = bootstrap_runtime_basics(
            config=_make_config("p"),
            run_id=str(_FIXED_UUID),
            settings_provider=MagicMock(
                return_value=SimpleNamespace(metrics_enabled=False)
            ),
            logger_bootstrapper=lambda _n, _u, _l: MagicMock(),
            tracer_bootstrapper=lambda _settings: MagicMock(),
            storage_bootstrapper=storage_bootstrapper,
            lock_factory=MagicMock(return_value=MagicMock()),
            uuid_factory=MagicMock(),
            clock_factory=lambda: clock,
        )

        assert result.clock is clock
        assert storage_bootstrapper.call_args.kwargs["run_context"].started_at == (
            started_at
        )

    def test_logger_bootstrapper_receives_pipeline_name(self) -> None:
        """logger_bootstrapper receives config.name as the first argument."""
        captured: list[str] = []

        def _logger_bootstrapper(name: str, uid: UUID, level: str) -> MagicMock:
            captured.append(name)
            return MagicMock()

        bootstrap_runtime_basics(
            config=_make_config("my_composite"),
            run_id=str(_FIXED_UUID),
            settings_provider=MagicMock(
                return_value=SimpleNamespace(metrics_enabled=False)
            ),
            logger_bootstrapper=_logger_bootstrapper,
            tracer_bootstrapper=lambda _settings: MagicMock(),
            storage_bootstrapper=lambda **kw: MagicMock(),
            lock_factory=MagicMock(return_value=MagicMock()),
            uuid_factory=MagicMock(),
        )

        assert captured == ["my_composite"]


@pytest.mark.unit
class TestBuildSupportServices:
    """Tests for build_support_services."""

    def test_delegates_to_factory_cls_build(self) -> None:
        """build_support_services calls factory_cls(...).build()."""
        expected_services = SimpleNamespace(key_extractor=MagicMock())
        mock_instance = MagicMock()
        mock_instance.build.return_value = expected_services
        mock_cls = MagicMock(return_value=mock_instance)
        infra_context = CompositeInfrastructureContext(
            run_id="rid",
            settings=SimpleNamespace(metrics_enabled=False),
            logger=MagicMock(),
            metrics=MagicMock(),
            tracer=MagicMock(),
            storage=MagicMock(),
            lock=MagicMock(),
        )

        result = build_support_services(
            config=_make_config(),
            runtime=_make_runtime(),
            infra_context=infra_context,
            support_services_factory_cls=mock_cls,
            resolve_gold_schema_fn=MagicMock(),
            load_field_group_registry_fn=MagicMock(),
            create_dq_report_service_fn=MagicMock(),
        )

        assert result is expected_services
        mock_instance.build.assert_called_once()

    def test_factory_cls_receives_config(self) -> None:
        """Factory class receives config kwarg."""
        mock_instance = MagicMock()
        mock_instance.build.return_value = SimpleNamespace()
        mock_cls = MagicMock(return_value=mock_instance)
        config = _make_config("test")
        infra_context = CompositeInfrastructureContext(
            run_id="rid",
            settings=SimpleNamespace(metrics_enabled=False),
            logger=MagicMock(),
            metrics=MagicMock(),
            tracer=MagicMock(),
            storage=MagicMock(),
            lock=MagicMock(),
        )

        build_support_services(
            config=config,
            runtime=_make_runtime(),
            infra_context=infra_context,
            support_services_factory_cls=mock_cls,
            resolve_gold_schema_fn=MagicMock(),
            load_field_group_registry_fn=MagicMock(),
            create_dq_report_service_fn=MagicMock(),
        )

        call_kwargs = mock_cls.call_args[1]
        assert call_kwargs["config"] is config


@pytest.mark.unit
def test_build_runner_factories_wires_phase_builders_and_bronze_options(
    monkeypatch,
) -> None:
    """build_runner_factories wires phase builders and bronze options."""
    from bioetl.composition.bootstrap.runtime.runtime_basics import (
        build_runner_factories,
    )

    config = _make_config("test")
    runtime = _make_runtime()
    logger = MagicMock()

    # Mock the dependencies
    runner_factory_builder_cls = MagicMock()
    filter_extraction_service_cls = MagicMock()
    pipeline_runner_builder = MagicMock()
    resolve_bronze_opts_fn = MagicMock()

    result = build_runner_factories(
        config=config,
        runtime=runtime,
        logger=logger,
        runner_factory_builder_cls=runner_factory_builder_cls,
        filter_extraction_service_cls=filter_extraction_service_cls,
        pipeline_runner_builder=pipeline_runner_builder,
        resolve_bronze_opts_fn=resolve_bronze_opts_fn,
    )

    # Verify result is a tuple of 3 callables
    assert isinstance(result, tuple)
    assert len(result) == 3
    assert callable(result[0])
    assert callable(result[1])
    assert callable(result[2])

    from bioetl.composition.bootstrap.runtime import runtime_basics
    from bioetl.infrastructure.time import SystemClock

    expected_context = object()
    context_builder = MagicMock(return_value=expected_context)
    monkeypatch.setattr(runtime_basics, "build_pipeline_context", context_builder)
    options = object()
    context_factory = runner_factory_builder_cls.call_args.kwargs["build_context"]
    assert context_factory("chembl_assay", options) is expected_context
    assert context_builder.call_args.args == ("chembl_assay", options)
    assert isinstance(context_builder.call_args.kwargs["clock"], SystemClock)


@pytest.mark.unit
def test_manifest_bound_storage_preserves_run_identity():
    from bioetl.domain.ports import PipelineControlPlaneArtifacts

    build_storage = MagicMock()
    context = bootstrap_runtime_basics(
        config=_make_config("composite_assay"),
        run_id=str(_FIXED_UUID),
        settings_provider=lambda: SimpleNamespace(metrics_enabled=False),
        logger_bootstrapper=lambda *_: MagicMock(),
        tracer_bootstrapper=lambda _: MagicMock(),
        storage_bootstrapper=build_storage,
        lock_factory=MagicMock,
        uuid_factory=MagicMock(),
    )
    original = build_storage.call_args.kwargs["run_context"]
    artifacts = PipelineControlPlaneArtifacts(
        manifest_id="parent-manifest",
        execution_fingerprint="parent-fingerprint",
        resolved_config_hash="a" * 64,
        effective_config_hash="b" * 64,
    )
    context.storage_for_manifest(artifacts)
    bound = build_storage.call_args.kwargs["run_context"]
    assert bound.manifest_id == artifacts.manifest_id
    assert bound.execution_fingerprint == artifacts.execution_fingerprint
    assert bound.resolved_config_hash == artifacts.resolved_config_hash
    assert bound.effective_config_hash == artifacts.effective_config_hash
    assert bound.run_id == original.run_id
    assert bound.started_at == original.started_at
    assert original.manifest_id is None
