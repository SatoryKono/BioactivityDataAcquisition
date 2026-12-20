"""RF-214 family axis. Check raw species records and the #14850 graph separately."""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest
from iuphar_target_class.protein_family_axis import FamilyScope, ProteinFamilyIndex
from iuphar_target_class.taxonomy_audit import CATALOG_VERSION

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "configs/reference/iuphar/2026.3.1"
NODES = ROOT / "reports/evidence/14850"
DOCUMENT = (ROOT / "reports/evidence/14852/family-memberships.json").read_bytes()
# Public digest of the versioned sidecar.
DIGEST = "0cac411cbf382cb381b74929c20a268e6b4c40308d5cdb6659fb1de254093889"  # pragma: allowlist secret
DATA = json.loads(DOCUMENT)
MEMBERS = DATA["memberships"]
SPECIES = {
    "9606": "Human SwissProt",
    "10090": "Mouse SwissProt",
    "10116": "Rat SwissProt",
}


def _csv(path, skip=0):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for _ in range(skip):
            next(stream)
        return list(csv.DictReader(stream))


@pytest.fixture(scope="module")
def reference():
    graph = json.loads((NODES / "manifest.json").read_bytes())
    assert graph["catalog_version"] == DATA["catalog"] == CATALOG_VERSION
    assert DATA["gold"]["snapshot"] != DATA["catalog"]
    for path, expected in DATA["source_sha256"].items():
        assert sha256((ROOT / path).read_bytes()).hexdigest() == expected
    nodes = {}
    for packet in graph["packets"]:
        path = NODES / packet["file"]
        assert sha256(path.read_bytes()).hexdigest() == packet["sha256"]
        for node in _csv(path):
            assert node["stable_id"] not in nodes
            nodes[node["stable_id"]] = node
    payloads = json.loads((SNAPSHOT / "targets.json").read_bytes())
    by_key = {(row["targetId"], row["taxonId"]): row for row in payloads}
    assert len(by_key) == len(payloads)
    raw = _csv(SNAPSHOT / "sources/acquisition/raw/targets_and_families.csv", skip=1)
    return nodes, by_key, raw


def _load():
    return ProteinFamilyIndex.from_bytes(
        DOCUMENT, expected_sha256=DIGEST, catalog=CATALOG_VERSION
    )


def test_cohort_and_direct_children():
    ids = [r["target_id"] for r in MEMBERS]
    assert ids == sorted(set(ids)) and len(ids) == 38
    assert (
        sha256(("\n".join(ids) + "\n").encode()).hexdigest()
        == DATA["cohort"]["ids_sha256"]
    )
    assert sum(r["historical_subgroup"] is None for r in MEMBERS) == 6
    families = {
        v["family_id"]: v
        for v in _csv(SNAPSHOT / "sources/reviewed/_IUPHAR_family.csv")
    }
    expected = set(families["0136"]["subfamily_id"].split("|"))
    counts = Counter(r["paths"][0][-1] for r in MEMBERS)
    assert set(counts) == expected
    assert counts == {"151": 2, "152": 13, "153": 19, "154": 1, "155": 3}
    assert all(families[k.zfill(4)]["parent_family_id"] == "0136" for k in counts)


