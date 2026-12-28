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
"""Unit tests for composition observability/data-source wiring helpers."""

from __future__ import annotations

import pytest

from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

from bioetl.composition.factories.observability_api import (
    _create_cached_bronze_data_source,
    create_data_source_with_observability,
)
from bioetl.domain.context import CachedBronzeContext
from bioetl.domain.ports import LoggerPort, MetricsPort
from bioetl.infrastructure.config._base import Settings
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig


pytestmark = pytest.mark.unit


def test_cached_bronze_factory_forwards_input_filter() -> None:
    cache_factory = MagicMock()
    live_factory = MagicMock()
    filter_config = MagicMock()
    result = create_data_source_with_observability(
        create_data_source_fn=MagicMock(),
        settings=MagicMock(),
        pipeline_config=MagicMock(),
        logger=MagicMock(),
        filter_config=filter_config,
        shared_metrics=MagicMock(),
        pipeline_name="chembl_activity",
        cached_bronze=CachedBronzeContext(enabled=True),
        create_cached_bronze_data_source_fn=cache_factory,
        create_data_source_impl_fn=live_factory,
    )
    assert result is cache_factory.return_value
    assert cache_factory.call_args.kwargs["filter_config"] is filter_config
    live_factory.assert_not_called()


def test_cached_bronze_data_source_reuses_shared_metrics(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Cached-bronze path must not silently downgrade to NoOpMetrics."""
    captured: dict[str, object] = {}

    class _BronzeWriterSpy:
        def __init__(self, **kwargs: object) -> None:
            captured["writer_kwargs"] = kwargs

    class _CachedBronzeDataSourceSpy:
        def __init__(self, **kwargs: object) -> None:
            captured["data_source_kwargs"] = kwargs

    import bioetl.composition.factories.observability_api as wiring_module

    monkeypatch.setattr(
        wiring_module,
        "Path",
        Path,
    )

    import bioetl.infrastructure.adapters as adapters_module
    import bioetl.infrastructure.storage.bronze_writer as bronze_writer_module

    monkeypatch.setattr(
        adapters_module,
        "CachedBronzeDataSource",
        _CachedBronzeDataSourceSpy,
    )
    monkeypatch.setattr(
        bronze_writer_module,
        "BronzeWriter",
        _BronzeWriterSpy,
    )

    shared_metrics = cast("MetricsPort", MagicMock(name="shared_metrics"))
    logger = cast("LoggerPort", MagicMock(name="logger"))
    bronze_path = tmp_path / "bronze"
    settings = cast("Settings", SimpleNamespace(bronze_path=bronze_path))
    pipeline_config = cast(
        "PipelineYamlConfig",
        SimpleNamespace(provider="chembl", entity_type="activity"),
    )
    cached_bronze = CachedBronzeContext(
        enabled=True,
        bronze_path=None,
        bronze_date="2026-04-01",
    )

    _create_cached_bronze_data_source(
        settings=settings,
        pipeline_config=pipeline_config,
        logger=logger,
        metrics=shared_metrics,
        cached_bronze=cached_bronze,
    )

    writer_kwargs = captured["writer_kwargs"]
    assert writer_kwargs["metrics"] is shared_metrics
    assert writer_kwargs["base_path"] == bronze_path / "chembl" / "activity"
    assert captured["data_source_kwargs"]["bronze_date"] == "2026-04-01"
