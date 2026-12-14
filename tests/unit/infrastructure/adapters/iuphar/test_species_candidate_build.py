"""Round-trip the offline Gold candidate without changing the accepted reference."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_species_review import _accessions
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from scripts.engineering.qa.iuphar_snapshot_build import main

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5]
_RELEASE = _ROOT / "configs/reference/iuphar/2026.3.1"
_REVIEW = (
    _ROOT / "tests/fixtures/iuphar/target-classification-rf003/species-review.json"
)
_REVIEW_SHA256 = "c103223d20dca3405ebaea40ce5a848034b3e79971ea470026dd0ee7bfc5860c"


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _args(output):
    inputs = json.loads(_REVIEW.read_bytes())["input_sha256"]
    return [
        "--acquisition",
        str(_RELEASE / "sources/acquisition/acquisition.json"),
        "--acquisition-sha256",
        inputs["acquisition"],
        "--coverage",
        str(_RELEASE / "sources/coverage/coverage.json"),
        "--coverage-sha256",
        inputs["coverage"],
        "--reviewed-inputs",
        str(_RELEASE / "reviewed-inputs.json"),
        "--reviewed-inputs-sha256",
        inputs["reviewed_inputs"],
        "--supplemental-csv-dir",
        str(_RELEASE / "sources/reviewed"),
        "--matching-policy-version",
        GOLD_FAMILY_POLICY_VERSION,
        "--gold-family-approvals",
        str(_RELEASE / "gold-family-approvals-v3.1.json"),
        "--gold-family-approvals-sha256",
        inputs["gold_family_approvals"],
        "--species-review",
        str(_REVIEW),
        "--species-review-sha256",
        _REVIEW_SHA256,
        "--output-dir",
        str(output),
    ]


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    out = tmp_path_factory.mktemp("candidate") / "reference"
    assert main(_args(out)) == 0
    return out


def _inventory(directory):
    return {
        p.relative_to(directory): _digest(p)
        for p in directory.rglob("*")
        if p.is_file()
    }


def test_cli_builds_identical_loadable_gold_candidates(candidate, tmp_path):
    second = tmp_path / "second"
    assert main(_args(second)) == 0
    assert _inventory(second) == _inventory(candidate)
    profile = second / "profile.json"
    digest = _digest(profile)
    loaded = load_profile(profile, digest, require_acceptance=False)
    assert len(loaded.snapshot.snapshot.gold_family_approvals) == 324
    assert loaded.acceptance_sha256 is None
    registry = "gold-family-approvals-v3.1.json"
    assert (second / registry).read_bytes() == (_RELEASE / registry).read_bytes()
    with pytest.raises(ValueError, match="offline candidate"):
        load_profile(profile, digest)
    with pytest.raises(FileExistsError):
        main(_args(second))


def test_all_variants_reconcile_and_only_verified_accessions_change(candidate):
    ledger = json.loads((candidate / "variant-ledger.json").read_bytes())["variants"]
    assert (
        len({(row["target_id"], row["taxon_id"]) for row in ledger})
        == len(ledger)
        == 3304 * 3
    )
    assert Counter(row["disposition"] for row in ledger) == {
        "projected": 9057,
        "uncovered": 405,
        "excluded": 450,
    }
    original = json.loads((_RELEASE / "targets.json").read_bytes())
    projected = json.loads((candidate / "targets.json").read_bytes())
    changed = {}
    for before, after in zip(original, projected, strict=True):
        assert {**before, "uniprotIds": after["uniprotIds"]} == after
        if before != after:
            changed[before["uniprotIds"][0]] = after["uniprotIds"]
    assert len(changed) == 20
    assert changed["AXIN2_RAT"] == ["O70240"]
    assert changed["SGT1_RAT"] == ["B0BN85"]
    assert changed["SGT1_MOUSE"] == ["Q9CX34"]
    assert all(len(values) == 1 for values in changed.values())
    pairs = Counter((a, row["taxonId"]) for row in projected for a in row["uniprotIds"])
    assert len(pairs) == 7779 and max(pairs.values()) == 1
    for row in projected:
        if row["targetId"] in {"498", "499"}:
            assert row["familyIds"] == ["471", "78"]


@pytest.mark.parametrize("name", ["variant-ledger.json", "species-review.json"])
def test_rehashed_tampering_does_not_establish_admission(candidate, tmp_path, name):
    from shutil import copytree

    out = copytree(candidate, tmp_path / "copy")
    artifact = out / name
    artifact.write_bytes(b"{}")
    snapshot = out / "snapshot.json"
    payload = json.loads(snapshot.read_bytes())
    payload[artifact.stem.replace("-", "_")]["sha256"] = _digest(artifact)
    snapshot.write_text(json.dumps(payload), encoding="utf8")
    profile = out / "profile.json"
    payload = json.loads(profile.read_bytes())
    payload["snapshot"]["sha256"] = _digest(snapshot)
    profile.write_text(json.dumps(payload), encoding="utf8")
    with pytest.raises(ValueError, match="ledger|schema"):
        load_profile(profile, _digest(profile), require_acceptance=False)


@pytest.mark.parametrize(
    "replacement",
    [
        "O70240\tAXIN2_RAT\tAxin2\t10090\treviewed",
        "O70240\tAXIN2_RAT\tAxin1\t10116\treviewed",
        "O70240\tAXIN2_RAT\tAxin2\t10116\tunreviewed",
        "AXIN2_RAT\tAXIN2_RAT\tAxin2\t10116\treviewed",
        "O70240-1\tAXIN2_RAT\tAxin2\t10116\treviewed",
        "O70240\tAXIN2_RAT\tAxin2\t10116\treviewed\nP12345\tAXIN2_RAT\tAxin2\t10116\treviewed",
    ],
)
def test_entry_name_requires_unique_taxon_gene_and_primary_accession(replacement):
    document = json.loads(_REVIEW.read_bytes())
    pins = document["input_sha256"]
    evidence = load_source_evidence(
        _RELEASE / "sources/acquisition/acquisition.json",
        pins["acquisition"],
        _RELEASE / "sources/coverage/coverage.json",
        pins["coverage"],
    )
    raw = document["uniprot_tsv"].replace(
        "O70240\tAXIN2_RAT\tAxin2\t10116\treviewed", replacement
    )
    document.update(
        uniprot_tsv=raw, uniprot_tsv_sha256=sha256(raw.encode()).hexdigest()
    )
    matches = _accessions(evidence, document)
    assert ("3237", "10116", "AXIN2_RAT") not in matches
    assert len(matches) == 19


def test_pins_are_mandatory_and_extended_candidate_remains_separate(tmp_path):
    output = tmp_path / "candidate"
    args = _args(output)
    with pytest.raises(SystemExit):
        main([*args, "--extended-candidate"])
    args[args.index("--species-review-sha256") + 1] = "0" * 64
    with pytest.raises(ValueError, match="digest mismatch"):
        main(args)
    assert not output.exists()


def test_species_review_rejects_a_valid_but_different_gold_registry(tmp_path):
    args = _args(tmp_path / "different")
    earlier = _RELEASE / "gold-family-approvals-v3.json"
    args[args.index("--gold-family-approvals") + 1] = str(earlier)
    args[args.index("--gold-family-approvals-sha256") + 1] = _digest(earlier)
    with pytest.raises(ValueError, match="pinned input digests"):
        main(args)
    assert not (tmp_path / "different").exists()


def test_replacing_a_published_gold_registry_breaks_candidate_binding(
    candidate, tmp_path
):
    from shutil import copytree

    out = copytree(candidate, tmp_path / "changed")
    registry = out / "gold-family-approvals-v3.json"
    registry.write_bytes((_RELEASE / registry.name).read_bytes())
    profile = out / "profile.json"
    document = json.loads(profile.read_bytes())
    document["gold_family_approvals"] = {
        "path": registry.name,
        "sha256": _digest(registry),
    }
    profile.write_text(json.dumps(document), encoding="utf8")
    with pytest.raises(ValueError, match="pinned Gold family registry"):
        load_profile(profile, _digest(profile), require_acceptance=False)
