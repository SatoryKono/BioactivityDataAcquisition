"""Gold-family registry provenance, policy gating and portable replay."""

import json
from hashlib import sha256
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import pytest

from bioetl.infrastructure.adapters.iuphar.gold_family_approvals import (
    GOLD_FAMILY_FILENAME,
    load_gold_family_approvals,
    parse_approved_gold_families,
    read_gold_family_registry,
)
from bioetl.infrastructure.control_plane.evidence_location_path_safety import (
    IUPHAR_PROFILE_REFERENCE,
)
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    _iuphar_dependency_checks,
)
from iuphar_target_class.identifier_roles import (
    EXCHANGER_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.unit


def entry():
    return {
        "target_id": "CHEMBL9",
        "taxon": "9606",
        "component_id": "9",
        "accession": "P12345",
        "rule_id": "SLC",
        "proposed_class": "Transporters.SLC superfamily of solute carriers",
        "input_sha256": "f" * 64,
        "reference": "review/entry-9",
    }


def test_only_v3_accepts_correct_relative_pinned_registry(tmp_path):
    registry = {"schema_version": 1, "approved": [entry()]}
    data = canonical_json_bytes(registry)
    source = tmp_path / GOLD_FAMILY_FILENAME
    source.write_bytes(data)
    ref = {"path": source.name, "sha256": sha256(data).hexdigest()}
    profile = {"schema_version": 2, "gold_family_approvals": ref}
    approvals, digest, uri = load_gold_family_approvals(
        profile, tmp_path, GOLD_FAMILY_POLICY_VERSION
    )
    assert {x.target_id for x in approvals} == {"CHEMBL9"}
    assert digest == ref["sha256"] and uri == source.as_uri()
    with pytest.raises(ValueError, match="require the Gold"):
        load_gold_family_approvals(profile, tmp_path, EXCHANGER_POLICY_VERSION)
    assert load_gold_family_approvals({}, tmp_path, EXCHANGER_POLICY_VERSION) is None
    with pytest.raises(ValueError, match="relative registry"):
        load_gold_family_approvals(
            {"schema_version": 2}, tmp_path, GOLD_FAMILY_POLICY_VERSION
        )
    with pytest.raises(ValueError, match="relative registry"):
        load_gold_family_approvals(
            {**profile, "gold_family_approvals": {**ref, "path": "../" + source.name}},
            tmp_path,
            GOLD_FAMILY_POLICY_VERSION,
        )
    source.write_bytes(data + b" ")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_gold_family_approvals(profile, tmp_path, GOLD_FAMILY_POLICY_VERSION)


@pytest.mark.parametrize(
    "invalid",
    [
        {"gene_symbol": "SLC26A9"},
        {"target_id": "CHEMBL00"},
        {"taxon": "09606"},
        {"component_id": "01"},
        {"accession": "broken"},
        {"target_id": "CHEMBL9\u0661"},
        {"taxon": "96\uff10\uff16"},
        {"component_id": "9\u0661"},
        {"accession": "P1234\u0665"},
        {"accession": "P12345-1\u0661"},
        {"accession": "p12345"},
        {"accession": "P12345-01"},
        {"rule_id": "unapproved"},
        {"proposed_class": "Receptor"},
        {"input_sha256": "x" * 64},
        {"reference": ""},
    ],
)
def test_invalid_recipient_or_class(invalid):
    with pytest.raises(ValueError):
        parse_approved_gold_families(
            {"schema_version": 1, "approved": [{**entry(), **invalid}]}
        )


@pytest.mark.parametrize("accession", ["O12345", "A0A024RBG1", "Q9Y6K9-12"])
def test_registry_preserves_canonical_accessions_and_isoforms(accession):
    row = {**entry(), "accession": accession}
    approvals = parse_approved_gold_families({"schema_version": 1, "approved": [row]})
    assert {item.accession for item in approvals} == {accession}


def test_registry_order_uniqueness_and_policy_specific_replay(tmp_path):
    for rows in ([entry(), entry()], [entry(), {**entry(), "target_id": "CHEMBL1"}]):
        with pytest.raises(ValueError, match="distinct sorted"):
            parse_approved_gold_families({"schema_version": 1, "approved": rows})
    path = PurePosixPath(
        "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json"
    )
    assert IUPHAR_PROFILE_REFERENCE.fullmatch(path.as_posix())
    assert not IUPHAR_PROFILE_REFERENCE.fullmatch(
        path.as_posix().replace("2026.3.1", "other")
    )
    assert (
        _iuphar_dependency_checks(
            (), {"gold_family_approvals": {}}, path, tmp_path / path.name
        )
        is None
    )
    assert _iuphar_dependency_checks((), {}, path, tmp_path / path.name) is True


def test_native_load_accepts_v3_shadow_and_rejects_previous_receipt(tmp_path):
    import json
    import shutil
    from pathlib import Path

    from bioetl.infrastructure.adapters.iuphar import load_profile

    source = Path("configs/reference/iuphar/2026.3.1")
    release = tmp_path / "2026.3.1"
    shutil.copytree(source, release)
    prior_path = release / "profile-exchanger-v2.json"
    prior_bytes = prior_path.read_bytes()
    verified_v2 = load_profile(
        prior_path, sha256(prior_bytes).hexdigest(), require_acceptance=True
    )
    assert verified_v2.matching_policy_version == EXCHANGER_POLICY_VERSION
    assert not verified_v2.snapshot.snapshot.gold_family_approvals
    base = json.loads(prior_bytes)
    registry = canonical_json_bytes({"schema_version": 1, "approved": [entry()]})
    (release / GOLD_FAMILY_FILENAME).write_bytes(registry)
    ref = {"path": GOLD_FAMILY_FILENAME, "sha256": sha256(registry).hexdigest()}
    doc = {
        **base,
        "acceptance": None,
        "matching_policy_version": GOLD_FAMILY_POLICY_VERSION,
        "gold_family_approvals": ref,
    }
    path = release / "profile-gold-family-v3.json"
    payload = canonical_json_bytes(doc)
    path.write_bytes(payload)
    profile = load_profile(path, sha256(payload).hexdigest(), require_acceptance=False)
    assert profile.reference_pins["gold_family_approvals"] == ref["sha256"]
    assert (
        profile.reference_uris["gold_family_approvals"]
        == (release / GOLD_FAMILY_FILENAME).as_uri()
    )
    assert {a.target_id for a in profile.snapshot.snapshot.gold_family_approvals} == {
        "CHEMBL9"
    }
    with pytest.raises(ValueError, match="requires executed"):
        load_profile(path, sha256(payload).hexdigest(), require_acceptance=True)
    switched = canonical_json_bytes({**doc, "acceptance": base["acceptance"]})
    path.write_bytes(switched)
    with pytest.raises(ValueError, match="different Gold qualification profile"):
        load_profile(path, sha256(switched).hexdigest())


@pytest.mark.parametrize(
    "damage,expected",
    [(None, True), ("tampered", False), ("wrong-uri", None), ("omitted", None)],
)
def test_replay_revalidates_portable_registry_bytes(tmp_path, damage, expected):
    from bioetl.domain.control_plane import RunInputSnapshotRef

    release = PurePosixPath("configs/reference/iuphar/2026.3.1")
    profile_path = tmp_path / "profile-gold-family-v3.json"
    artifact = tmp_path / GOLD_FAMILY_FILENAME
    artifact.write_bytes(
        canonical_json_bytes({"schema_version": 1, "approved": [entry()]})
    )
    digest = sha256(artifact.read_bytes()).hexdigest()
    doc = {"gold_family_approvals": {"path": artifact.name, "sha256": digest}}
    ref = RunInputSnapshotRef(
        snapshot_id="reference:gold_family_approvals:" + digest,
        content_hash=digest,
        immutable_uri=(
            release / (artifact.name if damage != "wrong-uri" else "unrelated.json")
        ).as_posix(),
    )
    if damage == "tampered":
        artifact.write_bytes(b"altered")
    refs = () if damage == "omitted" else (ref,)
    assert (
        _iuphar_dependency_checks(refs, doc, release / profile_path.name, profile_path)
        is expected
    )


@pytest.mark.parametrize(
    ("version", "directory"), [("v3", "rf008"), ("v3.1", "trpa1/rf008")]
)
def test_shipped_replay_preserves_all_receipt_objects(version, directory):
    root = Path(__file__).resolve().parents[5]
    release = root / "configs/reference/iuphar/2026.3.1"
    replay = root / "data/iuphar_target_class/gold-qualification" / directory
    profile = (release / f"profile-gold-family-{version}.json").read_bytes()
    index = json.loads((replay / "replay.json").read_bytes())
    assert sha256(profile).hexdigest() == index["accepted_profile_sha256"]
    acceptance = json.loads(profile)["acceptance"]
    receipt = (release / acceptance["path"]).read_bytes()
    assert (
        sha256(receipt).hexdigest()
        == acceptance["sha256"]
        == index["acceptance_sha256"]
    )
    expected = sorted(
        (r["kind"], r["sha256"]) for r in json.loads(receipt)["artifact_references"]
    )
    assert sorted((r["kind"], r["sha256"]) for r in index["references"]) == expected
    archive = replay / "rf008-replay.zip"
    assert sha256(archive.read_bytes()).hexdigest() == index["archive"]["sha256"]
    with ZipFile(archive) as bundle:
        assert len(bundle.namelist()) == index["archive"]["members"]
        for reference in index["references"]:
            assert (
                sha256(bundle.read(reference["path"])).hexdigest()
                == reference["sha256"]
            )


@pytest.mark.parametrize("prefix", ("../", "nested/", "nested/../", "..\\", "/"))
def test_registry_rejects_nonlocal_or_disguised_paths(tmp_path, prefix):
    profile = {
        "schema_version": 2,
        "gold_family_approvals": {
            "path": prefix + GOLD_FAMILY_FILENAME,
            "sha256": "a" * 64,
        },
    }
    with pytest.raises(ValueError, match="relative registry"):
        load_gold_family_approvals(profile, tmp_path, GOLD_FAMILY_POLICY_VERSION)


@pytest.mark.parametrize("outside", [False, True])
def test_registry_rejects_a_redirect_even_when_the_payload_is_pinned(tmp_path, outside):
    from tests.helpers.synthetic_paths import symlink_for_test

    raw = canonical_json_bytes({"schema_version": 1, "approved": [entry()]})
    digest = sha256(raw).hexdigest()
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    source = (tmp_path if outside else bundle) / "different.json"
    source.write_bytes(raw)
    link = bundle / GOLD_FAMILY_FILENAME
    symlink_for_test(link, source)
    with pytest.raises(ValueError, match="unredirected"):
        read_gold_family_registry(link, digest)
    profile = {
        "schema_version": 2,
        "gold_family_approvals": {"path": link.name, "sha256": digest},
    }
    reason = "escapes its manifest directory" if outside else "cannot be redirected"
    with pytest.raises(ValueError, match=reason):
        load_gold_family_approvals(profile, bundle, GOLD_FAMILY_POLICY_VERSION)


def test_pinned_registry_cannot_bypass_semantic_or_duplicate_key_checks(tmp_path):
    path = tmp_path / GOLD_FAMILY_FILENAME
    for raw in (
        canonical_json_bytes({"schema_version": 1, "approved": [entry(), entry()]}),
        b'{"schema_version":1,"approved":[],"approved":[]}',
    ):
        path.write_bytes(raw)
        with pytest.raises(ValueError, match="distinct sorted|duplicate JSON key"):
            read_gold_family_registry(path, sha256(raw).hexdigest())
