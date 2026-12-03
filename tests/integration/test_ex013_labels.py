"""Integrity checks for the EX-013 draft source-only corpus, not qualification."""

from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "configs/reference/iuphar/extended-v1"
spec = importlib.util.spec_from_file_location(
    "ex013_labels_build", ROOT / "tests/integration/iuphar_ex013_labels_builder.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def test_exact_reconstruction_and_provenance():
    raw = (ROOT / builder.SOURCE).read_bytes()
    artifact = json.loads(
        (DIRECTORY / "ex013-labels-candidates.json").read_text(encoding="utf-8")
    )
    assert artifact == builder.build(raw)
    assert artifact["status"] == "DRAFT_UNREVIEWED"
    assert artifact["labels"]
    assert {
        row["species"]
        for row in artifact["labels"]
        if row["method_candidate"] == "gene_symbol"
    } == set(builder.SPECIES)
    lines = raw.splitlines(keepends=True)
    for row in artifact["labels"]:
        assert (
            hashlib.sha256(
                b"".join(lines[row["line_start"] - 1 : row["line_end"]])
            ).hexdigest()
            == row["record_sha256"]
        )


def test_rejects_altered_source():
    raw = (ROOT / builder.SOURCE).read_bytes()
    with pytest.raises(ValueError, match="unexpected raw source bytes"):
        builder.build(raw + b" ")


def test_csv_export_preserves_source_and_record_provenance(tmp_path):
    artifact = builder.build((ROOT / builder.SOURCE).read_bytes())
    destination = tmp_path / "candidates.csv"
    builder.export_csv(artifact, destination)
    with destination.open(encoding="utf-8", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == len(artifact["labels"])
    for actual, expected in zip(exported, artifact["labels"], strict=True):
        assert actual == {
            "source_path": artifact["source_path"],
            "source_sha256": artifact["source_sha256"],
            "source_commit": artifact["source_commit"],
            "status": "DRAFT_UNREVIEWED",
            **{key: str(value) for key, value in expected.items()},
        }
    with pytest.raises(FileExistsError):
        builder.export_csv(artifact, destination)


@pytest.mark.parametrize("field", ["target_id", "record"])
def test_package_verification_rejects_modified_expectations(tmp_path, field):
    raw = (ROOT / builder.SOURCE).read_bytes()
    path = DIRECTORY / "ex013-labels-candidates.json"
    artifact = builder.verified_package(path, raw)
    row = artifact["labels"][0]
    row[field] = "changed" if field == "target_id" else float(row[field])
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(artifact), encoding="utf-8")
    with pytest.raises(ValueError, match="differs from pinned source"):
        builder.verified_package(altered, raw)


def test_composite_identifiers_associated_with_multiple_targets_are_excluded():
    raw = (ROOT / builder.SOURCE).read_bytes()
    rows = builder.build(raw)["labels"]
    ambiguous = {"ENSRNOG00000019728", "ENSRNOG00000061499"}
    assert not ambiguous.intersection(row["input_value"] for row in rows)


def test_no_cross_species_fields_or_duplicate_channel_inputs():
    artifact = json.loads(
        (DIRECTORY / "ex013-labels-candidates.json").read_text(encoding="utf-8")
    )
    seen = set()
    for row in artifact["labels"]:
        taxon, gene, prefix = builder.SPECIES[row["species"]]
        assert row["taxon_id"] == taxon
        assert row["input_field"] in {
            gene + " id",
            gene + " symbol",
            prefix + " Ensembl Gene",
            prefix + " Entrez Gene",
            prefix + " SwissProt",
        }
        key = row["species"], row["method_candidate"], row["input_value"]
        assert key not in seen
        seen.add(key)


def test_report_counts_match_candidates():
    rows = json.loads(
        (DIRECTORY / "ex013-labels-candidates.json").read_text(encoding="utf-8")
    )["labels"]
    counts = json.loads(
        (DIRECTORY / "ex013-labels-counts.json").read_text(encoding="utf-8")
    )
    assert counts["total"] == len(rows)
    assert counts["distinct_target_ids"] == len({row["target_id"] for row in rows})
    for name, field in [
        ("by_method", "method_candidate"),
        ("by_species", "species"),
        ("by_raw_type", "source_type"),
    ]:
        assert counts[name] == dict(Counter(row[field] for row in rows))
    assert {
        (x["family_id"], x["family_name"]): x["count"] for x in counts["by_family"]
    } == Counter((row["family_id"], row["family_name"]) for row in rows)


def test_human_hgnc_candidate_cohort_is_reproducible_and_source_bound():
    raw = (ROOT / builder.SOURCE).read_bytes()
    cohort = json.loads(
        (DIRECTORY / "self-qualification-hgnc-cohort.json").read_text(encoding="utf-8")
    )
    assert cohort == builder.build_hgnc_cohort(raw)
    assert cohort["status"] == "SELECTED_NOT_ADJUDICATED"
    assert len(cohort["candidates"]) == 400
    assert len({row["target_id"] for row in cohort["candidates"]}) == 400
    assert len({row["input_value"] for row in cohort["candidates"]}) == 400
    assert all(
        row["species"] == "human"
        and row["taxon_id"] == "9606"
        and row["input_field"] == "HGNC id"
        and "expected" not in row
        for row in cohort["candidates"]
    )


def test_human_hgnc_source_comparison_preserves_inconclusive_cases():
    source = (ROOT / builder.SOURCE).read_bytes()
    cohort = (DIRECTORY / "self-qualification-hgnc-cohort.json").read_bytes()
    uniprot = gzip.decompress(
        (
            DIRECTORY / "self-review-evidence/uniprot-human-hgnc-gtopdb.tsv.gz"
        ).read_bytes()
    )
    comparison = json.loads(
        (DIRECTORY / "self-qualification-hgnc-source-comparison.json").read_bytes()
    )
    assert comparison == builder.build_hgnc_source_comparison(source, cohort, uniprot)
    cases = comparison["cases"]
    assert Counter(case["comparison"] for case in cases) == {
        "hgnc_accession_and_gtopdb_xref": 240,
        "hgnc_and_accession_only": 157,
        "no_single_gtopdb_accession": 3,
    }
    fpr1 = next(case for case in cases if case["target_id"] == "222")
    assert (fpr1["hgnc_id"], fpr1["accessions"]) == ("3826", ["P21462"])
    assert all("expected" not in case for case in cases)
    with pytest.raises(ValueError, match="unexpected UniProt response bytes"):
        builder.build_hgnc_source_comparison(source, cohort, uniprot + b" ")
