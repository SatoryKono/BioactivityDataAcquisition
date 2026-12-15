"""Round-trip the offline Gold candidate without changing the accepted reference."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_species_review import (
    _accessions,
    _competition,
    _resolve_competition,
)
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from scripts.engineering.qa.iuphar_snapshot_build import main

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5]
_RELEASE = _ROOT / "configs/reference/iuphar/2026.3.1"
_REVIEW = (
    _ROOT / "tests/fixtures/iuphar/target-classification-rf003/species-review.json"
)
_REVIEW_SHA256 = "357a84021eb6210f00812f293055837c11854ee176337d4e854405f5cf1a52d3"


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
    inventory = _inventory(second)
    assert inventory == _inventory(candidate)
    assert len(inventory) == 15
    assert {path.as_posix() for path in inventory} == {
        "gold-family-approvals-v3.1.json",
        "profile.json",
        "projection-audit.json",
        "reviewed-inputs.json",
        "snapshot.json",
        "sources/acquisition/acquisition.json",
        "sources/acquisition/raw/targets_and_families.csv",
        "sources/coverage/coverage.json",
        "sources/coverage/independent-evidence.json",
        "sources/coverage/scope-review.json",
        "sources/reviewed/_IUPHAR_family.csv",
        "sources/reviewed/_IUPHAR_target.csv",
        "species-review.json",
        "targets.json",
        "variant-ledger.json",
    }
    profile = second / "profile.json"
    digest = _digest(profile)
    assert digest == "1b72295f4914416f11f7f9c9f4bf22114b87cc94b5ebf44e4ab5c13e00b117a1"
    assert (
        _digest(second / "snapshot.json")
        == "de4d881283e127f48ec25dc61b805e6af0c3f36fa321a325ab99a155b254b745"
    )
    loaded = load_profile(profile, digest, require_acceptance=False)
    assert len(loaded.snapshot.snapshot.gold_family_approvals) == 324
    assert loaded.acceptance_sha256 is None
    registry = "gold-family-approvals-v3.1.json"
    assert (second / registry).read_bytes() == (_RELEASE / registry).read_bytes()
    with pytest.raises(ValueError, match="offline candidate"):
        load_profile(profile, digest)
    with pytest.raises(FileExistsError):
        main(_args(second))


def test_supplemental_csv_must_remain_inside_source_directory(tmp_path):
    from tests.helpers.synthetic_paths import symlink_for_test

    output = tmp_path / "output"
    sources = tmp_path / "reviewed"
    sources.mkdir()
    for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv"):
        content = (_RELEASE / "sources/reviewed" / name).read_bytes()
        if name == "_IUPHAR_target.csv":
            (tmp_path / name).write_bytes(content)
            symlink_for_test(sources / name, tmp_path / name)
        else:
            (sources / name).write_bytes(content)
    args = _args(output)
    args[args.index("--supplemental-csv-dir") + 1] = str(sources)
    with pytest.raises(ValueError, match="escapes its manifest directory"):
        main(args)
    assert not output.exists()


def test_output_must_not_follow_a_dangling_symlink(tmp_path):
    from tests.helpers.synthetic_paths import symlink_for_test

    output = tmp_path / "output"
    destination = tmp_path / "elsewhere"
    symlink_for_test(output, destination)
    with pytest.raises(ValueError, match="redirected"):
        main(_args(output))
    assert not destination.exists()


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
            assert len(after["uniprotIds"]) == 1
            changed["|".join(before["uniprotIds"])] = after["uniprotIds"][0]
    assert changed == {
        "AXIN2_RAT": "O70240",
        "GPX4_RAT": "P36970",
        "ACLY_RAT": "P16638",
        "CPT1B_RAT": "Q63704",
        "CPT1C_RAT": "F1LN46",
        "DGKA_RAT": "P51556",
        "DGKZ_RAT": "O08560",
        "NEUR2_RAT": "Q64627",
        "KLDC2_RAT": "Q3KRE6",
        "LYPA1_RAT": "P70470",
        "LYPA2_RAT": "Q9QYL8",
        "NSDHL_RAT": "Q5PPL3",
        "NMT1_RAT": "Q8K1Q0",
        "DPOG1_RAT": "Q9QYV8",
        "ENPP1_RAT": "Q924C3",
        "MICU1_RAT": "Q6P6Q9",
        "MICU2_RAT": "Q99P63",
        "ARF6_RAT": "P62332",
        "SGT1_RAT": "B0BN85",
        "SGT1_MOUSE": "Q9CX34",
        "P30099|P30100": "P30099",
        "P0C871|P0C872": "P0C871",
        "P62838|P51669": "P62838",
    }
    resolved = {
        (r["target_id"], r["taxon_id"], r["raw_swissprot"]): r["accessions"]
        for r in ledger
        if r["reason"] == "verified_competing_accession"
    }
    assert resolved == {
        ("1360", "10116", "P30099|P30100"): ["P30099"],
        ("1425", "10090", "P0C871|P0C872"): ["P0C871"],
        ("3229", "10090", "P62838|P51669"): ["P62838"],
    }
    pairs = Counter((a, row["taxonId"]) for row in projected for a in row["uniprotIds"])
    assert len(pairs) == 7776 and max(pairs.values()) == 1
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
    assert sum("|" not in token for _, _, token in matches) == 19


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


def test_no_position_or_synonym_only_choice_from_competing_identifiers():
    records = _competition(json.loads(_REVIEW.read_bytes()))
    choose = _resolve_competition
    assert choose("P30100|P30099", records, "10116", "Cyp11b2", "24294") == "P30099"
    assert choose("P30100|P30099", records, "9606", "Cyp11b2", "24294") is None
    assert choose("P62838|P51669", records, "10090", "Ube2d2a", "") is None
    assert choose("P0C871|P0C872", records, "10090", "Pla2g4b", "433466") is None
    assert choose("P30099|P12345", records, "10116", "Cyp11b2", "24294") is None
    records["P30100"][2] = "Cyp11b2"
    assert choose("P30099|P30100", records, "10116", "Cyp11b2", "24294") is None
    records["P30100"][2] = "Cyp11b3"
    records["P30099"][5] = "unreviewed"
    assert choose("P30099|P30100", records, "10116", "Cyp11b2", "24294") is None


@pytest.mark.parametrize(
    "release", ["\uff12\uff10\uff12\uff16_01", "2026_\u0660\u0661"]
)
def test_uniprot_release_requires_ascii_digits(release):
    doc = json.loads(_REVIEW.read_bytes())
    doc["uniprot_release"] = release
    doc["competing_accessions"]["uniprot_release"] = release
    with pytest.raises(ValueError, match="missing UniProtKB release"):
        _competition(doc)


def test_competing_accession_response_digest_and_release_are_bound():
    doc = json.loads(_REVIEW.read_bytes())
    evidence = doc["competing_accessions"]
    evidence["uniprot_release"] = "2000_01"
    with pytest.raises(ValueError, match="competition evidence"):
        _competition(doc)
    evidence["uniprot_release"] = doc["uniprot_release"]
    evidence["uniprot_tsv"] += "\n"
    with pytest.raises(ValueError, match="digest mismatch"):
        _competition(doc)
