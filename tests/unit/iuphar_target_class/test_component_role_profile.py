"""TC-RF-215 research profile, frozen review bindings and isolated positive control."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.component_role_profile import (
    Component,
    ComponentRoleProfile,
    Decision,
    RoleReview,
    connect_gold,
    load_component_role_profile,
    verify_connection,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
SOURCE = Path("reports/evidence/14830")
OUTPUT = Path("reports/evidence/14831")


@pytest.fixture(scope="module")
def profile() -> ComponentRoleProfile:
    return load_component_role_profile(ROOT)


def test_reference_profile_covers_every_reviewed_id(
    profile: ComponentRoleProfile,
) -> None:
    receipt = json.loads((ROOT / OUTPUT / "connection.json").read_bytes())
    source = json.loads((ROOT / SOURCE / "manifest.json").read_bytes())
    assert receipt["production_admitted"] is False
    assert (
        receipt["profile_sha256"]
        == hashlib.sha256((ROOT / OUTPUT / "profile.json").read_bytes()).hexdigest()
    )
    assert (
        receipt["review_sha256"]
        == hashlib.sha256((ROOT / SOURCE / "manifest.json").read_bytes()).hexdigest()
    )
    assert receipt["research_profile"] == profile.version
    assert receipt["gold"] == source["inputs"]["gold"]
    assert (
        receipt["input_targets"]
        == len(profile.decisions)
        == source["inputs"]["bronze"]["rows"]
    )
    assert receipt["last_stage"] == Counter(d.stage for d in profile.decisions.values())
    assert receipt["input_reasons"] == Counter(
        d.reason for d in profile.decisions.values()
    )
    assert not any(decision.reviews for decision in profile.decisions.values())
    assert len(profile.decisions["CHEMBL3390824"].components) == 3
    assert profile.decisions["CHEMBL5500295"].components == ()
    gold = {key: d for key, d in sorted(profile.decisions.items()) if d.stage == "gold"}
    audit = receipt["projection"]
    assert audit["rows"] == audit["withheld"] == len(gold) == receipt["gold"]["rows"]
    assert audit["reviewed_role_targets"] == 0
    assert audit["reasons"] == Counter(d.reason for d in gold.values())
    assert audit["before_sha256"] == audit["after_sha256"]
    bindings = "".join(
        json.dumps([k, d.source, d.reason], separators=(",", ":")) + "\n"
        for k, d in gold.items()
    )
    assert (
        hashlib.sha256(bindings.encode()).hexdigest()
        == audit["ordered_bindings_sha256"]
    )


@pytest.fixture()
def source_row(profile: ComponentRoleProfile) -> dict[str, Any]:
    meta = json.loads((ROOT / SOURCE / "manifest.json").read_bytes())
    data = meta["examples"]["CHEMBL4101"]
    component_id, accession, text = data["components"][0]
    return {
        "target_id": "CHEMBL4101",
        "target_class_profile_sha256": profile.base_profile_sha256,
        "taxonomy_id": data["taxon"],
        "target_components": json.dumps(
            {
                "component_id": component_id,
                "accession": accession,
                "component_description": text,
            }
        ),
        "effective_subclasses": '["old label"]',
        "target_subgroup": "legacy subgroup",
        "target_subclass_evidence": '{"component_role":"legacy role"}',
        "_is_current": True,
    }


def test_projection_preserves_history_without_promoting_a_subgroup(profile, source_row):
    before = json.dumps(source_row)
    projection = profile.project(source_row)
    assert projection.decision == profile.decisions["CHEMBL4101"]
    assert projection.component_role_refs == ()
    assert json.dumps(projection.row) == json.dumps(source_row) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("taxonomy_id", 10090),
        ("target_class_profile_sha256", "foreign"),
        ("target_id", "CHEMBL3390824"),
        ("target_id", "UNKNOWN"),
        ("component_role_ref", "unverified"),
        ("target_components", []),
        ("accession", "foreign"),
        ("component_id", 1),
        ("component_description", "alternate form"),
    ],
)
def test_cannot_borrow_a_review(profile, source_row, field, value):
    if field in source_row or field == "component_role_ref":
        source_row[field] = value
    else:
        source_row["target_components"] = [
            {**json.loads(source_row["target_components"]), field: value}
        ]
    with pytest.raises(ValueError):
        profile.project(source_row)


@pytest.mark.parametrize(
    "path", [OUTPUT / "profile.json", SOURCE / "manifest.json", SOURCE / "batch-02.csv"]
)
def test_loader_rejects_rewritten_inputs(tmp_path, path):
    meta = json.loads((ROOT / SOURCE / "manifest.json").read_bytes())
    for file in [
        OUTPUT / "profile.json",
        SOURCE / "manifest.json",
        *(Path(f) for f in meta["source_sha256"]),
        SOURCE / "batch-01.csv",
        SOURCE / "batch-02.csv",
    ]:
        (tmp_path / file).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / file, tmp_path / file)
    archive = SOURCE / "before-rf005"
    shutil.copytree(ROOT / archive, tmp_path / archive)
    original = (tmp_path / path).read_bytes()
    altered = original.replace(b"NO_ROLE_REVIEW", b"ACCEPT_ROLE").replace(
        b'"production_admitted": false', b'"production_admitted": true'
    )
    assert altered != original
    (tmp_path / path).write_bytes(altered)
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_component_role_profile(tmp_path)


@pytest.fixture
def synthetic():
    def component(number):
        return Component(
            str(number),
            "SHARED",
            hashlib.sha256(f"chain-{number}".encode()).hexdigest(),
        )

    first, second = component(1), component(2)
    review = RoleReview(
        "synthetic",
        "9606",
        first,
        "isoform-A",
        "test-v1",
        "fixture:1",
        (("binding", "source:1"), ("regulatory", "source:2")),
    )
    decision = Decision(
        "9606", (first, second), "gold", "test#1", "ACCEPT_ROLE", (review,)
    )
    temp = ComponentRoleProfile("test-v1", "fixture-sha", {"synthetic": decision})
    row = {
        "target_id": "synthetic",
        "taxonomy_id": 9606.0,
        "target_components": [
            {
                "component_id": i,
                "accession": "SHARED",
                "component_description": f"chain-{i}",
                "component_form": "isoform-A" if i == 1 else "fragment",
            }
            for i in (1, 2)
        ],
        "target_class_profile_sha256": "fixture-sha",
        "_is_current": True,
        "effective_subclasses": '["original"]',
        "target_subgroup": "legacy",
    }
    return temp, row, review


def test_accepted_roles_bind_to_exactly_one_component_and_do_not_assign_subclasses(
    synthetic,
):
    temp, row, review = synthetic
    projection = temp.project(row)
    assert projection.component_role_refs == (review,)
    assert projection.row["effective_subclasses"] == '["original"]'
    assert projection.row["target_subgroup"] == "legacy"
    row["target_components"].reverse()
    assert temp.project(row).component_role_refs == (review,)
    assert connect_gold(temp, [row])["reviewed_role_targets"] == 1
    row["target_components"][1]["component_form"] = "processed chain"
    with pytest.raises(ValueError, match="inapplicable"):
        temp.project(row)


@pytest.mark.parametrize(
    "change",
    [
        {"target_id": "other"},
        {"taxon": "10090"},
        {"version": "revoked"},
        {"form": ""},
        {"reference": ""},
        {"roles": ()},
        {"roles": (("binding", ""),)},
    ],
)
def test_wrong_subject_or_unsigned_claim_has_no_role(synthetic, change):
    temp, row, review = synthetic
    d = replace(temp.decisions["synthetic"], reviews=(replace(review, **change),))
    with pytest.raises(ValueError):
        replace(temp, decisions={"synthetic": d}).project(row)


def test_repeated_or_forced_decisions_and_incomplete_inputs_are_rejected(synthetic):
    temp, row, review = synthetic
    decision = temp.decisions["synthetic"]
    for rejected in (
        replace(decision, reviews=()),
        replace(decision, reviews=(review, review)),
        replace(decision, reason="REVIEW_HOLD"),
        replace(decision, reviews=(replace(review, component=decision.components[1]),)),
    ):
        with pytest.raises(ValueError):
            replace(temp, decisions={"synthetic": rejected}).project(row)
    for collection in ([], [row, row], [{**row, "_is_current": False}]):
        with pytest.raises(ValueError):
            connect_gold(temp, collection)
    row["target_components"] *= 2
    with pytest.raises(ValueError, match="duplicate component"):
        temp.project(row)


def test_optional_local_replay_matches_checked_in_receipt():
    gold = os.getenv("BIOETL_RF215_GOLD")
    if not gold:
        pytest.skip("Set BIOETL_RF215_GOLD to the pinned read-only Delta checkout.")
    expected = json.loads((ROOT / OUTPUT / "connection.json").read_bytes())
    assert verify_connection(ROOT, Path(gold)) == expected


@pytest.mark.parametrize("rewrite", ["live", "archived"])
def test_revised_and_reviewed_sources_both_reject_drift(
    tmp_path: Path, rewrite: str
) -> None:
    from iuphar_target_class.review_sources import read_review_source

    name = "reports/evidence/target-gold-v13/rf211-compatibility.json"
    digest = json.loads((ROOT / SOURCE / "manifest.json").read_bytes())[
        "source_sha256"
    ][name]
    archive = SOURCE / "before-rf005" / Path(name).name
    for path in (Path(name), archive):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, tmp_path / path)
    assert read_review_source(tmp_path, name, digest) == (ROOT / archive).read_bytes()
    target = tmp_path / (archive if rewrite == "archived" else Path(name))
    target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum mismatch"):
        read_review_source(tmp_path, name, digest)
