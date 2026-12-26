"""Contract checks for optional compound calculations and the selected schemas."""

from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from bioetl.application.core.wiring.transformer import BaseTransformer
from bioetl.application.pipelines.chembl.assay_transformer import AssayTransformer
from bioetl.application.pipelines.chembl.molecule_transformer import MoleculeTransformer
from bioetl.composition.factories.pipeline import _creation_wiring as creation
from bioetl.composition.factories.pipeline import runner_assembly, transformer_builder
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.infrastructure.config.converters import yaml_config_to_domain
from bioetl.infrastructure.config.stereochemistry_profile import (
    extend_stereochemistry_projection,
    resolve_stereochemistry_schema,
)
from tests.helpers.clock import FIXED_TEST_TIME

pytestmark = pytest.mark.unit


def _build_compound_transformer(
    transformer: type[MoleculeTransformer] | type[AssayTransformer],
) -> BaseTransformer | None:
    config = load_pipeline_config("chembl_molecule")
    builder = transformer_builder.TransformerBuilder(
        provider="chembl",
        pipeline_name="chembl_molecule",
        entity_type_extractor=lambda _: "molecule",
    )
    return builder.build(
        transformer_class=transformer,
        yaml_config=config,
        domain_config=yaml_config_to_domain(config),
        pandera_silver_schema=None,
        tracer=None,
        metrics=None,
    )


@pytest.mark.parametrize(
    ("factory", "message"),
    [
        (
            "build_stereochemistry_service",
            "stereochemistry requires its transformer mixin",
        ),
        (
            "build_parent_service",
            "parent-structure extraction requires its transformer mixin",
        ),
    ],
)
def test_compound_services_reject_transformers_without_matching_mixins(
    monkeypatch: pytest.MonkeyPatch, factory: str, message: str
) -> None:
    monkeypatch.setattr(transformer_builder, factory, MagicMock())
    with pytest.raises(TypeError, match=message):
        _build_compound_transformer(AssayTransformer)


def test_parent_service_exposes_run_scoped_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = MagicMock()
    monkeypatch.setattr(
        transformer_builder, "build_parent_service", lambda **_kwargs: parent
    )
    transformer = _build_compound_transformer(MoleculeTransformer)
    assert isinstance(transformer, MoleculeTransformer)
    assert transformer.parent_telemetry is parent.telemetry


@pytest.fixture
def molecule_config() -> MagicMock:
    return MagicMock(
        pipeline_name="chembl_molecule", stereochemistry_output_schema="v1", sink={}
    )


def test_pipeline_uses_stereo_projection_for_validation_and_transform(
    molecule_config: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = yaml_config_to_domain(load_pipeline_config("chembl_molecule"))
    request = creation._PipelineCreationRequest(
        run_id=MagicMock(),
        runtime=MagicMock(),
        started_at=FIXED_TEST_TIME,
        settings=MagicMock(),
        logger=MagicMock(),
        config=molecule_config,
    )
    pipeline = MagicMock()
    inputs = creation._PipelineCreationInputs(
        pipeline_name="chembl_molecule",
        pipeline_class=pipeline,
        provider="chembl",
        create_data_source_fn=MagicMock(),
        transformer_class=MoleculeTransformer,
        request=request,
    )
    transformer = MagicMock()
    validator = MagicMock()
    monkeypatch.setattr(creation, "_build_metadata_coordinator", MagicMock())
    monkeypatch.setattr(
        creation, "resolve_domain_pipeline_config", lambda *args, **kwargs: base
    )
    monkeypatch.setattr(creation, "_build_pipeline_transformer", transformer)
    monkeypatch.setattr(creation, "_create_silver_validator", validator)
    creation._create_pipeline_with_services_impl(
        inputs,
        deps=MagicMock(),
        extract_entity_type=lambda _: "molecule",
        build_pipeline_services_fn=MagicMock(),
    )
    profile = resolve_stereochemistry_schema(molecule_config, request.runtime)
    assert profile is not None
    assert validator.call_args.args[0] is profile.pandera_silver
    bound = transformer.call_args.kwargs
    assert bound["inputs"].pandera_silver_schema is profile.pandera_silver
    assert inputs.pandera_silver_schema is None
    assert bound["domain_config"] is pipeline.create.call_args.kwargs["config"]
    assert bound["domain_config"] == extend_stereochemistry_projection(base)


def test_runner_requires_and_extends_base_silver_schema(
    molecule_config: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = MagicMock()
    pipeline.config.pipeline_name = "chembl_molecule"
    assemble = MagicMock()
    monkeypatch.setattr(runner_assembly, "_assemble_runner_parts", assemble)
    monkeypatch.setattr(
        runner_assembly, "_build_runner_constructor_payload", MagicMock()
    )
    monkeypatch.setattr(runner_assembly, "_create_pipeline_runner", MagicMock())

    def build(schema: pa.Schema | None) -> None:
        runner_assembly.assemble_runner_impl(
            pipeline=pipeline,
            observability=MagicMock(),
            silver_schema=schema,
            gold_schema=MagicMock(),
            strict_gold_validation=True,
            dq_configs_extractor=MagicMock(),
            yaml_config=molecule_config,
        )

    with pytest.raises(ValueError, match="requires a base Silver schema"):
        build(None)
    assemble.assert_not_called()
    base = pa.schema([("molecule_id", pa.string())], metadata={b"version": b"base"})
    build(base)
    profile = resolve_stereochemistry_schema(molecule_config, pipeline.runtime)
    assert profile is not None
    context = assemble.call_args.args[0]
    assert context.silver_schema.equals(profile.silver(base), check_metadata=True)
    assert context.gold_schema is profile.gold
