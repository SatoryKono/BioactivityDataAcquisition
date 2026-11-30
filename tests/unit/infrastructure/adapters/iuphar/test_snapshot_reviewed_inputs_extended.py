"""Synthetic v2 inputs are explicit and source bound."""

from __future__ import annotations

import copy
import json

import pytest

from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
    parse_reviewed_inputs,
)

pytestmark = pytest.mark.unit

SOURCE = b"synthetic source"


@pytest.fixture
def document():
    provenance = {
        "source": "fixture.csv",
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": sha256(SOURCE),
        "decision_ref": "review-1",
    }
    scope = {
        "namespace": "text",
        "field": "synonym",
        "taxon": "9606",
        "entity": "target",
        "component": None,
    }
    return {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 2,
        "source_sha256": {"fixture.csv": sha256(SOURCE)},
        "limits": {"max_records": 20, "max_candidates": 20},
        "identity_edges": [
            {
                "target_id": "1",
                "scope": scope,
                "value": "alias",
                "provenance": provenance,
            }
        ],
        "memberships": [
            {
                "target_id": "1",
                "family_id": "f",
                "taxon": "9606",
                "entity": "target",
                "component": None,
                "provenance": provenance,
            }
        ],
        "family_graph": [
            {"child_family_id": "f", "parent_family_id": "p", "provenance": provenance}
        ],
        "type_assertions": [
            {
                "target_id": "1",
                "type_name": "enzyme",
                "type_index": None,
                "taxon": "9606",
                "entity": "target",
                "component": None,
                "provenance": provenance,
            }
        ],
        "coverage": [{"scope": scope, "complete": True, "provenance": provenance}],
        "ledger": [
            {
                "scope": scope,
                "value": "alias",
                "target_id": "2",
                "decision": "unresolved",
                "provenance": provenance,
                "reason": "pending",
            }
        ],
    }


def parse(doc, sources=None):
    return parse_extended_reviewed_inputs(
        json.dumps(doc).encode(),
        sources={"fixture.csv": SOURCE} if sources is None else sources,
    )


def test_typed_facts_and_unresolved_are_preserved(document):
    catalog = parse(document)
    assert (
        len(catalog.memberships)
        == len(catalog.family_graph)
        == len(catalog.type_assertions)
        == 1
    )
    scope = catalog.identity_edges[0].scope
    result = catalog.search(scope, "alias")
    assert result.status == "ambiguous"
    assert result.candidates == ("1", "2")
    assert result.coverage_complete
    assert catalog.search(scope, "missing").status == "no_hit"


def test_no_implicit_v2_or_inferred_approval(document):
    with pytest.raises(ValueError, match="schema"):
        parse_reviewed_inputs(json.dumps(document).encode())
    document["identity_edges"] = []
    result = parse(document)
    assert result.search(result.ledger[0].scope, "alias").status == "unknown"
    document["schema_version"] = 1
    with pytest.raises(ValueError, match="schema"):
        parse(document)


@pytest.mark.parametrize(
    "sources", [{}, {"fixture.csv": b"corrupt"}, {"fixture.csv": SOURCE, "extra": b"x"}]
)
def test_rejects_unverified_source_bytes(document, sources):
    with pytest.raises(ValueError, match="digest mismatch"):
        parse(document, sources)


@pytest.mark.parametrize(
    "change", ["source", "source_hash", "decision_ref", "complete", "unknown"]
)
def test_rejects_invalid_review_or_schema(document, change):
    document = copy.deepcopy(document)
    if change in {"source", "source_hash", "decision_ref"}:
        edge = document["identity_edges"][0]
        edge["provenance"] = dict(edge["provenance"])
        edge["provenance"][change] = ""
    elif change == "complete":
        document["coverage"][0]["complete"] = 1
    else:
        document["unexpected"] = True
    with pytest.raises(ValueError):
        parse(document)
