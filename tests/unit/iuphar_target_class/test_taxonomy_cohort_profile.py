"""Test the read-only research binding to the full TC-RF-220 disposition."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.taxonomy_cohort_profile import (
    Layer,
    TaxonomyCohortProfile,
    load_cohort_profile,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
R = ROOT / "reports/evidence"
PROFILE = R / "14822"
COHORT = R / "14821"
LAYERS: tuple[Layer, ...] = ("silver", "gold")
type Record = dict[str, Any]


@pytest.fixture(scope="module")
def profile() -> TaxonomyCohortProfile:
    return load_cohort_profile(ROOT)


@pytest.fixture
def controls() -> Record:
    raw = (PROFILE / "controls.json").read_bytes()
    assert (
        sha256(raw).hexdigest()
        == json.loads((PROFILE / "profile.json").read_bytes())["controls_sha256"]
    )
    data = json.loads(raw)
    assert isinstance(data, dict)
    return data


def test_every_binding_has_a_unique_origin_and_no_new_grant(
    profile: TaxonomyCohortProfile,
) -> None:
    seen = set()
    for path in sorted(COHORT.glob("batch-*.csv")):
        with path.open(encoding="utf-8", newline="") as source:
            for pos, row in enumerate(csv.DictReader(source), 1):
                key = row["target_id"]
                assert key not in seen
                seen.add(key)
                entry = profile.decisions[key]
                assert (entry.packet, entry.position) == (path.name, pos)
                assert entry.component_record == row["component_record"]
                assert entry.release == "NO_GO" and entry.role_hold == row["role_hold"]
                assert (entry.rf214, entry.rf216_disabled) == (
                    row["rf214"],
                    row["rf216_disabled"],
                )
                assert entry.registry_reason == row["registry_reason"]
                assert entry.registry_scope == row["registry_scope"]
    assert len(seen) == len(profile.decisions) == 11055
    assert Counter(d.decision for d in profile.decisions.values()) == {
        "PRESERVE_BASELINE": 8163,
        "DENY_L2D": 979,
        "SILVER_ONLY": 1572,
        "KEEP_QUARANTINE": 341,
    }
    assert sum(bool(d.rf216_disabled) for d in profile.decisions.values()) == 83


def test_existing_labels_and_rejections_are_preserved(
    profile: TaxonomyCohortProfile, controls: Record
) -> None:
    original = json.dumps(controls)
    decisions: Counter[str] = Counter()
    for layer in LAYERS:
        for row in controls[layer]:
            projected, entry = profile.project(layer, row)
            assert projected == row
            decisions[entry.decision] += 1
            if layer == "gold":
                silver = dict(row)
                del silver["_is_current"]
                silver["taxonomy_id"] = int(silver["taxonomy_id"])
                assert profile.project("silver", silver) == (silver, entry)
    assert decisions["DENY_L2D"] >= 6 and decisions["PRESERVE_BASELINE"] >= 1
    assert decisions["SILVER_ONLY"] == 1
    assert json.dumps(controls) == original


@pytest.mark.parametrize(
    "field",
    [
        "target_id",
        "entity_id",
        "target_components",
        "target_class_profile_sha256",
        "effective_class",
        "effective_subclasses",
        "iuphar_class",
        "iuphar_subclasses",
        "primary_component_id",
        "taxonomy_id",
        "_is_current",
    ],
)
def test_reject_replacements_and_incomplete_input(
    profile: TaxonomyCohortProfile, controls: Record, field: str
) -> None:
    for row in controls["gold"]:
        with pytest.raises(ValueError):
            profile.project("gold", {**row, field: "changed"})
        incomplete = row.copy()
        del incomplete[field]
        with pytest.raises(ValueError, match="fields"):
            profile.project("gold", incomplete)


@pytest.mark.parametrize(
    "name", ["activation_id", "component_role_ref", "operation", "release_sha256"]
)
def test_annotation_is_an_operation_even_on_unchanged_labels(
    profile: TaxonomyCohortProfile, controls: Record, name: str
) -> None:
    with pytest.raises(ValueError, match="fields"):
        profile.project("gold", {**controls["gold"][0], name: None})


def test_no_transfer_between_layers_or_subjects(
    profile: TaxonomyCohortProfile, controls: Record
) -> None:
    row = controls["silver"][0]
    with pytest.raises(ValueError, match="layer"):
        profile.project("gold", {**row, "_is_current": True})
    key = next(k for k, v in profile.decisions.items() if not v.includes("silver"))
    with pytest.raises(ValueError, match="layer"):
        profile.project("silver", {**row, "target_id": key})
    with pytest.raises(ValueError, match="unreviewed"):
        profile.project(
            "gold",
            {**controls["gold"][0], "target_id": controls["gold"][1]["target_id"]},
        )
    for taxon in (True, 9606.1, None):
        with pytest.raises(ValueError, match="taxonomy"):
            profile.project("silver", {**row, "taxonomy_id": taxon})
    with pytest.raises(ValueError, match="repeated"):
        profile.replay("gold", controls["gold"] * 2)
    with pytest.raises(ValueError, match="missing"):
        profile.replay("silver", [row])


@pytest.mark.parametrize(
    "name",
    [
        "profile.json",
        "selection.json",
        "receipt.json",
        "batch-01.csv",
        "mapping.json",
        "eligibility.csv",
        "profile-binding.json",
    ],
)
def test_independent_source_pin(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    read = Path.read_bytes

    def changed(path: Path) -> bytes:
        if name == "batch-01.csv" and path.parent != COHORT:
            return read(path)
        return b"{}" if path.name == name else read(path)

    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(ValueError, match="changed"):
        load_cohort_profile(ROOT)


def _actual(profile: TaxonomyCohortProfile, folder: Path) -> Record:
    from deltalake import DeltaTable

    selection = json.loads((COHORT / "selection.json").read_bytes())
    info = {}
    for layer in LAYERS:
        spec = selection["physical"][layer]
        location = folder / layer / "chembl/target"
        table = DeltaTable(str(location), version=spec["version"])
        assert table.metadata().id == spec["delta_id"]
        assert [Path(p).name for p in table.file_uris()] == [spec["file"]]
        (part,) = location.rglob(spec["file"])
        assert sha256(part.read_bytes()).hexdigest() == spec["file_sha256"]
        rows = table.to_pyarrow_table(columns=list(profile.fields(layer))).to_pylist()
        replay = profile.replay(layer, rows)
        assert replay == profile.replay(layer, reversed(rows))
        assert replay["before"] == replay["after"] and replay["rows"] == spec["rows"]
        info[layer] = replay
    return {
        "version": profile.version,
        "research_sha256": profile.research_sha256,
        "target": info,
        "release_authorized": False,
        "admitted_operations": [],
    }


def test_replay_real_target(profile: TaxonomyCohortProfile) -> None:
    folder = os.environ.get("BIOETL_RF220_TABLES")
    if not folder:
        pytest.skip("set BIOETL_RF220_TABLES to the external archive")
    assert _actual(profile, Path(folder)) == json.loads(
        (PROFILE / "receipt.json").read_bytes()
    )
