"""TC-RF-207. Preserve reviewed Gold data without transferring activity."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.enzyme_activity_profile import (
    ActivityProfile,
    load_activity_profile,
    replay_gold,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PROFILE = EVIDENCE / "14828"
COHORT = EVIDENCE / "14827"


@pytest.fixture(scope="module")
def profile() -> ActivityProfile:
    return load_activity_profile(ROOT)


def _controls() -> list[dict[str, Any]]:
    raw = (PROFILE / "controls.json").read_bytes()
    assert (
        sha256(raw).hexdigest()
        == json.loads((PROFILE / "profile.json").read_bytes())["controls_sha256"]
    )
    rows = json.loads(raw)
    assert isinstance(rows, list)
    return rows


def test_every_disposition_has_one_source(profile: ActivityProfile) -> None:
    sources = {}
    for packet in sorted(COHORT.glob("batch-*.csv")):
        with packet.open(encoding="utf-8", newline="") as stream:
            for position, row in enumerate(csv.DictReader(stream), 1):
                key = row["target_id"]
                assert key not in sources
                binding = profile.bindings[key]
                assert (binding.packet, binding.position) == (packet.name, position)
                assert (binding.reason, binding.affects, binding.disposition) == (
                    row["reason"],
                    row["affects"],
                    row["disposition"],
                )
                sources[key] = row["disposition"]
    assert len(sources) == len(profile.bindings) == 977
    assert Counter(sources.values()) == {"HOLD": 449, "PRESERVE": 528}
    assert profile.bindings["CHEMBL4105969"].reason == "complex_only"
    assert {
        b.affects for b in profile.bindings.values() if b.disposition == "PRESERVE"
    } == {"none"}
    receipt = json.loads((PROFILE / "receipt.json").read_bytes())
    assert receipt["records"] == 977 and receipt["new_assignments"] == 0
    assert (
        receipt["profile_sha256"]
        == sha256((PROFILE / "profile.json").read_bytes()).hexdigest()
    )
    assert receipt["dispositions"] == Counter(sources.values())
    assert receipt["before_sha256"] == receipt["after_sha256"]


def test_originals_preserve_all_five_parent_classes(profile: ActivityProfile) -> None:
    rows = _controls()
    assert {r["effective_class"] for r in rows} == {
        "Enzyme",
        "Transporter",
        "Receptor",
        "Ion Channel",
        "Other Protein Target",
    }
    for row in reversed(rows):
        original = dict(row)
        output, decision = profile.project(row)
        assert output == original and row == original
        assert decision == profile.bindings[row["target_id"]]
        row["effective_subclasses"] = '["Hydrolase"]'
        assert output == original


@pytest.mark.parametrize(
    "field",
    [
        "effective_class",
        "effective_subclasses",
        "iuphar_class",
        "iuphar_subclasses",
        "iuphar_family_paths",
        "local_subclasses",
        "ec_assignment_status",
        "ec_evidence",
        "target_subclass_evidence",
        "classification_evidence_refs",
        "local_rule_ids",
        "target_class_profile_sha256",
        "target_components",
        "target_id",
        "taxonomy_id",
        "_is_current",
    ],
)
def test_no_profile_or_evidence_substitution(
    profile: ActivityProfile, field: str
) -> None:
    for row in _controls():
        with pytest.raises(ValueError):
            profile.project(
                {**row, field: "{}" if field == "target_components" else "other"}
            )


@pytest.mark.parametrize("change", ["extra", "missing", "partner", "mixed", "role"])
def test_incompatible_binding(profile: ActivityProfile, change: str) -> None:
    row, other, *_ = _controls()
    if change == "extra":
        row["component_role_ref"] = "complex"
    elif change == "missing":
        del row["target_subgroup"]
    elif change == "partner":
        row["target_components"] = other["target_components"]
    elif change == "mixed":
        row["effective_subclasses"] = '["Ligase","Hydrolase"]'
        row["target_subclass_evidence"] = other["target_subclass_evidence"]
    else:
        row["target_components"] = row["target_components"].replace("Q9NSD9", "P00001")
    with pytest.raises(ValueError):
        profile.project(row)


def test_incomplete_or_duplicated_replay(profile: ActivityProfile) -> None:
    sample = _controls()
    with pytest.raises(ValueError, match="incomplete"):
        profile.replay(sample)
    with pytest.raises(ValueError, match="duplicate"):
        profile.replay(sample + sample)


@pytest.mark.parametrize("name", ["profile.json", "anchors.json"])
def test_forged_snapshot_fails_before_projection(tmp_path: Path, name: str) -> None:
    for source in (
        PROFILE / "profile.json",
        PROFILE / "anchors.json",
        COHORT / "manifest.json",
    ):
        path = tmp_path / source.relative_to(ROOT)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.read_bytes() + (b" " if source.name == name else b""))
    with pytest.raises(ValueError, match="checksum"):
        load_activity_profile(tmp_path)


def test_physical_activity_replay() -> None:
    raw = os.getenv("BIOETL_RF207_GOLD")
    if not raw:
        pytest.skip("Requires the versioned ChEMBL Gold v13 table")
    assert replay_gold(ROOT, Path(raw)) == json.loads(
        (PROFILE / "receipt.json").read_bytes()
    )
