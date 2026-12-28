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
"""Snapshot-like tests for RunnerFactoryBuilder RunOptions payloads."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import polars as pl
import pytest

from bioetl.application.composite.runtime_models import CompositeRuntimeConfig
from bioetl.composition.bootstrap.runtime.composite_filter_extraction_service import (
    CompositeFilterExtractor,
)
from bioetl.composition.bootstrap.runtime.runner_factory_builder_service import (
    RunnerFactoryBuilder,
    resolve_bronze_opts,
)


class _RunOptionsRecorder:
    """Callable recorder used as RunOptions constructor replacement."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        return SimpleNamespace(**kwargs)


def _build_context(pipeline: str, options: object) -> dict[str, object]:
    return {"pipeline": pipeline, "options": options}


def _build_runner(ctx: dict[str, object]) -> dict[str, object]:
    return ctx


def _make_runtime(**overrides: object) -> CompositeRuntimeConfig:
    defaults = {
        "use_cached_bronze": False,
        "cached_bronze_path": None,
        "cached_bronze_date": None,
        "seed_limit": None,
    }
    defaults.update(overrides)
    return cast(CompositeRuntimeConfig, SimpleNamespace(**defaults))


@pytest.mark.unit
def test_reported_seed_runner_receives_context_and_its_exact_options():
    recorder = _RunOptionsRecorder()
    expected = object()
    reporting_builder = MagicMock(return_value=expected)
    direct_builder = MagicMock(side_effect=AssertionError("unreported runner created"))
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=direct_builder,
        reporting_runner_builder=reporting_builder,
        filter_extraction_service=CompositeFilterExtractor(),
    )
    factory = builder.build_seed_factory(
        seed_pipeline="chembl_publication",
        seed_limit=1,
        bronze_opts=resolve_bronze_opts(_make_runtime(), phase_override=None),
    )
    assert factory() is expected
    reporting_builder.assert_called_once()
    context, options = reporting_builder.call_args.args
    assert context == {"pipeline": "chembl_publication", "options": options}
    assert options.limit == 1
    direct_builder.assert_not_called()


@pytest.mark.unit
def test_seed_runoptions_snapshot() -> None:
    recorder = _RunOptionsRecorder()
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=_build_runner,
        filter_extraction_service=CompositeFilterExtractor(),
    )

    runtime = _make_runtime(
        seed_limit=123,
        use_cached_bronze=True,
        cached_bronze_path="data/bronze",
        cached_bronze_date="2026-03-04",
    )
    bronze_opts = resolve_bronze_opts(runtime, phase_override=None)

    factory = builder.build_seed_factory(
        seed_pipeline="chembl_publication",
        seed_limit=runtime.seed_limit,
        bronze_opts=bronze_opts,
    )
    _ = factory()

    assert recorder.calls[-1] == {
        "run_type": "incremental",
        "limit": 123,
        "skip_gold": True,
        "use_cached_bronze": True,
        "cached_bronze_path": "data/bronze",
        "cached_bronze_date": "2026-03-04",
        "required_persistence_profile": "degraded_observable",
    }


@pytest.mark.unit
def test_enricher_runoptions_snapshot() -> None:
    recorder = _RunOptionsRecorder()
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=_build_runner,
        filter_extraction_service=CompositeFilterExtractor(),
    )
    bronze_opts = {
        "use_cached_bronze": True,
        "cached_bronze_path": "data/bronze",
        "cached_bronze_date": "2026-03-04",
    }

    enrichers = [
        SimpleNamespace(
            pipeline="crossref_publication",
            join_keys=("doi", "title"),
            is_many_to_one=False,
        )
    ]
    keys = pl.DataFrame({"doi": [" 10.1000/TEST "], "title": [" Test title "]})

    factory = builder.build_enricher_factory(
        enrichers=list(enrichers), bronze_opts=bronze_opts
    )
    _ = factory("crossref_publication", keys)

    assert recorder.calls[-1] == {
        "run_type": "incremental",
        "limit": 1,
        "ignore_yaml_filter": True,
        "skip_gold": True,
        "filter_ids": ("10.1000/test",),
        "filter_field": "doi",
        "fallback_mapping": {"10.1000/test": " Test title "},
        "execution_context": "enricher",
        "use_cached_bronze": True,
        "cached_bronze_path": "data/bronze",
        "cached_bronze_date": "2026-03-04",
        "required_persistence_profile": "degraded_observable",
    }


