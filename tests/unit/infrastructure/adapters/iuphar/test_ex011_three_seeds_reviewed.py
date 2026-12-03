"""Bounded source-backed self-review, not species or identity qualification."""

import csv
import io
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar._snapshot_extended_review import (
    ReviewedReferenceCatalog,
    parse_extended_reviewed_inputs,
)
from iuphar_target_class.reference_annotations import (
    ExactScopeProjection,
    ExactScopeReference,
    FamilyName,
    resolve_reference_projection,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
SOURCES = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
INPUT = ROOT / "configs/reference/iuphar/extended-v1/ex011-three-seeds-reviewed.json"


def test_three_seed_memberships_against_raw_sources_and_parser():
    raw = INPUT.read_bytes()
    doc = json.loads(raw)
    sources = {name: (SOURCES / name).read_bytes() for name in doc["source_sha256"]}
    catalog = parse_extended_reviewed_inputs(raw, sources=sources)
    assert isinstance(catalog, ReviewedReferenceCatalog)
    expected = {
        "1797": ("EGFR", "0320"),
        "2351": ("CTSL", "0728"),
        "2435": ("ACAT1", "0104"),
    }
    assert len(catalog.memberships) == len(catalog.family_definitions) == 3
    assert not catalog.identity_edges and not catalog.type_assertions
    assert not catalog.family_graph and not catalog.coverage and not catalog.type_pairs
    families = list(csv.DictReader(io.StringIO(sources["_IUPHAR_family.csv"].decode())))
    targets = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    definitions = {item["family_id"]: item for item in doc["family_definitions"]}
    for item in doc["memberships"]:
        target, family = item["target_id"], item["family_id"]
        symbol, expected_family = expected[target]
        assert family == expected_family
        assert (
            item["taxon"] is None
            and item["entity"] == "target"
            and item["component"] is None
        )
        provenance = item["provenance"]
        assert provenance["source"] == "_IUPHAR_family.csv"
        # Source rows count data records after the CSV header, not physical lines.
        row = families[int(provenance["source_row"]) - 1]
        assert row["family_id"] == family and target in row["target_id"].split("|")
        definition = definitions[family]
        assert definition["provenance"] == provenance
        assert definition["name"] == row["family_name"]
        assert any(
            r["target_id"] == target
            and r["gene_name"] == symbol
            and r["family_id"] == family
            and r["family_name"] == row["family_name"]
            for r in targets
        )
    assert {m.target_id for m in catalog.memberships} == set(expected)
    corrupted = dict(sources)
    corrupted["_IUPHAR_target.csv"] += b"tampered"
    with pytest.raises(ValueError, match="digest mismatch"):
        parse_extended_reviewed_inputs(raw, sources=corrupted)


@pytest.mark.parametrize("target_id", ["1797", "2351", "2435"])
def test_unscoped_seed_does_not_imply_human_or_unknown_taxon_projection(target_id):
    raw = INPUT.read_bytes()
    doc = json.loads(raw)
    sources = {name: (SOURCES / name).read_bytes() for name in doc["source_sha256"]}
    catalog = parse_extended_reviewed_inputs(raw, sources=sources)
    reference = ExactScopeReference(
        "bounded-review",
        "bounded-review",
        catalog,
        tuple(
            FamilyName(item.family_id, item.name, item.provenance)
            for item in catalog.family_definitions
        ),
    )
    for taxon in (None, "9606"):
        assert (
            resolve_reference_projection(
                reference, target_id=target_id, taxon=taxon, entity="target"
            )
            == ExactScopeProjection()
        )