@pytest.mark.parametrize("item", MEMBERS, ids=[r["target_id"] for r in MEMBERS])
def test_scoped_family_readback(item, reference):
    nodes, by_key, raw = reference
    record = item["source_record"]
    assert 1 <= record <= len(raw)
    line = raw[record - 1]
    provider = item["provider_target_id"]
    assert line["Target id"] == provider
    assert line[SPECIES[item["taxon"]]] == item["accession"]
    source = by_key[(provider, item["taxon"])]
    child = line["Family id"]
    assert source["familyIds"] == [child]
    assert source["uniprotIds"] == [item["accession"]]
    assert source["familyRows"][0]["sourceRecord"] == record
    assert item["paths"] == [["691", "136", child]]
    family, subfamily = "gtopdb.family:136", f"gtopdb.family:{child}"
    assert nodes[subfamily]["parent_ids"] == family
    assert nodes[family]["parent_ids"] == "gtopdb.family:691"
    for key in [family, subfamily]:
        assert nodes[key]["decision"] == "ALLOW"
        assert nodes[key]["release"] == DATA["release"]
    scope = FamilyScope(
        item["target_id"],
        item["entity_id"],
        int(item["taxon"]),
        int(item["component_id"]),
        item["component_sha256"],
        item["subclass_evidence_sha256"],
        provider,
        DATA["gold"]["profile"],
        (("691", "136", child),),
    )
    index = _load()
    result = index.lookup(scope, payload=source)
    assert result is not None and result.source_record == record
    assert result.protein_family_ids == (family,)
    assert result.protein_subfamily_ids == (subfamily,)
    assert set(asdict(result)) == {
        "protein_family_ids",
        "protein_subfamily_ids",
        "source_record",
        "provider_payload_sha256",
    }
    assert index.lookup(scope, payload={**source, "taxonId": "0"}) is None
    for field in asdict(scope):
        assert index.lookup(replace(scope, **{field: None}), payload=source) is None
    assert (
        index.lookup(replace(scope, paths=(("691", "863", child),)), payload=source)
        is None
    )


def test_document_tampering_and_stale_version():
    with pytest.raises(ValueError, match="digest"):
        ProteinFamilyIndex.from_bytes(
            DOCUMENT + b" ", expected_sha256=DIGEST, catalog=CATALOG_VERSION
        )
    with pytest.raises(ValueError, match="version"):
        ProteinFamilyIndex.from_bytes(
            DOCUMENT, expected_sha256=DIGEST, catalog=DATA["gold"]["snapshot"]
        )
    duplicate = json.dumps({**DATA, "memberships": MEMBERS + MEMBERS[:1]}).encode()
    with pytest.raises(ValueError, match="duplicate"):
        ProteinFamilyIndex.from_bytes(
            duplicate,
            expected_sha256=sha256(duplicate).hexdigest(),
            catalog=CATALOG_VERSION,
        )


def test_row_preserves_class_and_does_not_consume_function_or_subgroup():
    row = {
        "target_id": "fixture",
        "entity_id": "chembl:fixture",
        "primary_component_id": 5.0,
        "taxonomy_id": 9606,
        "target_components": "form",
        "target_subclass_evidence": "evidence",
        "iuphar_match_status": "matched",
        "iuphar_target_id": "42",
        "target_class_profile_sha256": "profile",
        "iuphar_family_ids": '["151"]',
        "iuphar_family_paths": '[{"family_id":"151","root_to_leaf":["691","136","151"]}]',
        "effective_class": "Transporter",
        "effective_subclasses": '["ABC"]',
        "target_subgroup": None,
    }
    original = row.copy()
    scope = FamilyScope.from_row(row)
    assert (
        scope is not None
        and scope.component_id == 5
        and scope.paths == (("691", "136", "151"),)
    )
    unrelated = dict(
        row, target_subgroup="B", target_ec_numbers="[]", target_xref_go_function="[]"
    )
    assert FamilyScope.from_row(unrelated) == scope
    for name in ("target_components", "target_subclass_evidence"):
        assert FamilyScope.from_row({**row, name: "changed"}) != scope
    assert row == original
    for key, value in [
        ("iuphar_match_status", "ambiguous"),
        ("iuphar_family_ids", '["152"]'),
        ("iuphar_family_paths", "[]"),
        ("iuphar_family_paths", "null"),
        ("iuphar_family_paths", "[{}]"),
        ("primary_component_id", 5.1),
        ("taxonomy_id", True),
    ]:
        assert FamilyScope.from_row({**row, key: value}) is None
    assert _load().lookup(None, payload={}) is None


def test_review_preserves_the_published_family_label() -> None:
    dictionary = _csv(ROOT / "reports/evidence/14846/dictionary.csv")
    rows = [
        row
        for row in dictionary
        if (row["parent"], row["label"]) == ("Transporter", "ABC")
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["axis"] == "family" and row["decision"] == "KEEP_EXACT"
    for layer in ("working", "effective", "L2A", "L2B", "L2C"):
        assert int(row[layer]) == len(MEMBERS)
