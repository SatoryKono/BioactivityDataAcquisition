"""Keep the reviewed denominator separate from candidate species evidence."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar._official_target_projection import (
    project_official_export,
)
from bioetl.infrastructure.adapters.iuphar._official_targets_csv import (
    CANDIDATE_PROJECTION_VERSION,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from iuphar_target_class.identifier_normalization import parse_uniprot_isoform
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import (
    synthetic_export_row,
    synthetic_snapshot_sources,
    write_fixture_json,
)

pytestmark = pytest.mark.unit

_ROOT = Path("configs/reference/iuphar/2026.3.1")
_RAT_TOKEN = ("1", "10116", "EXAMPLE_RAT")


@pytest.fixture(scope="module")
def pinned_evidence():
    doc = json.loads((_ROOT / "snapshot.json").read_bytes())
    acq, cov = doc["acquisition"], doc["coverage"]
    return load_source_evidence(
        _ROOT / acq["path"], acq["sha256"], _ROOT / cov["path"], cov["sha256"]
    )


def test_default_reproduces_the_published_projection_byte_for_byte(pinned_evidence):
    legacy = project_official_export(pinned_evidence)
    assert legacy.variant_ledger is None
    assert legacy.targets == (_ROOT / "targets.json").read_bytes()
    assert legacy.audit == (_ROOT / "projection-audit.json").read_bytes()


@pytest.fixture(scope="module")
def unverified_candidate(pinned_evidence):
    return project_official_export(pinned_evidence, candidate_accessions={})


def test_all_object_species_pairs_accounted_for_once(unverified_candidate):
    candidate = unverified_candidate
    audit = json.loads(candidate.audit)
    ledger = json.loads(candidate.variant_ledger)
    assert audit["schema_version"] == 3
    assert audit["projection_version"] == CANDIDATE_PROJECTION_VERSION
    assert audit["variant_ledger_sha256"] == sha256(candidate.variant_ledger)
    assert ledger["counts"] == {"projected": 9057, "excluded": 450, "uncovered": 405}
    variants = ledger["variants"]
    pairs = {(v["target_id"], v["taxon_id"]) for v in variants}
    assert len(variants) == len(pairs) == 3304 * 3
    assert Counter(v["disposition"] for v in variants) == ledger["counts"]
    assert {n for v in variants for n in v["source_records"]} == set(range(1, 3391))
    assert {
        (v["target_id"], v["taxon_id"])
        for v in variants
        if v["disposition"] == "projected"
    } == {(v["targetId"], v["taxonId"]) for v in json.loads(candidate.targets)}
    assert not candidate.allows_not_found


def test_unverified_entry_names_leave_only_independent_gene_evidence(
    unverified_candidate,
):
    rows = json.loads(unverified_candidate.targets)
    projected = {(v["targetId"], v["taxonId"]): v for v in rows}
    assert all(parse_uniprot_isoform(a).valid for v in rows for a in v["uniprotIds"])
    variants = json.loads(unverified_candidate.variant_ledger)["variants"]
    failed = [v for v in variants if v["accession_decisions"]]
    assert len(failed) == 20
    for item in failed:
        assert item["accession_decisions"] == [
            {
                "raw_token": item["raw_swissprot"],
                "status": "unresolved",
                "accession": None,
            }
        ]
        row = projected[item["target_id"], item["taxon_id"]]
        assert row["uniprotIds"] == []
        assert row["geneSymbol"] == item["raw_gene_symbol"]


@pytest.fixture(scope="module")
def ledger_entries(unverified_candidate):
    variants = json.loads(unverified_candidate.variant_ledger)["variants"]
    return {(v["target_id"], v["taxon_id"]): v for v in variants}


@pytest.mark.parametrize(
    ("target", "taxon", "status", "raw"),
    [
        ("34", "9606", "unambiguous", "P30556"),
        ("34", "10116", "ambiguous", "P29089|P25095"),
        ("34", "10090", "ambiguous", "P29755|P29754"),
        ("2997", "9606", "unambiguous", "P15813"),
        ("2997", "10116", "unambiguous", "Q63493"),
        ("2997", "10090", "ambiguous", "P11610|P11609"),
        ("803", "9606", "ambiguous", "P05496|P48201|Q06055"),
        ("803", "10116", "ambiguous", "Q06645|Q06646|Q71S46"),
        ("803", "10090", "ambiguous", "P56383|P56384|Q9CR84"),
        ("3348", "9606", "ambiguous", "P50221"),
        ("3348", "10116", "unambiguous", ""),
        ("3348", "10090", "unambiguous", "P32442"),
    ],
)
def test_shadow_candidates_preserve_raw_sets_without_admission(
    ledger_entries, target, taxon, status, raw
):
    entry = ledger_entries[target, taxon]
    assert entry["disposition"] == "excluded"
    assert entry["exclusion_reason"]
    assert entry["identity_status"] == status
    assert entry["raw_swissprot"] == raw
    assert entry["accessions"] == (raw.split("|") if raw else [])
    if (target, taxon) == ("3348", "9606"):
        assert entry["raw_gene_authority_id"] == "MGI:103220|7013"
        assert entry["raw_gene_symbol"] == "Meox1|MEOX1"
    if (target, taxon) == ("803", "10090"):
        assert entry["raw_entrez_gene"] == "67942|228033"


@pytest.fixture
def entry_evidence(tmp_path):
    row = synthetic_export_row()
    row["Rat SwissProt"] = _RAT_TOKEN[2]
    sources = synthetic_snapshot_sources(tmp_path, rows=[row], species=("10116",))
    return load_source_evidence(*sources)


def test_verified_primary_accession_bound_to_exact_raw_entry(entry_evidence):
    candidate = project_official_export(
        entry_evidence, candidate_accessions={_RAT_TOKEN: "P12345"}
    )
    assert candidate.allows_not_found
    assert json.loads(candidate.targets)[0]["uniprotIds"] == ["P12345"]
    variant = json.loads(candidate.variant_ledger)["variants"][0]
    assert variant["accession_decisions"] == [
        {"raw_token": "EXAMPLE_RAT", "status": "verified", "accession": "P12345"}
    ]
    assert not project_official_export(
        entry_evidence, candidate_accessions={}
    ).allows_not_found


@pytest.mark.parametrize(
    "bad",
    [
        {_RAT_TOKEN: "EXAMPLE_RAT"},
        {_RAT_TOKEN: "Q12345-2"},
        {_RAT_TOKEN: " q12345 "},
        {("1", "9606", "EXAMPLE_RAT"): "P12345"},
        {("2", "10116", "EXAMPLE_RAT"): "P12345"},
        {("1", "10116", "OTHER_RAT"): "P12345"},
    ],
)
def test_reject_unbound_or_invalid_confirmations(entry_evidence, bad):
    with pytest.raises(ValueError, match="verified"):
        project_official_export(entry_evidence, candidate_accessions=bad)


def test_verified_accession_must_be_among_competing_identifiers(tmp_path):
    row = synthetic_export_row()
    competitors = "Q12345|Q98765"
    row["Rat SwissProt"] = competitors
    sources = synthetic_snapshot_sources(tmp_path, rows=[row], species=("10116",))
    evidence = load_source_evidence(*sources)
    with pytest.raises(
        ValueError, match="^verified accession not among competing identifiers$"
    ):
        project_official_export(
            evidence, candidate_accessions={("1", "10116", competitors): "P12345"}
        )


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"RGD symbol": "ONE|TWO"}, "multiple_gene_identities"),
        (
            {"RGD symbol": "", "Rat Entrez Gene": "", "Rat SwissProt": "Q12345|Q98765"},
            "multiple_unanchored_accessions",
        ),
    ],
)
def test_reviewed_species_count_required_after_separating_conflict(
    tmp_path, fields, reason
):
    row = synthetic_export_row()
    row.update(fields)
    acq, digest, cov, cov_digest = synthetic_snapshot_sources(
        tmp_path, rows=[row], species=("9606", "10116")
    )
    original = load_source_evidence(acq, digest, cov, cov_digest)
    with pytest.raises(ValueError, match="variant count"):
        project_official_export(original, candidate_accessions={})

    # A new synthetic review covers only the unambiguous human variant.
    doc = json.loads(cov.read_bytes())
    doc["scope"]["expected_variant_count"] = 1
    review_path = tmp_path / doc["review"]["path"]
    review = json.loads(review_path.read_bytes())
    review["scope_sha256"] = sha256(canonical_json_bytes(doc["scope"]))
    doc["review"]["sha256"] = write_fixture_json(review_path, review)
    evidence = load_source_evidence(acq, digest, cov, write_fixture_json(cov, doc))
    candidate = project_official_export(evidence, candidate_accessions={})
    assert [row["taxonId"] for row in json.loads(candidate.targets)] == ["9606"]
    rat = json.loads(candidate.variant_ledger)["variants"][1]
    assert rat["disposition"] == "uncovered"
    assert rat["reason"] == reason
    assert not candidate.allows_not_found


def test_complex_cannot_be_admitted_by_species_projection(tmp_path):
    row = synthetic_export_row()
    row["Subunit id"] = "1"
    evidence = load_source_evidence(*synthetic_snapshot_sources(tmp_path, rows=[row]))
    with pytest.raises(ValueError, match="subunit/complex"):
        project_official_export(evidence, candidate_accessions={})


@pytest.mark.parametrize(
    "target,taxon", [("1360", "10116"), ("1425", "10090"), ("3229", "10090")]
)
def test_no_accession_from_a_shared_symbol_without_competition_review(
    ledger_entries, target, taxon
):
    item = ledger_entries[target, taxon]
    assert item["disposition"] == "projected"
    assert item["raw_gene_symbol"] and "|" in item["raw_swissprot"]
    assert item["reason"] == "unresolved_competing_accessions"
    assert not item["accessions"]
