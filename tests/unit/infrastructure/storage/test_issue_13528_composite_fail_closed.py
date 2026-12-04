"""Composite paths must never silently invoke the paired migration engine."""

from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
)

pytestmark = pytest.mark.unit


def test_composite_paths_fail_before_any_workspace_mutation(tmp_path: Path) -> None:
    paths = TargetMigrationPaths(
        workspace=tmp_path,
        silver=tmp_path / "silver",
        gold=tmp_path / "gold",
        assay=tmp_path / "assay",
        config=tmp_path / "config",
        candidate_silver=tmp_path / "candidate-silver",
        candidate_gold=tmp_path / "candidate-gold",
        candidate_config=tmp_path / "candidate-config",
        backup=tmp_path / "backup",
    )
    composite = {
        "composite_silver": tmp_path / "composite-silver",
        "composite_gold": tmp_path / "composite-gold",
        "candidate_composite_silver": tmp_path / "candidate-composite-silver",
        "candidate_composite_gold": tmp_path / "candidate-composite-gold",
        "composite_config": tmp_path / "composite-config",
        "candidate_composite_config": tmp_path / "candidate-composite-config",
    }
    for name, path in composite.items():
        with pytest.raises(
            ValueError,
            match="composite migration requires all four table paths and both configs",
        ):
            replace(paths, **{name: path}).checked()
    with pytest.raises(ValueError, match="four-table promotion is disabled"):
        replace(paths, **composite).checked()
    assert list(tmp_path.iterdir()) == []
    assert set(paths.checked()) == {
        "silver",
        "gold",
        "assay",
        "config",
        "candidate_silver",
        "candidate_gold",
        "candidate_config",
        "backup",
    }
