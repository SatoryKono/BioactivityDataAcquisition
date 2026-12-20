"""RF-217 version 1 stays bound to its historical cohort and cannot admit a write."""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import pytest

from iuphar_target_class import taxonomy_profile as registry

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "reports/evidence/14860"


@pytest.fixture(scope="module")
def profile():
    return registry.load_historical_profile(ROOT)


@pytest.fixture
def cases():
    return json.loads((FOLDER / "controls.json").read_bytes())


def test_replay_matches_receipt_and_preserves_the_original_records(profile, cases):
    before = json.dumps(cases)
    report = json.loads((FOLDER / "receipt.json").read_bytes())
    observed = profile.replay(cases)
    assert observed == profile.replay(reversed(cases))
    assert observed == {k: report[k] for k in observed}
    assert (
        observed["release_sha256"] is None and observed["release_authorized"] is False
    )
    assert observed["gating_enabled"] is False
    assert observed["catalog_application"] == "DISABLED"
    assert json.dumps(cases) == before
    outcomes = observed["decisions"]
    assert len(outcomes) == len(profile.entries) == 6
    assert Counter(x["axis"] for x in outcomes) == {"family": 5, "catalysis": 1}
    assert all(
        x["component_role"] == "unknown" and x["l2d"] == "DENIED" for x in outcomes
    )
    assert Counter(x["reason"] for x in outcomes) == {
        "NO_L2D_REAUTHORIZATION": 2,
        "RF102_PARENT_HOLD": 4,
    }


def test_lookup_is_indexed_by_axis_and_alias_and_returns_an_isolated_copy(
    profile, cases
):
    by_id = {r["target_id"]: r for r in cases}
    for key, raw in profile.entries.items():
        row = by_id[key[1]]
        axis = key[0]
        original = json.loads(raw)
        lookup = profile.resolve(row, axis)
        assert lookup == original
        assert key in profile.aliases[tuple(lookup["alias"])]
        lookup["key"]["accession"] = "other"
        lookup["component_role"]["value"] = "catalytic"
        assert profile.resolve(row, axis) == original
        with pytest.raises(ValueError, match="outside historical"):
            profile.resolve(row, "activation")
    with pytest.raises(TypeError):
        profile.entries[("extra",)] = b"{}"


@pytest.mark.parametrize(
    ("column", "new_value"),
    [
        ("target_id", "CHEMBL0"),
        ("entity_id", "chembl:CHEMBL0"),
        ("target_class_profile_sha256", "foreign"),
        ("taxonomy_id", 0.5),
        ("taxonomy_id", None),
        ("target_components", "[]"),
        ("component_descriptions", "[]"),
        ("effective_subclasses", '["Hydrolase"]'),
        ("effective_class", "Transporter"),
        ("local_subclasses", '["Hydrolase"]'),
        ("iuphar_subclasses", '["Hydrolase"]'),
        ("classification_evidence_refs", "changed"),
        ("target_subclass_evidence", "changed"),
        ("component_role_ref", "unverified"),
        ("gating_mechanism", "voltage"),
        ("_is_current", False),
    ],
)
def test_changed_row_fails_closed(profile, cases, column, new_value):
    cases[0][column] = new_value
    with pytest.raises(ValueError):
        profile.replay(cases)


def test_no_replacement_or_missing_subject(profile, cases):
    with pytest.raises(ValueError, match="missing"):
        profile.replay(cases[:-1])
    with pytest.raises(ValueError, match="repeated"):
        profile.replay([cases[0], *cases[:-1]])


@pytest.mark.parametrize(
    "part", ["profile-binding.json", "eligibility.csv", "controls.json"]
)
def test_source_substitution_does_not_change_a_loaded_snapshot(
    monkeypatch, profile, cases, part
):
    before = profile.replay(cases)
    original = Path.read_bytes

    def changed(path):
        return b"{}" if path.name == part else original(path)

    monkeypatch.setattr(Path, "read_bytes", changed)
    assert profile.replay(cases) == before
    with pytest.raises(ValueError, match="checksum|controls"):
        registry.load_historical_profile(ROOT)


def test_gold_replay():
    archive = os.environ.get("BIOETL_RF217_GOLD")
    if not archive:
        pytest.skip("physical Gold v13 archive not provided")
    assert registry.replay_gold(ROOT, Path(archive)) == json.loads(
        (FOLDER / "receipt.json").read_bytes()
    )
