"""Check the evidence supporting scoped EX-005 family decisions."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "configs/reference/iuphar/extended-v1"


def test_calm_identity_rejections_are_bound_to_each_source_record():
    review = json.loads((BASE / "self-review-calm.json").read_bytes())
    source_path = ROOT / review["source"]
    source = parse_supplemental_csv(source_path.read_bytes(), source_path.name)
    assert source.sha256 == review["source_sha256"]

    evidence = review["uniprot_evidence"]
    evidence_bytes = (BASE / evidence["path"]).read_bytes()
    assert hashlib.sha256(evidence_bytes).hexdigest() == evidence["sha256"]
    proteins = {
        row["Entry"]: row
        for row in csv.DictReader(io.StringIO(evidence_bytes.decode()), delimiter="\t")
    }
    assert (
        proteins["P07711"]["Gene Names (primary)"],
        proteins["P07711"]["Organism"],
    ) == (
        "CTSL",
        "Homo sapiens (Human)",
    )
    assert (
        proteins["P06797"]["Gene Names (primary)"],
        proteins["P06797"]["Organism"],
    ) == (
        "Ctsl",
        "Mus musculus (Mouse)",
    )

    expected = {
        record.record_number
        for record in source.records
        if record.fields["target_id"] == "2351"
        and record.fields["HGNC_NAME"] in {"CALM1", "CALM2", "CALM3"}
    }
    entries = {row["source_row"]: row for row in review["entries"]}
    assert len(entries) == len(review["entries"]) == len(expected) == 18
    assert entries.keys() == expected
    for number, entry in entries.items():
        record = source.records[number - 1]
        assert record.sha256 == entry["record_sha256"]
        assert record.fields["target_id"] == "2351"
        assert record.fields["target_name"] == "cathepsin l"
        assert record.fields["gene_name"] == "CTSL"
        assert record.fields["swissprot"] == entry["swissprot"]
        assert record.fields["HGNC_NAME"] == entry["hgnc_name"]
        assert record.fields["HGNC_ID"] == entry["hgnc_id"]
        assert entry["identity"] == "reject_identity"
        assert entry["hgnc_name"] in {"CALM1", "CALM2", "CALM3"}
        assert entry["swissprot"] in {"P06797", "P07711"}
        assert (
            proteins[entry["swissprot"]]["Gene Names (primary)"].casefold()
            != entry["hgnc_name"].casefold()
        )


class _FamilyTree(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parents = defaultdict(set)

    def handle_starttag(self, tag, attrs):
        if tag != "li":
            return
        node = dict(attrs).get("id")
        parent = next((item for item in reversed(self.stack) if item), None)
        self.stack.append(node)
        if node:
            self.parents[node].add(parent)

    def handle_endtag(self, tag):
        if tag == "li" and self.stack:
            self.stack.pop()


def test_self_review_distinguishes_local_families_from_native_tree():
    review = json.loads((BASE / "self-review-misc.json").read_bytes())
    pages = review["family_tree_evidence"]["pages"]
    captured = {}
    for name, reference in pages.items():
        raw = gzip.decompress((BASE / reference["path"]).read_bytes())
        assert hashlib.sha256(raw).hexdigest() == reference["sha256"]
        captured[name] = raw.decode("utf-8")
    assert "Current Release Version 2026.4" in captured["home"]

    trees = {}
    for name in ("enzyme_tree", "other_tree"):
        tree = _FamilyTree()
        tree.feed(captured[name])
        trees[name] = tree
    assert "node690" in trees["enzyme_tree"].parents["node241"]
    assert "node690" in trees["enzyme_tree"].parents["node698"]
    assert "node864" in trees["other_tree"].parents
    for identifier in [*(f"690-{i}" for i in range(1, 7)), "864-1"]:
        for tree in trees.values():
            assert f"node{identifier}" not in tree.parents
            assert f"node0{identifier}" not in tree.parents

    decisions = {
        row["source_row"]
        for row in review["entries"]
        for assertion in row["assertions"]
        if assertion["decision"] == "not_admitted"
    }
    assert decisions == {229, 518, 519, 520, 521, 522, 523, 529, 645}
    assert "not a finding" in review["decision_key"]["not_admitted"]
