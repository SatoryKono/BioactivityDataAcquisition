"""Contract tests for Composite Target historical replay and target.yaml binding."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from shutil import copy2, copytree

import pyarrow as pa
import pytest
import yaml
from deltalake import write_deltalake

from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly import target_classification_runtime
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.config.settings_api import Settings

pytestmark = pytest.mark.unit


def _isolated_composite_target_root(
    tmp_path: Path,
    *,
    gold_contract_version: str | object | None = ...,
) -> Path:
    """Create a configs_root with composites/target.yaml and NO entities/chembl/target.yaml."""
    configs_root = tmp_path / "configs"
    composites_dir = configs_root / "composites"
    copytree(resolve_repo_relative_path("configs/composites"), composites_dir)
    target_yaml = composites_dir / "target.yaml"
    payload = yaml.safe_load(target_yaml.read_text(encoding="utf-8"))
    if gold_contract_version is ...:
        payload["composite"].pop("gold_contract_version", None)
    else:
        payload["composite"]["gold_contract_version"] = gold_contract_version
    target_yaml.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    base_dir = configs_root / "base"
    base_dir.mkdir(parents=True, exist_ok=True)
    for rel in (
        "configs/base/composite.yaml",
        "configs/base/pipeline.yaml",
        "configs/quality/entities/composite/target.yaml",
    ):
        src = resolve_repo_relative_path(rel)
        if src.is_file():
            dst = configs_root / Path(rel).relative_to("configs")
            dst.parent.mkdir(parents=True, exist_ok=True)
            copy2(src, dst)
    return configs_root


@pytest.mark.parametrize("gold_version", [..., None, "1.7.0"])
def test_composite_target_missing_target_yaml_fails_closed_for_live_contract(
    tmp_path: Path, gold_version: object
) -> None:
    configs_root = _isolated_composite_target_root(
        tmp_path, gold_contract_version=gold_version
    )
    with pytest.raises(ValueError, match="entities/chembl/target.yaml"):
        load_composite_config("target", configs_root=configs_root)


@pytest.mark.parametrize("gold_version", ["1.1.0", "1.2.0", "1.5.0"])
def test_composite_target_with_explicit_gold_version_loads_without_target_yaml(
    tmp_path: Path, gold_version: str
) -> None:
    configs_root = _isolated_composite_target_root(
        tmp_path, gold_contract_version=gold_version
    )
    config = load_composite_config("target", configs_root=configs_root)
    assert config.gold_contract_version == gold_version


def test_historical_replay_rejects_unpinned_or_unknown_replay_mode(
    tmp_path: Path,
) -> None:
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    composite_cfg = load_composite_config("target")

    token = bind_target_classification_dependency({"replay_mode": "historical"})
    try:
        with pytest.raises(ValueError, match="requires a pinned target_config"):
            target_classification_runtime.build_composite_target_classification_stage(
                composite_cfg, settings=settings
            )
    finally:
        reset_target_classification_dependency(token)

    token = bind_target_classification_dependency({"replay_mode": "bypass"})
    try:
        with pytest.raises(
            ValueError, match="unsupported composite target replay_mode"
        ):
            target_classification_runtime.build_composite_target_classification_stage(
                composite_cfg, settings=settings
            )
    finally:
        reset_target_classification_dependency(token)


def test_historical_replay_allows_stage_none_only_for_legacy_1_1_0_off(
    tmp_path: Path,
) -> None:
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    base_target = load_pipeline_config("chembl_target")
    legacy_target = base_target.model_copy(
        update={
            "target_classification": base_target.target_classification.model_copy(
                update={
                    "mode": "off",
                    "table_contract": "3.0.0",
                }
            )
        }
    )
    legacy_composite = replace(
        load_composite_config("target"), gold_contract_version="1.1.0"
    )
    token = bind_target_classification_dependency(
        {
            "replay_mode": "historical",
            "target_config": legacy_target.model_dump(mode="json"),
        }
    )
    try:
        stage = (
            target_classification_runtime.build_composite_target_classification_stage(
                legacy_composite, settings=settings
            )
        )
        assert stage is None
    finally:
        reset_target_classification_dependency(token)


@pytest.mark.parametrize(
    ("gold_version", "table_contract", "expected_match"),
    [
        (None, "3.0.0", "are pinned explicitly"),
        ("1.1.0", None, "are pinned explicitly"),
        ("1.2.0", "3.0.0", "cannot replay without a classification stage"),
        ("1.6.0", "3.0.0", "cannot replay without a classification stage"),
        ("1.7.0", "3.0.0", "cannot replay without a classification stage"),
        ("1.7.0", None, "cannot replay without a classification stage"),
        ("1.1.0", "3.7.0", "require physical table contract 3.0.0"),
    ],
)
def test_historical_replay_rejects_stage_none_for_enriched_contracts(
    tmp_path: Path,
    gold_version: str | None,
    table_contract: str | None,
    expected_match: str,
) -> None:
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    base_target = load_pipeline_config("chembl_target")
    off_target = base_target.model_copy(
        update={
            "target_classification": base_target.target_classification.model_copy(
                update={
                    "mode": "off",
                    "table_contract": table_contract,
                }
            )
        }
    )
    composite_cfg = replace(
        load_composite_config("target"), gold_contract_version=gold_version
    )
    token = bind_target_classification_dependency(
        {
            "replay_mode": "historical",
            "target_config": off_target.model_dump(mode="json"),
        }
    )
    try:
        with pytest.raises(ValueError, match=expected_match):
            target_classification_runtime.build_composite_target_classification_stage(
                composite_cfg, settings=settings
            )
    finally:
        reset_target_classification_dependency(token)


def test_live_v17_builds_stage_and_enforces_partial_pair_destination_guard(
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
        _bind_target_destination_guard,
    )
    from bioetl.domain.types.merged_transaction import MergedTransactionTargets

    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    composite_cfg = load_composite_config("target")
    assert composite_cfg.gold_contract_version == "1.7.0"

    stage = target_classification_runtime.build_composite_target_classification_stage(
        composite_cfg, settings=settings
    )
    assert stage is not None

    silver = tmp_path / "data" / "output" / "silver" / "composite" / "target"
    gold = tmp_path / "data" / "output" / "gold" / "composite" / "target"
    targets = MergedTransactionTargets(
        silver_uri=str(silver.resolve()),
        gold_uri=str(gold.resolve()),
        silver_table="composite/target",
        gold_table="composite/target",
    )
    fake_storage = SimpleNamespace(merged_transaction_targets=lambda _s, _g: targets)

    # stage=None is unconditionally refused for 1.7.0
    with pytest.raises(ValueError, match="requires a classification stage"):
        _bind_target_destination_guard(composite_cfg, fake_storage, None)  # type: ignore[arg-type]

    # Clean pair binds validator to stage
    _bind_target_destination_guard(composite_cfg, fake_storage, stage)  # type: ignore[arg-type]

    # Once Silver is written without Gold, both pre-start guard and locked stage.seal refuse
    v37_fields = tuple(sorted(target_classification_fields_for_version("3.7.0")))
    write_deltalake(
        str(silver),
        pa.table(
            {
                "target_id": ["fixture"],
                **{
                    name: [
                        "1.1.0"
                        if name == "effective_subclass_projection_version"
                        else "fixture"
                    ]
                    for name in v37_fields
                },
            }
        ),
    )
    with pytest.raises(ValueError, match="complete Silver/Gold destination pair"):
        _bind_target_destination_guard(composite_cfg, fake_storage, stage)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="complete Silver/Gold destination pair"):
        stage.seal("run-partial-check", targets)


@pytest.mark.parametrize(
    ("gold", "physical", "expected"),
    [
        ("2.0.0", "3.7.0", "must be paired"),
        ("1.7.0", "3.6.0", "must be paired"),
        ("1.6.0", "3.5.0", "must be paired"),
        ("1.5.0", "3.4.0", "catalytic contract"),
        ("1.4.0", "3.3.0", "subclass contract"),
        ("1.3.0", "3.1.0", "detail contract"),
    ],
)
def test_composite_gold_rejects_incompatible_physical_contract(
    gold: str, physical: str, expected: str
) -> None:
    from bioetl.composition.bootstrap.assembly.storage import (
        validate_composite_gold_version,
    )

    with pytest.raises(ValueError, match=expected):
        validate_composite_gold_version(gold, physical)


@pytest.mark.parametrize("pipeline", ["composite_target", "composite_assay"])
def test_replay_rejects_unbound_pipeline_or_uncaptured_legacy_dependencies(
    pipeline: str,
) -> None:
    from unittest.mock import Mock

    from bioetl.composition.bootstrap.runtime.composite_merge_dependency_builder import (
        validate_replay_config,
    )

    config = Mock()
    config.name = "composite_target"
    config.dependencies = ("chembl_target",)
    with pytest.raises(ValueError, match="assay_replay_config_not_supported"):
        validate_replay_config(
            config, {"pipeline": pipeline, "version": "assay-parent-replay-v1"}
        )


@pytest.mark.asyncio
async def test_build_candidates_requires_gold_schema_before_staging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from bioetl.composition.bootstrap.runtime import (
        composite_merge_dependency_builder as builder,
    )

    schema = Mock(return_value=None)
    monkeypatch.setattr(builder, "resolve_composite_gold_schema", schema)
    with pytest.raises(
        ValueError, match="composite target Gold schema 1.2.0 is required"
    ):
        await builder.build_composite_candidates(Mock())
    schema.assert_called_once_with("target", version="1.2.0")
