"""Reproduce RF-214 GO observations without approving a function."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest
from iuphar_target_class.molecular_function import FunctionScope, read_function

from bioetl.application.pipelines.uniprot.extractors._crossref_go import (
    extract_go_terms,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "reports/evidence/14853"
SNAPSHOT = (HERE / "quickgo.json").read_bytes()
REVIEW = json.loads((HERE / "review.json").read_bytes())
SOURCE = REVIEW["source"]["sha256"]
CASES = REVIEW["cases"]
ROWS = json.loads(SNAPSHOT)["results"]
SCOPE = FunctionScope(
    **next(c["scope"] for c in CASES if c["scope"]["accession"] == "Q15020")
)
TERM = "GO:0030621"


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_snapshot_and_component_sources():
    # Public SHA-256 of the two question bindings.
    digest = "bce833a167ad0ed1b9e2b7c758f3fcf24f3f0ccae5613c1088808e96b0a5e902"  # pragma: allowlist secret
    assert sha256((HERE / "review.json").read_bytes()).hexdigest() == digest
    for path, expected in REVIEW["inputs"].items():
        assert (
            sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == expected
        )
    review = ROOT / "reports/evidence/target-gold-v13/rf002h-review.csv"
    receipt = json.loads(review.with_suffix(".json").read_bytes())["audit"][
        "negative_refresh"
    ]
    assert REVIEW["source"] == {k: receipt[k] for k in ("sha256", "observed", "url")}
    assert sha256(SNAPSHOT).hexdigest() == SOURCE
    fields = ("geneProductId", "goId", "qualifier", "reference")
    assert [[row[k] for k in fields] for row in ROWS] == receipt["annotations"]
    assert len(ROWS) == len({r["id"] for r in ROWS}) == 4
    assert not REVIEW["admitted"]
    assert {c["scope"]["target_id"] for c in CASES} == {
        "CHEMBL6066169",
        "CHEMBL6066463",
    }
    assert {s["annotation_id"] for c in CASES for s in c["statements"]} == {
        r["id"] for r in ROWS
    }


@pytest.mark.parametrize("case", CASES)
def test_replay_source_statements_and_holds(case):
    scope = FunctionScope(**case["scope"])
    [component] = [
        row
        for path in REVIEW["inputs"]
        if "/14830/" in path
        for row in _csv(ROOT / path)
        if row["target_id"] == scope.target_id
    ]
    [entry] = [
        row
        for row in _csv(ROOT / "reports/evidence/target-gold-v13/rf002h-review.csv")
        if row["target_id"] == scope.target_id
    ]
    assert component["description_sha256"] == scope.description_sha256
    assert (
        int(entry["component_id"])
        == int(component["component_id"])
        == scope.component_id
    )
    assert int(entry["taxonomy_id"]) == int(component["taxon"]) == scope.taxon
    assert (
        entry["accession"] == component["accession"] == scope.accession == scope.product
    )
    for key in ("entry_version", "sequence_version", "entity_id"):
        assert case[key] == entry[key]
    assert case["unresolved_isoforms"] == entry["isoform_ids"].split("|")
    assert len(case["unresolved_isoforms"]) > 1
    result = read_function(
        SNAPSHOT,
        expected_sha256=SOURCE,
        binding=scope,
        component=scope,
        term=case["term"],
    )
    assert result.source_sha256 == SOURCE
    assert [asdict(s) for s in result.statements] == case["statements"]
    assert result.polarity == case["polarity"]
    assert result.polarity == ("conflict" if scope == SCOPE else "NOT|enables")
    assert all(
        ref in entry["go_not"] + entry["go_experimental"] + entry["go_bibliography"]
        for ref in result.primary_references
    )
    assert {"isoform_unspecified", "missing_14654"} <= set(case["hold"])


def _read(rows, scope=SCOPE, term=TERM):
    data = json.dumps({"numberOfHits": len(rows), "results": rows}).encode()
    return read_function(
        data,
        expected_sha256=sha256(data).hexdigest(),
        binding=scope,
        component=scope,
        term=term,
    )


def test_three_controls_are_indistinguishable_in_the_short_projection():
    projections = []
    for qualifier, expected in [
        ("enables", "enables"),
        ("NOT|enables", "NOT|enables"),
        (None, "unknown"),
    ]:
        row = dict(ROWS[2], qualifier=qualifier)
        assert _read([row]).polarity == expected
        props = [
            {"key": "GoTerm", "value": "F:control"},
            {"key": "GoEvidenceType", "value": "IDA:PubMed"},
        ]
        if qualifier:
            props.append({"key": "Qualifier", "value": qualifier})
        projected = json.loads(
            extract_go_terms([{"database": "GO", "id": TERM, "properties": props}])
        )[0]
        assert set(projected) == {"id", "term", "aspect", "evidence"}
        assert _read([projected]).polarity == "unknown"
        projections.append(projected)
    assert projections[0] == projections[1] == projections[2]


@pytest.mark.parametrize(
    "change",
    [
        {"goAspect": "biological_process"},
        {"goAspect": "cellular_component"},
        {"geneProductId": "UniProtKB:Q15020-1"},
        {"taxonId": 10090},
        {"extensions": [{"form": "other"}]},
        {"goId": "GO:0036002"},
        {"reference": ""},
        {"reference": "GO_REF:0000001"},
        {"id": "UniProtKB:P84103!1"},
        {"qualifier": "involved_in"},
        {"qualifier": "NOT"},
        {"qualifier": "contributes_to"},
        {"goEvidence": "IEA"},
        {"evidenceCode": None},
    ],
)
def test_inapplicable_negative_does_not_prove_either_polarity(change):
    assert _read([ROWS[1] | change]).polarity == "unknown"


@pytest.mark.parametrize(
    "change",
    [
        {"target_id": "CHEMBL1"},
        {"taxon": 10090},
        {"component_id": 42},
        {"product": "Q15020-1"},
        {"accession": "Q15021", "product": "Q15021"},
        {"description_sha256": "0" * 64},
    ],
)
def test_mismatched_component_rejected(change):
    with pytest.raises(ValueError, match="scope"):
        read_function(
            SNAPSHOT,
            expected_sha256=SOURCE,
            binding=SCOPE,
            component=replace(SCOPE, **change),
            term=TERM,
        )


def test_negation_does_not_cross_terms_or_forms():
    assert _read([ROWS[1]]).polarity == "NOT|enables"
    assert _read(ROWS, term="GO:0036002").polarity == "unknown"
    assert _read(ROWS, scope=replace(SCOPE, product="Q15020-1")).polarity == "unknown"
    assert _read([]).polarity == "unknown"


def test_dependent_duplicates_and_order_do_not_resolve_conflicts():
    duplicate = dict(ROWS[2], id="UniProtKB:Q15020!9999")
    result = _read([*ROWS, duplicate])
    assert len(result.statements) == 4
    assert len(result.primary_references) == 3
    assert result.polarity == "conflict"
    assert result.statements == _read([duplicate, *reversed(ROWS)]).statements
    with pytest.raises(ValueError, match="duplicate"):
        _read([*ROWS, ROWS[2]])


def test_corruption_or_truncation_rejected():
    with pytest.raises(ValueError, match="digest"):
        read_function(
            SNAPSHOT + b" ",
            expected_sha256=SOURCE,
            binding=SCOPE,
            component=SCOPE,
            term=TERM,
        )
    data = json.dumps({"numberOfHits": 4, "results": ROWS[2:]}).encode()
    with pytest.raises(ValueError, match="incomplete"):
        read_function(
            data,
            expected_sha256=sha256(data).hexdigest(),
            binding=SCOPE,
            component=SCOPE,
            term=TERM,
        )


def test_identifiers_only_accept_ascii_digits():
    with pytest.raises(ValueError, match="component"):
        replace(SCOPE, target_id="CHEMBL1\u0663")
    with pytest.raises(ValueError, match="scope"):
        _read(ROWS, term="GO:003062\u0661")
    assert _read([dict(ROWS[2], reference="PMID:12\u0660")]).polarity == "unknown"
    assert _read([dict(ROWS[2], id="UniProtKB:Q15020!1\u0661")]).polarity == "unknown"
