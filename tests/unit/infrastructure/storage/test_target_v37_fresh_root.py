"""Fresh-root V37 baseline, cutover, interrupt and rollback (#14011)."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.infrastructure.storage import target_v37_fresh_root as fresh

pytestmark = pytest.mark.unit

_V36_FIELDS = tuple(sorted(target_classification_fields_for_version("3.6.0")))
_V37_FIELDS = tuple(sorted(target_classification_fields_for_version("3.7.0")))


def _write_pair(
    data_root: Path,
    owner: str,
    *,
    tag: str,
    fields: tuple[str, ...] = _V37_FIELDS,
    marker: str | None = EFFECTIVE_SUBCLASS_VERSION,
) -> None:
    data = {"target_id": [tag]}
    for field in fields:
        if field == EFFECTIVE_SUBCLASS_MARKER and marker is not None:
            data[field] = [marker]
        else:
            data[field] = [f"{field}:{tag}"]
    table = pa.table(data)
    for layer in ("silver", "gold"):
        path = data_root / "output" / layer / owner / "target"
        write_deltalake(str(path), table, mode="overwrite")


def _roots(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    occurrence = tmp_path / "reports" / "local" / "v37-cutover"
    legacy_config = tmp_path / "legacy" / "configs"
    legacy_data = tmp_path / "legacy" / "data"
    candidate_config = tmp_path / "candidate" / "configs"
    candidate_data = tmp_path / "candidate" / "data"
    for path in (legacy_config, candidate_config):
        path.mkdir(parents=True)
    for owner in ("chembl", "composite"):
        _write_pair(
            legacy_data,
            owner,
            fields=_V36_FIELDS,
            marker=None,
            tag=f"legacy-{owner}",
        )
        _write_pair(
            candidate_data,
            owner,
            marker=EFFECTIVE_SUBCLASS_VERSION,
            tag=f"cand-{owner}",
        )
    return occurrence, legacy_config, legacy_data, candidate_config, candidate_data


def test_matrix_and_phase0_refuse_v37_migrator() -> None:
    matrix = {
        (row["source"], row["destination"]): row["mode"]
        for row in fresh.target_v37_migration_matrix()
    }
    assert matrix[("V30", "V31")] == "executable"
    assert matrix[("V31", "V34")] == "isolated_rehearsal_only"
    assert matrix[("any", "V37")] == "fresh_root_qualification"
    decisions = {item["item"]: item for item in fresh.phase0_decisions()}
    assert "п.1" in decisions and "п.6" in decisions
    fresh.assert_migrator_matrix_unchanged()
    with pytest.raises(ValueError, match="fresh-root"):
        fresh.assert_v37_not_migrator_transition("V36", "V37")
    deltas = fresh.audit_v8_qualification_deltas()
    assert any("1.0.0→1.1.0" in item for item in deltas)
    assert any("#14025" in item for item in deltas)


def test_baseline_captures_four_destinations_and_markers(tmp_path: Path) -> None:
    _, config, data, _, _ = _roots(tmp_path)
    baseline = fresh.capture_baseline(
        release_id="release-legacy", config_root=config, data_root=data
    )
    assert len(baseline["tables"]) == 4
    assert {table["owner"] for table in baseline["tables"]} == {"chembl", "composite"}
    assert all(table["delta_version"] == 0 for table in baseline["tables"])
    # Real V36 legacy roots have no effective_subclass_projection_version column.
    assert all(table["marker"] is None for table in baseline["tables"])
    with pytest.raises(ValueError, match="1.1.0"):
        fresh.require_candidate_ready(baseline)


def test_baseline_accepts_legacy_v37_tables_with_marker_100(tmp_path: Path) -> None:
    data = tmp_path / "legacy-v37" / "data"
    config = tmp_path / "legacy-v37" / "configs"
    config.mkdir(parents=True)
    for owner in ("chembl", "composite"):
        _write_pair(data, owner, marker=fresh.LEGACY_MARKER, tag=f"legacy-{owner}")
    baseline = fresh.capture_baseline(
        release_id="release-legacy-v37", config_root=config, data_root=data
    )
    assert all(table["marker"] == fresh.LEGACY_MARKER for table in baseline["tables"])
    fresh.require_legacy_rollback_ready(baseline)


def test_legacy_rollback_requires_all_four_destinations(tmp_path: Path) -> None:
    data = tmp_path / "partial-legacy" / "data"
    config = tmp_path / "partial-legacy" / "configs"
    config.mkdir(parents=True)
    _write_pair(data, "chembl", marker=None, fields=_V36_FIELDS, tag="legacy-chembl")
    baseline = fresh.capture_baseline(
        release_id="release-partial", config_root=config, data_root=data
    )
    with pytest.raises(ValueError, match="all four Target destinations"):
        fresh.require_legacy_rollback_ready(baseline)


def test_interrupt_requires_matching_phase(tmp_path: Path) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-interrupt",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
    )
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    with pytest.raises(ValueError, match="match the current journal phase"):
        fresh.interrupt_cutover(occurrence, after="active")
    interrupted = fresh.interrupt_cutover(occurrence, after="switching_config")
    assert interrupted["interrupted_after"] == "switching_config"


def test_cutover_switch_interrupt_and_rollback_without_manual_edits(
    tmp_path: Path,
) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    journal = fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-1",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
    )
    assert journal["phase"] == "baseline"
    assert journal["instruction_version"] == fresh.INSTRUCTION_VERSION
    with pytest.raises(ValueError, match="stop writers"):
        fresh.switch_configuration(occurrence)

    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    interrupted = fresh.interrupt_cutover(occurrence, after="switching_config")
    assert interrupted["interrupted_after"] == "switching_config"
    active = fresh.read_active_binding(occurrence)
    assert Path(str(active["config_root"])) == candidate_config.resolve()
    assert Path(str(active["data_root"])) == legacy_data.resolve()

    rolled = fresh.rollback_cutover(occurrence)
    assert rolled["phase"] == "rolled_back"
    assert "interrupted_after" not in rolled
    restored = fresh.read_active_binding(occurrence)
    assert Path(str(restored["config_root"])) == legacy_config.resolve()
    assert Path(str(restored["data_root"])) == legacy_data.resolve()

    # Re-run a full switch after rollback using a fresh occurrence.
    second = tmp_path / "reports" / "local" / "v37-cutover-2"
    fresh.begin_cutover(
        occurrence_root=second,
        release_id="release-2",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
    )
    fresh.mark_writers_stopped(second)
    fresh.switch_configuration(second)
    active_journal = fresh.switch_tables(second)
    assert active_journal["phase"] == "active"
    binding = fresh.read_active_binding(second)
    assert Path(str(binding["config_root"])) == candidate_config.resolve()
    assert Path(str(binding["data_root"])) == candidate_data.resolve()
    candidate_baseline = active_journal["candidate_baseline"]
    assert all(
        table["marker"] == EFFECTIVE_SUBCLASS_VERSION
        for table in candidate_baseline["tables"]
    )
    assert all(table["delta_version"] == 0 for table in candidate_baseline["tables"])
    payload = json.loads((second / "cutover-journal.json").read_text(encoding="utf-8"))
    assert payload["artifact"] == fresh.ARTIFACT


def test_path_digest_stable_for_relative_and_absolute_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    monkeypatch.chdir(tmp_path)
    relative_legacy_config = Path("legacy") / "configs"
    relative_legacy_data = Path("legacy") / "data"
    relative_candidate_config = Path("candidate") / "configs"
    relative_candidate_data = Path("candidate") / "data"
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-relative",
        legacy_config_root=relative_legacy_config,
        legacy_data_root=relative_legacy_data,
        candidate_config_root=relative_candidate_config,
        candidate_data_root=relative_candidate_data,
    )
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    active = fresh.switch_tables(occurrence)
    assert active["phase"] == "active"
    binding = fresh.read_active_binding(occurrence)
    assert Path(str(binding["config_root"])) == candidate_config.resolve()
    assert Path(str(binding["data_root"])) == candidate_data.resolve()


def test_switch_tables_refuses_candidate_drift_after_begin(tmp_path: Path) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-drift",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
    )
    # Mutate Composite Silver/Gold after qualification with legacy marker 1.0.0.
    _write_pair(
        candidate_data,
        "composite",
        marker=fresh.LEGACY_MARKER,
        tag="drifted-composite",
    )
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    with pytest.raises(ValueError, match="candidate"):
        fresh.switch_tables(occurrence)
    binding = fresh.read_active_binding(occurrence)
    assert Path(str(binding["data_root"])) == legacy_data.resolve()
    journal = json.loads(
        (occurrence / "cutover-journal.json").read_text(encoding="utf-8")
    )
    assert journal["phase"] == "switching_config"
    assert all(
        table["marker"] == EFFECTIVE_SUBCLASS_VERSION
        for table in journal["candidate_baseline"]["tables"]
    )


def test_switch_tables_retries_from_switching_tables_phase(tmp_path: Path) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-retry",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
    )
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    journal = json.loads(
        (occurrence / "cutover-journal.json").read_text(encoding="utf-8")
    )
    journal["phase"] = "switching_tables"
    journal["active_data_root"] = str(candidate_data.resolve())
    (occurrence / "cutover-journal.json").write_text(
        json.dumps(journal, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    # Simulate an interrupted publish that still points at the legacy data root.
    (occurrence / "active-deployment.json").write_text(
        json.dumps(
            {
                "artifact": fresh.ARTIFACT,
                "schema_version": fresh.SCHEMA_VERSION,
                "instruction_version": fresh.INSTRUCTION_VERSION,
                "release_id": "release-retry",
                "config_root": str(candidate_config.resolve()),
                "data_root": str(legacy_data.resolve()),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    resumed = fresh.switch_tables(occurrence)
    assert resumed["phase"] == "active"
    binding = fresh.read_active_binding(occurrence)
    assert Path(str(binding["data_root"])) == candidate_data.resolve()
