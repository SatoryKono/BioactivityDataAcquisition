"""Verify that activation checks apply to both resolved storage destinations."""

from unittest.mock import MagicMock, call

import pytest

from bioetl.composition.factories.services import preflight
from bioetl.infrastructure.config.stereochemistry_profile import (
    resolve_stereochemistry_schema,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def molecule_pipeline() -> MagicMock:
    pipeline = MagicMock()
    pipeline.config.pipeline_name = "chembl_molecule"
    pipeline.config.effective_silver_table = "silver.molecule"
    pipeline.config.effective_gold_table = "gold.molecule"
    pipeline.runtime.dry_run = False
    pipeline.runtime.run_type.value = "incremental"
    return pipeline


@pytest.fixture
def stereo_config() -> MagicMock:
    return MagicMock(
        pipeline_name="chembl_molecule", stereochemistry_output_schema="v1", sink={}
    )


def test_stereochemistry_preflight_uses_both_actual_table_paths(
    molecule_pipeline: MagicMock,
    stereo_config: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = molecule_pipeline.services.storage
    storage.silver._resolve_table_path.return_value = "isolated/silver"
    storage.gold._resolve_table_path.return_value = "isolated/gold"
    validate = MagicMock()
    monkeypatch.setattr(preflight, "assert_stereochemistry_table_migrated", validate)
    profile = resolve_stereochemistry_schema(stereo_config, molecule_pipeline.runtime)
    assert profile is not None
    check = preflight._dependency_validator(molecule_pipeline, stereo_config)
    assert check is not None
    check()
    storage.silver._resolve_table_path.assert_called_once_with("silver.molecule")
    storage.gold._resolve_table_path.assert_called_once_with("gold.molecule")
    assert validate.call_args_list == [
        call("isolated/silver", gold_contract=None),
        call("isolated/gold", gold_contract=profile.gold),
    ]


@pytest.mark.parametrize("run_type", ["backfill", "rebuild"])
def test_stereochemistry_requires_incremental_writes_but_allows_dry_run(
    molecule_pipeline: MagicMock, stereo_config: MagicMock, run_type: str
) -> None:
    molecule_pipeline.runtime.run_type.value = run_type
    check = preflight._dependency_validator(molecule_pipeline, stereo_config)
    assert check is not None
    with pytest.raises(ValueError, match="requires an incremental run"):
        check()
    molecule_pipeline.runtime.dry_run = True
    check()
    assert not molecule_pipeline.services.storage.mock_calls


def test_disabled_schema_does_not_require_migration_or_table_paths(
    molecule_pipeline: MagicMock, stereo_config: MagicMock
) -> None:
    stereo_config.stereochemistry_output_schema = None
    molecule_pipeline.runtime.stereochemistry = None
    preflight._validate_stereochemistry_dependencies(molecule_pipeline, stereo_config)
    assert not molecule_pipeline.services.storage.mock_calls


def test_stereochemistry_rejects_missing_table_resolver(
    molecule_pipeline: MagicMock, stereo_config: MagicMock
) -> None:
    molecule_pipeline.services.storage.silver = None
    check = preflight._dependency_validator(molecule_pipeline, stereo_config)
    assert check is not None
    with pytest.raises(TypeError, match="actual silver table path resolver"):
        check()


def test_target_preflight_rejects_missing_gold_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = MagicMock()
    pipeline.config.pipeline_name = "chembl_target"
    pipeline.services.storage.gold = None
    pipeline.runtime.dry_run = False
    pipeline.runtime.exact_replay = False
    config = MagicMock()
    validate = MagicMock()
    monkeypatch.setattr(preflight, "validate_target_runtime_dependency", validate)
    check = preflight._dependency_validator(pipeline, config)
    assert check is not None
    with pytest.raises(TypeError, match="actual Silver and Gold table path resolvers"):
        check()
    validate.assert_called_once_with(config, exact_replay=False, dry_run=False)
