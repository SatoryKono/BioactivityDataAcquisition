"""Stereo policy tests through the stock run command and config boundaries."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import click
import pytest
from pydantic import ValidationError

from bioetl.application.services.control_plane.effective_config.service import (
    create_effective_config_service,
)
from bioetl.application.services.execution.cli_run_orchestration_service import (
    CliRunOrchestrationService,
)
from bioetl.composition.bootstrap.control_plane_store_builders import (
    create_run_manifest_store,
)
from bioetl.composition.bootstrap.runtime.pipeline_context_builder import (
    build_pipeline_context,
)
from bioetl.composition.observability import ObservabilityBundle
from bioetl.infrastructure.config import settings_api
from bioetl.composition.runtime_builders._effective_config_artifact_builder_support import (
    build_runtime_overrides_snapshot,
)
from bioetl.composition.runtime_builders.control_plane import (
    create_run_manifest_with_effective_config,
)
from bioetl.composition.runtime_builders.runner_inputs import RunnerInputs
from bioetl.composition.runtime_builders.inputs_resolution_orchestration import (
    resolve_runner_runtime_config,
)
from bioetl.composition.runtime_builders.inputs_runtime_assembly import (
    assemble_runtime_config,
    assemble_vacuum_settings,
)
from bioetl.domain.config import RuntimeConfig
from bioetl.domain.config.runtime import StereoExecutionConfig
from bioetl.domain.config.runtime import StereoEmbeddingMode
from bioetl.domain.context import PipelineRunContext
from bioetl.domain.ports.noop import NoOpAudit, NoOpMetrics, NoOpTracing
from bioetl.infrastructure.config.pipeline_config_loader import PipelineConfigLoader
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.interfaces.cli.commands.domains.run.command_policy import (
    prepare_run_request,
)
from bioetl.interfaces.cli.commands.run import (
    _build_run_command_input_from_options,
    run,
)

pytestmark = pytest.mark.unit
PIPELINE = "chembl_molecule"
STARTED_AT = datetime(2026, 1, 1, tzinfo=UTC)
OBSERVABILITY = ObservabilityBundle(
    logger=NoOpLogger(), metrics=NoOpMetrics(), tracer=NoOpTracing(), audit=NoOpAudit()
)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for suffix in ("ENABLED", "MAX_ISOMERS_LIMIT", "TRY_EMBEDDING_MODE", "RANDOM_SEED"):
        monkeypatch.delenv(f"BIOETL_PIPELINE__STEREOCHEMISTRY__{suffix}", raising=False)
    monkeypatch.delenv("BIOETL_PIPELINE__STEREOCHEMISTRY", raising=False)
    return Settings(_env_file=None)


@pytest.fixture(scope="module")
def configs_with_stereo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = Path(__file__).resolve().parents[4] / "configs"
    configs = tmp_path_factory.mktemp("stereo-config") / "configs"
    copytree(source, configs)
    entity = configs / "entities" / "chembl" / "molecule.yaml"
    raw = entity.read_text(encoding="utf-8")
    entity.write_text(
        raw.replace(
            "\n  batch_size:",
            "\n  stereochemistry:\n"
            "    enabled: true\n"
            "    max_isomers_limit: 32\n"
            "    try_embedding_mode: never\n"
            "  batch_size:",
            1,
        ),
        encoding="utf-8",
    )
    return configs


@pytest.fixture
def rdkit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings_api,
        "import_module",
        lambda _name: SimpleNamespace(rdkitVersion="2026.09.3"),
    )


def _resolve(
    args: list[str], settings: Settings, loader: PipelineConfigLoader
) -> tuple[PipelineRunContext, RuntimeConfig]:
    with run.make_context("run", ["--pipeline", PIPELINE, *args]) as click_ctx:
        cli_input = _build_run_command_input_from_options(click_ctx.params)
    request = prepare_run_request(
        service=CliRunOrchestrationService(),
        command_input=cli_input,
        exit_func=pytest.fail,
    )
    ctx = build_pipeline_context(PIPELINE, request.options, started_at=STARTED_AT)
    yaml_config = loader.load_pipeline_config(PIPELINE)
    runtime = resolve_runner_runtime_config(
        ctx=ctx,
        settings=settings,
        yaml_config=yaml_config,
        observability=OBSERVABILITY,
        default_health_check_mode="strict",
        assemble_vacuum_settings_fn=assemble_vacuum_settings,
        assemble_runtime_config_fn=assemble_runtime_config,
    )
    return ctx, runtime


def test_overrides_resolve_per_field(
    configs_with_stereo: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    rdkit: None,
) -> None:
    loader = PipelineConfigLoader(configs_with_stereo)
    _, runtime = _resolve([], settings, loader)
    assert runtime.stereochemistry is not None
    assert runtime.stereochemistry.to_payload() == {
        "enabled": True,
        "max_isomers_limit": 32,
        "try_embedding_mode": "never",
        "random_seed": 42,
        "policy_version": "1.0.0",
        "rdkit_version": "2026.09.3",
    }

    monkeypatch.setenv("BIOETL_PIPELINE__STEREOCHEMISTRY__MAX_ISOMERS_LIMIT", "64")
    monkeypatch.setenv("BIOETL_PIPELINE__STEREOCHEMISTRY__RANDOM_SEED", "17")
    _, runtime = _resolve(
        ["--try-embedding-mode", "always", "--stereo-random-seed", "0"],
        Settings(_env_file=None),
        loader,
    )
    assert runtime.stereochemistry is not None
    assert runtime.stereochemistry.policy.max_isomers_limit == 64
    assert (
        runtime.stereochemistry.policy.try_embedding_mode is StereoEmbeddingMode.ALWAYS
    )
    assert runtime.stereochemistry.policy.random_seed == 0


def test_default_and_explicit_disable_do_not_import_rdkit(
    configs_with_stereo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden_lookup(_name: str) -> str:
        pytest.fail("disabled policy imported RDKit")

    monkeypatch.setattr(settings_api, "import_module", forbidden_lookup)
    _, runtime = _resolve([], settings, PipelineConfigLoader(None))
    assert runtime.stereochemistry is None
    monkeypatch.setenv("BIOETL_PIPELINE__STEREOCHEMISTRY__ENABLED", "true")
    _, runtime = _resolve(
        ["--no-stereo-enabled"],
        Settings(_env_file=None),
        PipelineConfigLoader(configs_with_stereo),
    )
    assert runtime.stereochemistry is None


@pytest.mark.parametrize(
    ("flag", "value"),
    [("--max-isomers-limit", "0"), ("--try-embedding-mode", "unknown")],
)
def test_invalid_cli_overrides(flag: str, value: str) -> None:
    with pytest.raises(click.BadParameter):
        run.make_context("run", ["--pipeline", PIPELINE, flag, value])


@pytest.mark.parametrize(
    ("field", "value"),
    [("MAX_ISOMERS_LIMIT", "0"), ("TRY_EMBEDDING_MODE", "unknown")],
)
def test_invalid_environment_overrides(
    field: str, value: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(f"BIOETL_PIPELINE__STEREOCHEMISTRY__{field}", value)
    with pytest.raises(ValidationError, match=field.lower()):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_isomers_limit", 0),
        ("max_isomers_limit", True),
        ("try_embedding_mode", "unknown"),
    ],
)
def test_invalid_pipeline_yaml_overrides(field: str, value: object) -> None:
    with pytest.raises(ValidationError, match=f"stereochemistry.{field}"):
        PipelineYamlConfig.model_validate(
            {
                "pipeline_name": PIPELINE,
                "provider": "chembl",
                "entity_type": "molecule",
                "business_primary_keys": ["molecule_id"],
                "stereochemistry": {field: value},
            }
        )


def test_enabled_policy_requires_optional_dependency(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_rdkit(name: str) -> str:
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(settings_api, "import_module", no_rdkit)
    with pytest.raises(ValueError, match="requires a working RDKit"):
        _resolve(["--stereo-enabled"], settings, PipelineConfigLoader(None))


def test_policy_and_rdkit_version_change_effective_identity(
    settings: Settings, rdkit: None
) -> None:
    ctx, runtime = _resolve(["--stereo-enabled"], settings, PipelineConfigLoader(None))
    stereo = runtime.stereochemistry
    assert stereo is not None
    assert stereo.policy.max_isomers_limit == 1024
    assert stereo.policy.try_embedding_mode is StereoEmbeddingMode.POLYCYCLIC

    def identity(config: StereoExecutionConfig | None) -> str:
        artifact = create_effective_config_service().create_effective_config_artifact(
            pipeline_name=PIPELINE,
            pipeline_kind="standard",
            resolved_config={},
            runtime_overrides=build_runtime_overrides_snapshot(
                ctx, settings, stereo=config
            ),
            source_refs=[],
            required_persistence_profile="degraded_observable",
        )
        return artifact.effective_config_hash

    assert (
        len(
            {
                identity(None),
                identity(stereo),
                identity(
                    replace(stereo, policy=replace(stereo.policy, max_isomers_limit=7))
                ),
                identity(
                    replace(
                        stereo, policy=replace(stereo.policy, policy_version="2.0.0")
                    )
                ),
                identity(replace(stereo, rdkit_version="2027.3.1")),
            }
        )
        == 5
    )


def test_runtime_stereo_provenance_is_persisted(
    settings: Settings, rdkit: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIOETL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "bioetl.composition.runtime_builders.run_manifest_builder.register_pipeline_manifest_location_soft",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        "bioetl.composition.runtime_builders.run_manifest_builder.publish_live_root_without_failing_the_run",
        lambda **_kwargs: None,
    )
    settings = Settings(_env_file=None)
    loader = PipelineConfigLoader(None)
    yaml_config = loader.load_pipeline_config(PIPELINE)
    store = create_run_manifest_store(settings=settings, metrics=OBSERVABILITY.metrics)
    snapshots = {}
    for flags in ([], ["--stereo-enabled", "--max-isomers-limit", "16"]):
        ctx, runtime = _resolve(flags, settings, loader)
        ctx = replace(
            ctx,
            required_persistence_profile="degraded_observable",
            required_persistence_profile_opt_down=True,
        )
        refs, _ = create_run_manifest_with_effective_config(
            ctx=ctx,
            inputs=RunnerInputs(
                settings=settings,
                yaml_config=yaml_config,
                observability=OBSERVABILITY,
                runtime_config=runtime,
                filter_config=None,
                cached_bronze=ctx.cached_bronze,
            ),
            ledger_enabled=False,
        )
        manifest = store.get(refs.manifest_id)
        assert manifest is not None
        snapshots[bool(flags)] = manifest

    assert "stereochemistry" not in snapshots[False].runtime_config
    assert snapshots[True].runtime_config["stereochemistry"] == {
        "enabled": True,
        "max_isomers_limit": 16,
        "try_embedding_mode": "polycyclic",
        "random_seed": 42,
        "policy_version": "1.0.0",
        "rdkit_version": "2026.09.3",
    }
    assert (
        snapshots[True].execution_fingerprint != snapshots[False].execution_fingerprint
    )


def test_enabled_stereochemistry_rejects_a_toolkit_without_a_version(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        settings_api, "import_module", lambda _name: SimpleNamespace(rdkitVersion=" ")
    )
    with pytest.raises(ValueError, match="RDKit did not report its runtime version"):
        _resolve(["--stereo-enabled"], settings, PipelineConfigLoader(None))
