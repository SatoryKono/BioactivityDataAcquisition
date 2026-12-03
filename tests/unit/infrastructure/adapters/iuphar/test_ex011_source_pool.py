"""Reproduce an unqualified source overlap, not V33 acceptance evidence."""

from __future__ import annotations

import csv
import gzip
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from iuphar_target_class.stage0.io import sha256_bytes

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
RELEASE = ROOT / "configs/reference/iuphar/2026.3.1"
FIXTURES = ROOT / "tests/fixtures/iuphar/ex011"


def _rows(raw: bytes, *, delimiter: str = ",") -> list[dict[str, str]]:
    return list(
        csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter=delimiter)
    )


def test_human_candidate_overlap_preserves_source_disagreements() -> None:
    """Pin the source pool without treating its overlaps as reviewed outcomes."""
    metadata = json.loads((FIXTURES / "source-metadata.json").read_bytes())[
        "candidate_population"
    ]
    uniprot_raw = gzip.decompress((FIXTURES / metadata["fixture"]).read_bytes())
    assert sha256_bytes(uniprot_raw) == metadata["response_sha256"]
    proteins = _rows(uniprot_raw, delimiter="\t")
    by_accession = {item["Entry"]: item for item in proteins}
    assert len(by_accession) == len(proteins) == 20_429
    assert {item["Organism (ID)"] for item in proteins} == {"9606"}

    input_raw = (ROOT / "data/input/target.csv").read_bytes()
    assert sha256_bytes(input_raw) == (
        "fb8bef8dcc55663a7d8479c88e1799d16f3b21cc688cb835aab4e7ffeeff1f49"
    )
    official_raw = (
        RELEASE / "sources/acquisition/raw/targets_and_families.csv"
    ).read_bytes()
    assert sha256_bytes(official_raw) == (
        "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
    )
    stream = io.StringIO(official_raw.decode("utf-8-sig"))
    assert next(csv.reader(stream))[0].startswith("# GtoPdb Version: 2026.3.1")
    official = list(csv.DictReader(stream))
    coverage_raw = (RELEASE / "sources/coverage/coverage.json").read_bytes()
    assert sha256_bytes(coverage_raw) == (
        "b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e"
    )
    included = set(json.loads(coverage_raw)["scope"]["included_target_ids"])

    labels_raw = (
        ROOT / "configs/reference/iuphar/extended-v1/ex013-labels-candidates.json"
    ).read_bytes()
    assert sha256_bytes(labels_raw) == (
        "f539531505bcd29d075dc3d594ade709eb9251af4aceac6c6e78bffdfab6b997"
    )
    labels = json.loads(labels_raw)["labels"]
    source_candidates = [
        item
        for item in labels
        if item["species"] == "human"
        and item["method_candidate"] == "uniprot_xref"
        and item["target_id"] in included
    ]
    by_candidate_accession = {item["input_value"]: item for item in source_candidates}
    assert len(by_candidate_accession) == len(source_candidates)

    counts: Counter[str] = Counter()
    discrepancies: dict[str, tuple[str, str]] = {}
    targets: set[str] = set()
    for item in _rows(input_raw):
        accession = item["primaryAccession"]
        candidate = by_candidate_accession.get(accession)
        if item["organism"] != "Homo sapiens" or candidate is None:
            continue
        target_id = candidate["target_id"]
        if target_id in targets:
            continue
        targets.add(target_id)
        protein = by_accession[accession]
        record = official[candidate["record"] - 1]
        assert (record["Target id"], record["Human SwissProt"]) == (
            target_id,
            accession,
        )
        for official_field, uniprot_field in (
            ("HGNC symbol", "Gene Names (primary)"),
            ("HGNC id", "HGNC"),
            ("Human Entrez Gene", "GeneID"),
        ):
            actual = record[official_field].strip().upper()
            other = protein[uniprot_field].strip().upper()
            if uniprot_field != "Gene Names (primary)":
                other = other.removeprefix("HGNC:").strip(";")
            if (
                actual
                and other
                and "|" not in actual
                and ";" not in other
                and actual == other
            ):
                counts[official_field] += 1
            elif accession in {"Q92843", "O00748"}:
                discrepancies[accession] = (actual, other)

    assert len(targets) == 1_085
    assert counts == {
        "HGNC symbol": 1_085,
        "HGNC id": 1_084,
        "Human Entrez Gene": 1_067,
    }
    assert discrepancies["Q92843"] == ("995", "995;HGNC:42959")
    assert discrepancies["O00748"] == ("", "8824")
