"""Check the evidence supporting scoped EX-005 family decisions."""

from __future__ import annotations

import gzip
import hashlib
import json
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "configs/reference/iuphar/extended-v1"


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
