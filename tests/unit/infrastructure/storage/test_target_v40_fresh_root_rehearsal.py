"""RF-113 pointer recovery for the isolated Target 4.0 / Composite 2.0 pair."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pyarrow as pa
import pytest
import yaml
from deltalake import write_deltalake

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage import target_v37_fresh_root as fresh
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    V40_REHEARSAL_ARTIFACT,
)
from bioetl.infrastructure.storage.target_v40_fresh_root_rehearsal import (
    capture_v40_baseline,
)
from scripts.ops.target_v37_fresh_root import main as cli

pytestmark = pytest.mark.unit
_CONFIGS = Path(__file__).resolve().parents[4] / "configs"
_ADMISSION = Path("reference/iuphar/candidate-v4/admission-v1.json")
_TARGET = Path("entities/chembl/target.yaml")
_COMPOSITE = Path("composites/target.yaml")


def _config(root: Path, *, candidate: bool) -> None:
    shutil.copytree(_CONFIGS / "base", root / "base")
    for relative in (
        _TARGET,
        Path("providers/chembl.yaml"),
        _COMPOSITE,
        Path("composites/field_groups/shared_policy.yaml"),
        Path("quality/entities/composite/target.yaml"),
        Path("reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        _ADMISSION,
    ):
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_CONFIGS / relative, destination)
    if candidate:
        target = yaml.safe_load((root / _TARGET).read_bytes())
        target["pipeline"]["target_classification"]["table_contract"] = "4.0.0"
        (root / _TARGET).write_text(yaml.safe_dump(target), encoding="utf-8")
        composite = yaml.safe_load((root / _COMPOSITE).read_bytes())
        composite["composite"]["gold_contract_version"] = "2.0.0"
        (root / _COMPOSITE).write_text(yaml.safe_dump(composite), encoding="utf-8")


def _pair(root: Path, *, marker: str) -> None:
    for owner in ("chembl", "composite"):
        for layer in ("silver", "gold"):
            table = pa.table(
                {"target_id": ["CHEMBL42"], EFFECTIVE_SUBCLASS_MARKER: [marker]}
            )
            write_deltalake(str(root / "output" / layer / owner / "target"), table)


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    occurrence = tmp_path / "reports/local/rollback"
    legacy_config = occurrence / "legacy/configs"
    legacy_data = occurrence / "legacy/data"
    candidate_config = occurrence / "candidate/configs"
    candidate_data = occurrence / "candidate/data"
    _config(legacy_config, candidate=False)
    _config(candidate_config, candidate=True)
    _pair(legacy_data, marker=EFFECTIVE_SUBCLASS_VERSION)
    _pair(candidate_data, marker=EFFECTIVE_SUBCLASS_V4_VERSION)
    return occurrence, legacy_config, legacy_data, candidate_config, candidate_data


def _begin(workspace: Path, roots: tuple[Path, Path, Path, Path, Path]) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="v40-local",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
        qualified_candidate=capture_v40_baseline(
            release_id="v40-local",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
        v40_rehearsal_workspace=workspace,
    )


@pytest.mark.parametrize("phase", ["switching_config", "active"])
def test_v40_legacy_four_tables_restore_after_either_interruption(
    tmp_path: Path, roots: tuple[Path, Path, Path, Path, Path], phase: str
) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    baseline = capture_v40_baseline(
        release_id="v40-local",
        config_root=legacy_config,
        data_root=legacy_data,
        candidate=False,
    )
    qualified = capture_v40_baseline(
        release_id="v40-local",
        config_root=candidate_config,
        data_root=candidate_data,
        candidate=True,
    )
    _begin(tmp_path, roots)
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    if phase == "active":
        fresh.switch_tables(occurrence)
        active = fresh.read_active_binding(occurrence)
        assert active["config_root"] == str(candidate_config)
        assert active["data_root"] == str(candidate_data)
    fresh.interrupt_cutover(occurrence, after=phase)
    rolled_back = fresh.rollback_cutover(occurrence)
    assert rolled_back["phase"] == "rolled_back"
    assert rolled_back["artifact"] == V40_REHEARSAL_ARTIFACT
    assert rolled_back["production_cutover"] is False
    assert fresh.rollback_cutover(occurrence) == rolled_back
    binding = fresh.read_active_binding(occurrence)
    assert binding["config_root"] == str(legacy_config)
    assert binding["data_root"] == str(legacy_data)
    assert binding["production_cutover"] is False
    with pytest.raises(ValueError, match="does not authorize ordinary writes"):
        fresh.require_cutover_writes_aligned(occurrence)
    assert (
        capture_v40_baseline(
            release_id="v40-local",
            config_root=legacy_config,
            data_root=legacy_data,
            candidate=False,
        )
        == baseline
    )
    assert (
        capture_v40_baseline(
            release_id="v40-local",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        )
        == qualified
    )
    assert len(baseline["tables"]) == 4
    assert all(table["content_sha256"] for table in baseline["tables"])

    # A rolled-back journal cannot conceal a displaced active binding on retry.
    binding_path = occurrence / "active-deployment.json"
    binding["data_root"] = str(candidate_data)
    binding_path.write_text(json.dumps(binding), encoding="utf-8")
    with pytest.raises(ValueError, match="binding differs from its baseline"):
        fresh.rollback_cutover(occurrence)


def test_v40_rehearsal_requires_same_keys(
    tmp_path: Path, roots: tuple[Path, Path, Path, Path, Path]
) -> None:
    occurrence, _, _, _, data = roots
    table = pa.table(
        {
            "target_id": ["CHEMBL99"],
            EFFECTIVE_SUBCLASS_MARKER: [EFFECTIVE_SUBCLASS_V4_VERSION],
        }
    )
    write_deltalake(str(data / "output/silver/chembl/target"), table, mode="overwrite")
    with pytest.raises(ValueError, match="same four table cohorts"):
        _begin(tmp_path, roots)
    assert not (occurrence / "cutover-journal.json").exists()


def test_v40_rehearsal_refuses_changed_table_bytes(
    tmp_path: Path, roots: tuple[Path, Path, Path, Path, Path]
) -> None:
    occurrence, _, _, _, data = roots
    _begin(tmp_path, roots)
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    (data / "output/silver/chembl/target/changed.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="differ from the qualified baseline"):
        fresh.switch_tables(occurrence)
    assert fresh.rollback_cutover(occurrence)["phase"] == "rolled_back"


def test_v40_rehearsal_refuses_unpinned_admission(
    roots: tuple[Path, Path, Path, Path, Path],
) -> None:
    _, _, _, config, data = roots
    path = config / _ADMISSION
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="candidate admission SHA-256"):
        capture_v40_baseline(
            release_id="v40-local", config_root=config, data_root=data, candidate=True
        )


def test_v40_rehearsal_rejects_unapproved_workspace(
    tmp_path: Path, roots: tuple[Path, Path, Path, Path, Path]
) -> None:
    with pytest.raises(ValueError, match="dedicated reports/local"):
        _begin(tmp_path / "reports", roots)


def test_v40_rehearsal_cli_uses_explicit_qualification_mode(
    tmp_path: Path, roots: tuple[Path, Path, Path, Path, Path]
) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    baseline = occurrence / "candidate-baseline.json"
    assert (
        cli(
            [
                "baseline",
                "--release-id",
                "v40-local",
                "--config-root",
                str(candidate_config),
                "--data-root",
                str(candidate_data),
                "--candidate",
                "--v40-rehearsal",
                "--output",
                str(baseline),
            ]
        )
        == 0
    )
    assert json.loads(baseline.read_bytes())["artifact"] == V40_REHEARSAL_ARTIFACT
    assert (
        cli(
            [
                "begin-cutover",
                "--release-id",
                "v40-local",
                "--occurrence-root",
                str(occurrence),
                "--legacy-config-root",
                str(legacy_config),
                "--legacy-data-root",
                str(legacy_data),
                "--candidate-config-root",
                str(candidate_config),
                "--candidate-data-root",
                str(candidate_data),
                "--candidate-baseline",
                str(baseline),
                "--v40-rehearsal-workspace",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert fresh.read_active_binding(occurrence)["production_cutover"] is False
