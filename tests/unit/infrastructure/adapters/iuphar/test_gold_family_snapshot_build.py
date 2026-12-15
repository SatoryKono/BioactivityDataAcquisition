"""Build and load immutable Gold registries with synthetic snapshot evidence."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.gold_family_approvals import (
    GOLD_FAMILY_FILENAME,
    GOLD_FAMILY_ROLE,
    GoldFamilyRegistry,
    parse_approved_gold_families,
    read_gold_family_registry,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import (
    EXCHANGER_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import synthetic_snapshot_sources

pytestmark = pytest.mark.unit

_RELEASE = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/2026.3.1"


def _source(version: str) -> tuple[Path, str]:
    profile = json.loads(
        (_RELEASE / f"profile-gold-family-{version}.json").read_bytes()
    )
    reference = profile[GOLD_FAMILY_ROLE]
    return _RELEASE / reference["path"], reference["sha256"]


@pytest.fixture
def inputs(tmp_path):
    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "official"
    )
    review = tmp_path / "review.json"
    reviewed = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_reviewed_inputs",
            "schema_version": 1,
            "supplemental_source_sha256": {},
            "supplemental_targets": [],
            "local_classes": [],
        }
    )
    review.write_bytes(reviewed)
    registry, digest = _source("v3.1")
    return {
        "acquisition": acquisition,
        "acquisition_sha256": acquisition_hash,
        "coverage": coverage,
        "coverage_sha256": coverage_hash,
        "matching_policy_version": GOLD_FAMILY_POLICY_VERSION,
        "reviewed_inputs": review,
        "reviewed_inputs_sha256": sha256(reviewed).hexdigest(),
        "gold_family_approvals": registry,
        "gold_family_approvals_sha256": digest,
    }


@pytest.mark.parametrize(("version", "count"), [("v3", 323), ("v3.1", 324)])
def test_registry_roundtrip_preserves_each_pinned_byte_and_identity(
    tmp_path, inputs, version, count
):
    path, digest = _source(version)
    inputs.update(gold_family_approvals=path, gold_family_approvals_sha256=digest)
    original = path.read_bytes()
    expected = parse_approved_gold_families(json.loads(original))
    assert len(expected) == count
    first = build_snapshot_bundle(output_dir=tmp_path / "first", **inputs)
    root = tmp_path / "repeat"
    second = build_snapshot_bundle(output_dir=root, **inputs)
    assert first == second
    assert (root / path.name).read_bytes() == second.files[path.name] == original
    profile = root / "profile.json"
    document = json.loads(profile.read_bytes())
    assert document[GOLD_FAMILY_ROLE] == {"path": path.name, "sha256": digest}
    assert document["acceptance"] is None
    loaded = load_profile(profile, second.profile_sha256, require_acceptance=False)
    assert loaded.snapshot.snapshot.gold_family_approvals == expected
    assert loaded.reference_pins[GOLD_FAMILY_ROLE] == digest
    assert loaded.reference_uris[GOLD_FAMILY_ROLE] == (root / path.name).as_uri()
    with pytest.raises(ValueError, match="requires executed"):
        load_profile(profile, second.profile_sha256, require_acceptance=True)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"gold_family_approvals": None}, "path and SHA-256"),
        ({"gold_family_approvals_sha256": None}, "path and SHA-256"),
        ({"gold_family_approvals_sha256": "0" * 64}, "digest mismatch"),
        ({"gold_family_approvals_sha256": "wrong"}, "lowercase SHA-256"),
        (
            {"gold_family_approvals": None, "gold_family_approvals_sha256": None},
            "pinned registry",
        ),
        (
            {"reviewed_inputs": None, "reviewed_inputs_sha256": None},
            "reviewed inputs",
        ),
        ({"matching_policy_version": EXCHANGER_POLICY_VERSION}, "Gold family policy"),
    ],
)
def test_unbound_registry_fails_before_output(tmp_path, inputs, changes, message):
    root = tmp_path / "rejected"
    with pytest.raises(ValueError, match=message):
        build_snapshot_bundle(output_dir=root, **{**inputs, **changes})
    assert not root.exists()


def test_reviewed_inputs_require_a_digest_before_output(tmp_path, inputs):
    root = tmp_path / "rejected"
    inputs["reviewed_inputs_sha256"] = None
    with pytest.raises(
        ValueError, match="^reviewed inputs require a path and SHA-256$"
    ):
        build_snapshot_bundle(output_dir=root, **inputs)
    assert not root.exists()


def test_supplemental_csv_directory_requires_review_before_output(tmp_path, inputs):
    root = tmp_path / "rejected"
    sources = tmp_path / "supplemental"
    sources.mkdir()
    inputs.update(
        reviewed_inputs=None,
        reviewed_inputs_sha256=None,
        supplemental_csv_dir=sources,
    )
    with pytest.raises(
        ValueError, match="^supplemental CSV directory requires reviewed inputs$"
    ):
        build_snapshot_bundle(output_dir=root, **inputs)
    assert not root.exists()


@pytest.mark.parametrize("damage", ["registry", "digest", "escape", "missing"])
def test_shadow_load_rejects_registry_damage_even_with_a_fresh_profile_hash(
    tmp_path, inputs, damage
):
    root = tmp_path / "shadow"
    build_snapshot_bundle(output_dir=root, **inputs)
    profile = root / "profile.json"
    document = json.loads(profile.read_bytes())
    reference = document[GOLD_FAMILY_ROLE]
    if damage == "registry":
        (root / reference["path"]).write_bytes(_source("v3")[0].read_bytes())
    elif damage == "digest":
        reference["sha256"] = _source("v3")[1]
    elif damage == "escape":
        reference["path"] = "../" + reference["path"]
    else:
        del document[GOLD_FAMILY_ROLE]
    raw = canonical_json_bytes(document)
    profile.write_bytes(raw)
    with pytest.raises(ValueError, match="digest mismatch|relative registry"):
        load_profile(profile, sha256(raw).hexdigest(), require_acceptance=False)


def test_compilation_rejects_renamed_or_unpinned_payloads(tmp_path):
    registry, digest = _source("v3")
    raw = registry.read_bytes()
    assert read_gold_family_registry(None, None) is None
    with pytest.raises(ValueError, match="registry filename"):
        GoldFamilyRegistry("alternate.json", raw, digest)
    with pytest.raises(ValueError, match="digest mismatch"):
        GoldFamilyRegistry(GOLD_FAMILY_FILENAME, raw + b" ", digest)
    folder = tmp_path / "nested"
    folder.mkdir()
    (tmp_path / GOLD_FAMILY_FILENAME).write_bytes(raw)
    with pytest.raises(ValueError, match="registry path"):
        read_gold_family_registry(folder / ".." / GOLD_FAMILY_FILENAME, digest)
    with pytest.raises(ValueError, match="registry path"):
        read_gold_family_registry(tmp_path / "alternate.json", digest)
    with pytest.raises(ValueError, match="regular"):
        read_gold_family_registry(folder / GOLD_FAMILY_FILENAME, digest)
