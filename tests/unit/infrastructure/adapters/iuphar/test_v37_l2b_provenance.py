"""Regression coverage from #15060, separate from the frozen #14803 inputs."""

from __future__ import annotations

import csv
import json

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_subclass_provenance import (
    SPECIES_GROUP_COMPONENTS,
    REVIEWED_ENTRY_VERSIONS,
)
from iuphar_target_class.other_protein_review import REVIEWED_PROTEINS
from tests.unit.infrastructure.adapters.iuphar import test_v37_l2b

pytestmark = pytest.mark.unit
bundle = test_v37_l2b.bundle
candidate = test_v37_l2b.candidate
_ROOT = test_v37_l2b._ROOT
_classify = test_v37_l2b._classify
_input = test_v37_l2b._input


@pytest.mark.parametrize("target", ["CHEMBL1785", "CHEMBL1075094"])
def test_subclass_provenance_is_checked_without_accepted(candidate, target):
    if target == "CHEMBL1785":
        controls = (
            _ROOT / "tests/fixtures/iuphar/target-classification-rf002/business.jsonl"
        )
        item = next(
            row
            for row in map(json.loads, controls.read_text("utf-8").splitlines())
            if row["target_id"] == target
        )
    else:
        item, _ = _input(target)
    row = _classify(candidate, item)
    compact = {k: v for k, v in row.items() if k not in item or k == "target_id"}
    original = json.loads(row["target_subclass_evidence"])
    assert valid_effective_subclasses(row)
    assert valid_projected_effective_subclasses(compact)
    without_version = compact.copy()
    del without_version["effective_subclass_projection_version"]
    assert not valid_projected_effective_subclasses(without_version)
    for key, replacement in (
        ("component_id", "99999999"),
        ("component_id", None),
        ("accession", None),
        ("accession", "Q00001"),
        ("release", "2020.1.1"),
        ("snapshot_id", "gtopdb:2026.3.1:" + "0" * 64),
        ("rule_version", "target-subclass-9.9.9"),
    ):
        changed = serialize_json_canonical({**original, key: replacement})
        assert not valid_effective_subclasses(
            {**row, "target_subclass_evidence": changed}
        ), key
        assert not valid_projected_effective_subclasses(
            {**compact, "target_subclass_evidence": changed}
        ), key
    assert json.loads(row["target_subclass_evidence"]) == original


def test_reviewed_release_and_species_group_scope_match_sources():
    assert REVIEWED_ENTRY_VERSIONS == {
        key: review.entry_version for key, review in REVIEWED_PROTEINS.items()
    }
    groups = {}
    for path in (_ROOT / "reports/evidence/14830").glob("batch-*.csv"):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["flags"] == "ec_unbound|species_group":
                    groups[row["target_id"]] = (
                        row["component_id"],
                        row["accession"],
                        row["taxon"],
                    )
    assert len(groups) == 18
    assert SPECIES_GROUP_COMPONENTS == groups


def test_compact_species_group_without_ec_accession(candidate):
    # Gold v13, component 7860. EC cannot bind an accession at genus level.
    name = "1,3-beta-glucan synthase"
    component = {
        "accession": "Q4WLT4",
        "component_description": name,
        "component_id": 7860,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"component_synonym": "2.4.1.34", "syn_type": "EC_NUMBER"}
        ],
    }
    item = {
        "target_id": "CHEMBL2364674",
        "target_type": "SINGLE PROTEIN",
        "pref_name": name,
        "organism": "Aspergillus",
        "taxonomy_id": 5052,
        "primary_component_id": 7860,
        "component_ids": "[7860]",
        "component_accessions": '["Q4WLT4"]',
        "component_descriptions": json.dumps([name]),
        "component_types": '["PROTEIN"]',
        "component_relationships": '["SINGLE PROTEIN"]',
        "species_group_flag": True,
        "target_ec_numbers": "2.4.1.34",
        "target_components": json.dumps(component),
    }
    row = _classify(candidate, item)
    ec = json.loads(row["ec_evidence"])
    assert ec["accession"] is None
    assert ec["reason"] == "target_taxon_not_specific"
    compact = {k: v for k, v in row.items() if k not in item or k == "target_id"}
    assert valid_projected_effective_subclasses(compact)
    evidence = json.loads(compact["target_subclass_evidence"])
    assert evidence["accession"] == "Q4WLT4"
    evidence["accession"] = "Q4JEY0"
    compact["target_subclass_evidence"] = serialize_json_canonical(evidence)
    assert not valid_projected_effective_subclasses(compact)