@pytest.mark.unit
def test_dependency_runoptions_snapshot_single_and_multi_filter() -> None:
    recorder = _RunOptionsRecorder()
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=_build_runner,
        filter_extraction_service=CompositeFilterExtractor(),
    )
    bronze_opts = {
        "use_cached_bronze": False,
        "cached_bronze_path": None,
        "cached_bronze_date": None,
    }

    single_dep = SimpleNamespace(
        pipeline="pubchem_single",
        join_keys=("compound_id",),
        is_multi_field_filter=False,
        filter_field="cid",
        key_source=None,
    )
    multi_dep = SimpleNamespace(
        pipeline="pubchem_multi",
        join_keys=("compound_id", "document_id"),
        is_multi_field_filter=True,
        effective_filter_fields=("compound_id", "document_id"),
        filter_field=None,
        key_source="pubchem_single",
    )

    factory = builder.build_dependency_factory(
        dependencies=[single_dep, multi_dep],
        bronze_opts=bronze_opts,
    )

    _ = factory("pubchem_single", pl.DataFrame({"compound_id": [123]}))
    assert recorder.calls[-1] == {
        "run_type": "incremental",
        "limit": 1,
        "filter_ids": ("123",),
        "filter_field": "cid",
        "multi_filter_ids": None,
        "ignore_yaml_filter": True,
        "skip_gold": True,
        "execution_context": "dependency",
        "use_cached_bronze": False,
        "cached_bronze_path": None,
        "cached_bronze_date": None,
        "required_persistence_profile": "degraded_observable",
    }

    protein_dep = SimpleNamespace(
        pipeline="chembl_protein_class",
        join_keys=("protein_classification_id",),
        is_multi_field_filter=False,
        filter_field="protein_class_id",
        key_source="chembl_target_component",
    )
    protein_factory = builder.build_dependency_factory(
        dependencies=[protein_dep],
        bronze_opts=bronze_opts,
    )
    _ = protein_factory(
        "chembl_protein_class",
        pl.DataFrame({"protein_classification_id": [1583, 118]}),
    )
    assert recorder.calls[-1]["filter_ids"] is None
    assert recorder.calls[-1]["filter_field"] is None
    assert recorder.calls[-1]["multi_filter_ids"] is None
    assert recorder.calls[-1]["limit"] is None

    _ = factory(
        "pubchem_multi",
        pl.DataFrame({"compound_id": [123], "document_id": ["DOC-1"]}),
    )
    assert recorder.calls[-1] == {
        "run_type": "incremental",
        "limit": 1,
        "filter_ids": None,
        "filter_field": None,
        "multi_filter_ids": {
            "compound_id": ("123",),
            "document_id": ("DOC-1",),
        },
        "ignore_yaml_filter": True,
        "skip_gold": True,
        "execution_context": "dependency",
        "use_cached_bronze": False,
        "cached_bronze_path": None,
        "cached_bronze_date": None,
        "required_persistence_profile": "degraded_observable",
    }


@pytest.mark.unit
def test_seed_runoptions_uses_explicit_builder_persistence_profile() -> None:
    recorder = _RunOptionsRecorder()
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=_build_runner,
        filter_extraction_service=CompositeFilterExtractor(),
        required_persistence_profile="degraded_observable",
    )
    runtime = _make_runtime(seed_limit=10)
    bronze_opts = resolve_bronze_opts(runtime, phase_override=None)
    factory = builder.build_seed_factory(
        seed_pipeline="chembl_publication",
        seed_limit=runtime.seed_limit,
        bronze_opts=bronze_opts,
    )
    _ = factory()
    assert recorder.calls[-1]["required_persistence_profile"] == ("degraded_observable")


@pytest.mark.unit
@pytest.mark.parametrize("cached", [True, False])
def test_dependency_relation_keys_do_not_cap_rows(cached: bool) -> None:
    recorder = _RunOptionsRecorder()
    builder = RunnerFactoryBuilder(
        logger=MagicMock(),
        run_options_cls=recorder,
        build_context=_build_context,
        pipeline_runner_builder=_build_runner,
        filter_extraction_service=CompositeFilterExtractor(),
    )
    pipeline = "chembl_target_protein_classification"
    dependency = SimpleNamespace(
        pipeline=pipeline,
        join_keys=("target_id",),
        is_multi_field_filter=False,
        filter_field=None,
        key_source=None,
    )
    factory = builder.build_dependency_factory(
        dependencies=[dependency],
        bronze_opts=resolve_bronze_opts(
            _make_runtime(use_cached_bronze=cached), phase_override=None
        ),
    )
    factory(pipeline, pl.DataFrame({"target_id": ["CHEMBL1", "CHEMBL1", "CHEMBL2"]}))
    assert recorder.calls[-1]["filter_ids"] == ("CHEMBL1", "CHEMBL2")
    assert recorder.calls[-1]["filter_field"] == "target_id"
    assert recorder.calls[-1]["limit"] is None
    for invalid in (pl.DataFrame({"target_id": []}), pl.DataFrame({"other": ["A"]})):
        with pytest.raises(ValueError, match="empty .*dependency filter"):
            factory(pipeline, invalid)


@pytest.mark.unit
@pytest.mark.parametrize("exact_replay", [False, True])
def test_cached_run_options_reject_ambiguous_filters(exact_replay: bool) -> None:
    from bioetl.application.services.execution.pipeline_run_context_service import (
        PipelineRunContextService,
    )
    from bioetl.application.services.execution.pipeline_runner_models import RunOptions

    service = PipelineRunContextService()
    with pytest.raises(ValueError, match="nonempty direct IDs"):
        service._build_input_filter(
            RunOptions(
                use_cached_bronze=not exact_replay,
                exact_replay=exact_replay,
                filter_ids=(),
                filter_field="target_id",
            )
        )
    with pytest.raises(ValueError, match="multi-field"):
        service._build_input_filter(
            RunOptions(
                use_cached_bronze=not exact_replay,
                exact_replay=exact_replay,
                multi_filter_ids={"target_id": ("CHEMBL1",)},
            )
        )
