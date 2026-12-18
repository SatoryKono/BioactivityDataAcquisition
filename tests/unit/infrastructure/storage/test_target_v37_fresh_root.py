"""Fresh-root V37 baseline, cutover, interrupt and rollback (#14011)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.infrastructure.storage import target_v37_fresh_root as fresh
from bioetl.infrastructure.storage import target_v37_fresh_root_baseline as baseline_io

pytestmark = pytest.mark.unit

_CONFIGS = Path(__file__).resolve().parents[4] / "configs"
_PROFILE = Path("reference/iuphar/2026.3.1/profile-gold-family-v3.1.json")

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
    legacy_config.mkdir(parents=True)
    shutil.copytree(_CONFIGS / "base", candidate_config / "base")
    for relative in (
        Path("entities/chembl/target.yaml"),
        Path("providers/chembl.yaml"),
        Path("composites/target.yaml"),
        Path("composites/field_groups/shared_policy.yaml"),
        Path("quality/entities/composite/target.yaml"),
        _PROFILE,
    ):
        destination = candidate_config / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_CONFIGS / relative, destination)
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
    assert all(table.get("key_set_sha256") for table in baseline["tables"])
    with pytest.raises(ValueError, match="RF-113 release pins"):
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
        qualified_candidate=fresh.capture_baseline(
            release_id="release-interrupt",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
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
    qualified = fresh.capture_baseline(
        release_id="release-1",
        config_root=candidate_config,
        data_root=candidate_data,
        candidate=True,
    )
    assert "release_pins" in qualified
    assert all(table.get("key_set_sha256") for table in qualified["tables"])
    journal = fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="release-1",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
        qualified_candidate=qualified,
    )
    assert journal["phase"] == "baseline"
    assert journal["instruction_version"] == fresh.INSTRUCTION_VERSION
    with pytest.raises(ValueError, match="stop writers"):
        fresh.switch_configuration(occurrence)

    stopped = fresh.mark_writers_stopped(occurrence)
    legacy_before = stopped["legacy_baseline"]
    fresh.switch_configuration(occurrence)
    interrupted = fresh.interrupt_cutover(occurrence, after="switching_config")
    assert interrupted["interrupted_after"] == "switching_config"
    active = fresh.read_active_binding(occurrence)
    assert Path(str(active["config_root"])) == legacy_config.resolve()
    assert Path(str(active["data_root"])) == legacy_data.resolve()
    fresh.readback_matches_baseline(
        legacy_before,
        fresh.capture_baseline(
            release_id="release-1",
            config_root=legacy_config,
            data_root=legacy_data,
        ),
    )

    rolled = fresh.rollback_cutover(occurrence)
    assert rolled["phase"] == "rolled_back"
    assert "interrupted_after" not in rolled
    restored = fresh.read_active_binding(occurrence)
    assert Path(str(restored["config_root"])) == legacy_config.resolve()
    assert Path(str(restored["data_root"])) == legacy_data.resolve()
    fresh.readback_matches_baseline(
        legacy_before,
        fresh.capture_baseline(
            release_id="release-1",
            config_root=legacy_config,
            data_root=legacy_data,
        ),
    )

    # Re-run a full switch after rollback using a fresh occurrence.
    second = tmp_path / "reports" / "local" / "v37-cutover-2"
    fresh.begin_cutover(
        occurrence_root=second,
        release_id="release-2",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
        qualified_candidate=fresh.capture_baseline(
            release_id="release-2",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
    )
    second_stopped = fresh.mark_writers_stopped(second)
    second_legacy = second_stopped["legacy_baseline"]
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
    assert fresh.rollback_cutover(second)["phase"] == "rolled_back"
    fresh.readback_matches_baseline(
        second_legacy,
        fresh.capture_baseline(
            release_id="release-2",
            config_root=legacy_config,
            data_root=legacy_data,
        ),
    )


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
        qualified_candidate=fresh.capture_baseline(
            release_id="release-relative",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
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
        qualified_candidate=fresh.capture_baseline(
            release_id="release-drift",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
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
        qualified_candidate=fresh.capture_baseline(
            release_id="release-retry",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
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
    # Simulate an interrupted publish that still points at both legacy roots.
    (occurrence / "active-deployment.json").write_text(
        json.dumps(
            {
                "artifact": fresh.ARTIFACT,
                "schema_version": fresh.SCHEMA_VERSION,
                "instruction_version": fresh.INSTRUCTION_VERSION,
                "release_id": "release-retry",
                "config_root": str(legacy_config.resolve()),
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


def _open_test_rehearsal(
    roots: tuple[Path, Path, Path, Path, Path],
) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id="test-pins",
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
        qualified_candidate=fresh.capture_baseline(
            release_id="test-pins",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        ),
    )


def test_stop_pins_writes_committed_since_begin_for_rollback(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    occurrence, legacy_config, legacy_data, _, _ = roots
    _open_test_rehearsal(roots)
    _write_pair(
        legacy_data, "chembl", fields=_V36_FIELDS, marker=None, tag="last-legacy-write"
    )

    frozen = fresh.mark_writers_stopped(occurrence)["legacy_baseline"]
    assert {table["delta_version"] for table in frozen["tables"]} == {0, 1}

    fresh.switch_configuration(occurrence)
    assert fresh.switch_tables(occurrence)["phase"] == "active"
    assert fresh.rollback_cutover(occurrence)["phase"] == "rolled_back"
    binding = fresh.read_active_binding(occurrence)
    assert Path(str(binding["config_root"])) == legacy_config.resolve()
    assert Path(str(binding["data_root"])) == legacy_data.resolve()


def test_legacy_drift_after_stop_cannot_be_repinned_or_published(
    tmp_path: Path,
) -> None:
    roots = _roots(tmp_path)
    occurrence, _, legacy_data, _, _ = roots
    _open_test_rehearsal(roots)
    stopped = fresh.mark_writers_stopped(occurrence)
    previous_binding = fresh.read_active_binding(occurrence)
    _write_pair(
        legacy_data, "chembl", fields=_V36_FIELDS, marker=None, tag="unexpected-write"
    )

    assert fresh.mark_writers_stopped(occurrence) == stopped
    fresh.switch_configuration(occurrence)
    with pytest.raises(ValueError, match="differ from the rollback baseline"):
        fresh.switch_tables(occurrence)
    assert fresh.read_active_binding(occurrence) == previous_binding


def test_begin_refuses_aliased_data_roots_before_writing(tmp_path: Path) -> None:
    occurrence, legacy_config, _, candidate_config, candidate_data = _roots(tmp_path)
    with pytest.raises(ValueError, match="roots must be disjoint"):
        fresh.begin_cutover(
            occurrence_root=occurrence,
            release_id="alias",
            legacy_config_root=legacy_config,
            legacy_data_root=candidate_data / "output" / "..",
            candidate_config_root=candidate_config,
            candidate_data_root=candidate_data,
            qualified_candidate={},
        )
    assert not occurrence.exists()


@pytest.mark.parametrize("side", ["legacy", "candidate"])
def test_begin_refuses_occurrence_inside_configuration(
    tmp_path: Path, side: str
) -> None:
    _, legacy_config, legacy_data, candidate_config, candidate_data = _roots(tmp_path)
    config_root = legacy_config if side == "legacy" else candidate_config
    occurrence = config_root / "rehearsal"
    with pytest.raises(ValueError, match="occurrence must be outside"):
        fresh.begin_cutover(
            occurrence_root=occurrence,
            release_id="nested-occurrence",
            legacy_config_root=legacy_config,
            legacy_data_root=legacy_data,
            candidate_config_root=candidate_config,
            candidate_data_root=candidate_data,
            qualified_candidate={},
        )
    assert not occurrence.exists()


@pytest.mark.parametrize(
    ("reference", "source_relative_path"),
    [
        (
            "../quality/entities/composite/target.yaml",
            "quality/entities/composite/target.yaml",
        ),
        (
            "field_groups/shared_policy.yaml",
            "composites/field_groups/shared_policy.yaml",
        ),
    ],
)
def test_candidate_baseline_refuses_external_composite_config(
    tmp_path: Path, reference: str, source_relative_path: str
) -> None:
    _, _, _, candidate_config, candidate_data = _roots(tmp_path)
    outside = candidate_config.parent / "outside.yaml"
    shutil.copyfile(candidate_config / source_relative_path, outside)
    composite_yaml = candidate_config / "composites/target.yaml"
    raw = composite_yaml.read_text(encoding="utf-8")
    assert reference in raw
    composite_yaml.write_text(
        raw.replace(reference, "../../outside.yaml"), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="external config dependency must be inside"):
        fresh.capture_baseline(
            release_id="external-dependency",
            config_root=candidate_config,
            data_root=candidate_data,
            candidate=True,
        )


@pytest.mark.parametrize("drift", ["configuration", "delta_id", "dq"])
def test_switch_keeps_both_legacy_pointers_on_drift(tmp_path: Path, drift: str) -> None:
    roots = _roots(tmp_path)
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    _open_test_rehearsal(roots)
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    if drift == "configuration":
        (candidate_config / "extra.yaml").write_text("changed: true", encoding="utf-8")
    elif drift == "dq":
        dq_config = candidate_config / "quality/entities/composite/target.yaml"
        original = dq_config.read_text(encoding="utf-8")
        assert "soft_fail_threshold: 0.1" in original
        dq_config.write_text(
            original.replace("soft_fail_threshold: 0.1", "soft_fail_threshold: 0.2"),
            encoding="utf-8",
        )
    else:
        path = candidate_data / "output/silver/chembl/target/_delta_log"
        transaction = path / "00000000000000000000.json"
        actions = [
            json.loads(line)
            for line in transaction.read_text(encoding="utf-8").splitlines()
        ]
        metadata = next(
            action["metaData"] for action in actions if "metaData" in action
        )
        metadata["id"] = "eba05a9f-5c24-4860-93e1-b09549713c30"
        transaction.write_text(
            "\n".join(json.dumps(action) for action in actions) + "\n", encoding="utf-8"
        )
    with pytest.raises(ValueError, match="differ from the qualified baseline"):
        fresh.switch_tables(occurrence)
    active = fresh.read_active_binding(occurrence)
    assert Path(str(active["config_root"])) == legacy_config.resolve()
    assert Path(str(active["data_root"])) == legacy_data.resolve()


def test_begin_requires_the_previously_qualified_baseline(tmp_path: Path) -> None:
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    with pytest.raises(ValueError, match="differ from the qualified baseline"):
        fresh.begin_cutover(
            occurrence_root=occurrence,
            release_id="different-release",
            legacy_config_root=legacy_config,
            legacy_data_root=legacy_data,
            candidate_config_root=candidate_config,
            candidate_data_root=candidate_data,
            qualified_candidate=fresh.capture_baseline(
                release_id="qualified",
                config_root=candidate_config,
                data_root=candidate_data,
                candidate=True,
            ),
        )
    assert not occurrence.exists()


def test_rollback_refuses_changed_legacy_config(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    occurrence, legacy_config, _, candidate_config, _ = roots
    _open_test_rehearsal(roots)
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    fresh.switch_tables(occurrence)
    (legacy_config / "changed.yaml").write_text("changed: true", encoding="utf-8")
    with pytest.raises(ValueError, match="differ from the rollback baseline"):
        fresh.rollback_cutover(occurrence)
    active = fresh.read_active_binding(occurrence)
    assert Path(str(active["config_root"])) == candidate_config.resolve()


@pytest.mark.parametrize(
    ("phase", "finish_write", "snapshot_matches"),
    [
        ("switching_config", False, True),
        ("switching_config", True, True),
        ("active", True, True),
        ("active", True, False),
    ],
)
def test_historical_journal_only_supports_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    finish_write: bool,
    snapshot_matches: bool,
) -> None:
    roots = _roots(tmp_path)
    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = roots
    _open_test_rehearsal(roots)
    if finish_write:
        _write_pair(
            legacy_data,
            "chembl",
            fields=_V36_FIELDS,
            marker=None,
            tag="last-legacy-write",
        )

    path = occurrence / "cutover-journal.json"
    journal = json.loads(path.read_bytes())
    active_data = candidate_data if phase == "active" else legacy_data
    journal.update(
        schema_version=1,
        phase=phase,
        writers_stopped=True,
        active_config_root=str(candidate_config.resolve()),
        active_data_root=str(active_data.resolve()),
    )
    for name in ("legacy_baseline", "candidate_baseline"):
        baseline = journal[name]
        baseline["schema_version"] = 1
        baseline.pop("config_sha256")
        baseline.pop("profile_sha256", None)
        for table in baseline["tables"]:
            table.pop("delta_table_id")
            table.pop("delta_schema_sha256")
            table.pop("key_set_sha256", None)
    if not snapshot_matches:
        journal["legacy_baseline"]["tables"][0]["row_count"] = 99
    path.write_text(json.dumps(journal), encoding="utf-8")
    binding = fresh.read_active_binding(occurrence)
    binding.update(
        schema_version=1,
        config_root=journal["active_config_root"],
        data_root=journal["active_data_root"],
    )
    (occurrence / "active-deployment.json").write_text(
        json.dumps(binding), encoding="utf-8"
    )
    if phase == "switching_config":
        with pytest.raises(ValueError, match="start a new rehearsal"):
            fresh.switch_tables(occurrence)

    def forbid_config_scan(_config_root: Path) -> str:
        pytest.fail("V1 rollback attempted to inspect the configuration tree")

    monkeypatch.setattr(baseline_io, "_config_digest", forbid_config_scan)
    if not snapshot_matches:
        with pytest.raises(ValueError, match="differ from the rollback baseline"):
            fresh.rollback_cutover(occurrence)
        assert fresh.read_active_binding(occurrence) == binding
        return

    assert fresh.rollback_cutover(occurrence)["phase"] == "rolled_back"
    restored = fresh.read_active_binding(occurrence)
    assert Path(str(restored["config_root"])) == legacy_config.resolve()
    assert Path(str(restored["data_root"])) == legacy_data.resolve()
    table = DeltaTable(str(fresh.destination_pairs(legacy_data)[0].gold))
    assert table.version() == int(finish_write)
    assert table.to_pyarrow_table(columns=["target_id"]).column(
        "target_id"
    ).to_pylist() == ["last-legacy-write" if finish_write else "legacy-chembl"]
