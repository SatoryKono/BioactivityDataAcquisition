"""Public contracts for the pure reference model."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.reference_catalog import (
    Coverage,
    FamilyEdge,
    IdentityEdge,
    LedgerEntry,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    Scope,
    TypeAssertion,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation
from iuphar_target_class.reviewed_catalog import merge_reviewed_catalog

pytestmark = pytest.mark.unit

P = Provenance("origin", "row", "sha", "decision")
S = Scope("symbol", "gene_symbol", "human", "protein")
DEFAULT_LIMITS = Limits(20, 20)


def catalog(
    *,
    edges=(),
    ledger=(),
    coverage=(),
    limits=DEFAULT_LIMITS,
    memberships=(),
    graph=(),
    types=(),
):
    return ReferenceCatalog(edges, memberships, graph, types, coverage, ledger, limits)


def test_unresolved_alternative_blocks_unique_but_proven_rejection_does_not():
    edge = IdentityEdge("A", S, "gene", P)
    unresolved = LedgerEntry(S, "gene", "B", "unresolved", P, "not reviewed")
    rejected = LedgerEntry(S, "gene", "B", "rejected_with_proof", P, "incompatible")
    complete = Coverage(S, True, P)
    result = catalog(edges=(edge,), ledger=(unresolved,), coverage=(complete,)).search(
        S, "gene"
    )
    assert result.status == "ambiguous"
    assert result.candidates == ("A", "B")
    result = catalog(edges=(edge,), ledger=(rejected,), coverage=(complete,)).search(
        S, "gene"
    )
    assert result.status == "matched"
    assert result.ledger == (rejected,)


def test_scope_coverage_no_hit_unknown_incompatible_and_stable_hit():
    edge = IdentityEdge("A", S, "gene", P)
    rejected = LedgerEntry(S, "bad", "B", "rejected_with_proof", P, "proof")
    c = catalog(edges=(edge,), ledger=(rejected,), coverage=(Coverage(S, True, P),))
    assert c.search(S, "missing").status == "no_hit"
    assert c.search(S, "bad").status == "incompatible"
    other = Scope("symbol", "gene_symbol", "mouse", "protein")
    assert c.search(other, "missing").status == "unknown"
    incomplete = catalog(edges=(edge,))
    assert incomplete.search(S, "gene").status == "unknown"
    assert incomplete.search(S, "gene", stable_id=True).status == "matched"


def test_limits_preserve_candidates_and_fingerprint():
    c = catalog(
        edges=(IdentityEdge("A", S, "gene", P), IdentityEdge("B", S, "gene", P)),
        limits=Limits(20, 1),
    )
    result = c.search(S, "gene", stable_id=True)
    assert result.status == "resource_limit"
    assert result.candidates == ("A", "B")
    assert result.limits_fingerprint == c.limits.fingerprint
    assert Limits(20, 2).fingerprint != c.limits.fingerprint


@pytest.mark.parametrize("limit", [Limits(1, 20), Limits(20, 1), Limits(20, 20)])
@pytest.mark.parametrize("complete", [False, True])
def test_indexed_search_equals_exhaustive_with_coverage_and_limits(limit, complete):
    other = Scope("ensembl_gene_id", "id", "human", "protein")
    edge = IdentityEdge("A", S, "gene", P)
    unresolved = LedgerEntry(S, "gene", "B", "unresolved", P, "not reviewed")
    reference = catalog(
        edges=(edge, IdentityEdge("C", other, "gene", P)),
        ledger=(unresolved,),
        coverage=(Coverage(S, complete, P),),
        limits=limit,
    )
    for scope, value in ((S, "gene"), (S, "missing"), (other, "gene")):
        for stable_id in (False, True):
            assert reference.search(
                scope, value, stable_id=stable_id
            ) == reference.search(scope, value, stable_id=stable_id, indexed=False)


def test_dedup_immutability_and_separate_annotation_facts():
    edge = IdentityEdge("A", S, "gene", P)
    edges = [edge, edge]
    stub = Membership("2362", "0853", None, "target", None, P)
    graph = FamilyEdge("0853", "parent", P)
    typ = TypeAssertion("2362", "type", None, None, "target", None, P)
    c = catalog(edges=edges, memberships=(stub, stub), graph=(graph,), types=(typ,))
    edges.clear()
    assert c.identity_edges == (edge,)
    assert c.memberships == (stub,)
    assert c.family_graph == (graph,) and c.type_assertions == (typ,)
    with pytest.raises(FrozenInstanceError):
        stub.taxon = "human"
    assert c == catalog(
        edges=(edge,), memberships=(stub,), graph=(graph,), types=(typ,)
    )


def test_permutations_and_repeated_origin_preserve_decision():
    p2 = Provenance("origin", "other row", "sha", "decision")
    a = IdentityEdge("A", S, "gene", P)
    b = IdentityEdge("B", S, "gene", p2)
    coverage = Coverage(S, True, P)
    first = catalog(edges=(a, b, a), coverage=(coverage,))
    second = catalog(edges=(b, a), coverage=(coverage,))
    assert first == second
    assert first.search(S, "gene") == second.search(S, "gene")
    assert first.search(S, "gene").status == "ambiguous"


def test_excluded_aliases_remain_in_ledger_not_accepted_index():
    entries = tuple(
        LedgerEntry(S, name, "2351", "rejected_with_proof", P, "not a valid alias")
        for name in ("CALM1", "CALM2", "CALM3")
    )
    reference = catalog(ledger=entries, coverage=(Coverage(S, True, P),))
    for entry in entries:
        result = reference.search(S, entry.value)
        assert result.status == "incompatible"
        assert not result.candidates
        assert result.ledger == (entry,)


def test_unreviewed_calm_rows_from_source_remain_traceable_and_unaccepted():
    path = (
        Path(__file__).resolve().parents[3]
        / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv"
    )
    raw = path.read_bytes()
    rows = list(csv.DictReader(raw.decode("utf-8").splitlines()))
    entries = tuple(
        LedgerEntry(
            S,
            row["HGNC_NAME"],
            row["target_id"],
            "unresolved",
            Provenance(
                "reviewed-csv", str(index), hashlib.sha256(raw).hexdigest(), "pending"
            ),
            "CALM symbol conflicts with CTSL gene_name; independent review required",
        )
        for index, row in enumerate(rows, start=2)
        if row["target_id"] == "2351"
        and row["HGNC_NAME"] in {"CALM1", "CALM2", "CALM3"}
    )
    assert {entry.value for entry in entries} == {"CALM1", "CALM2", "CALM3"}
    reference = catalog(ledger=entries)
    for name in ("CALM1", "CALM2", "CALM3"):
        result = reference.search(S, name)
        assert result.status == "unknown"
        assert result.ledger and not reference.identity_edges
    assert path.read_bytes() == raw


def test_self_reviewed_calm_identity_rejections_are_source_bound():
    """Review CALM/2351 identity only; do not promote the draft ledger."""
    base = Path(__file__).resolve().parents[3] / "configs/reference/iuphar"
    name = "_IUPHAR_target.csv"
    source = parse_supplemental_csv(
        (base / "2026.3.1/sources/reviewed" / name).read_bytes(), name
    )
    draft = json.loads((base / "extended-v1/reviewed-inputs.json").read_bytes())
    raw_path = base / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    assert source.sha256 == draft["source_sha256"][name]
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == (
        "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
    )
    with raw_path.open(encoding="utf-8-sig", newline="") as handle:
        next(handle)
        raw_targets = [
            row for row in csv.DictReader(handle) if row["Target id"] == "2351"
        ]
    assert len(raw_targets) == 1
    assert (
        raw_targets[0]["Target name"],
        raw_targets[0]["HGNC symbol"],
        raw_targets[0]["HGNC id"],
        raw_targets[0]["Human SwissProt"],
    ) == ("cathepsin L", "CTSL", "2537", "P07711")

    scope = Scope("hgnc", "name", "9606", "target")
    entries = []
    observations = [row for row in draft["ledger"] if "calm_2351" in row["rules"]]
    assert len(observations) == 18
    for observation in observations:
        assert observation["source"] == name
        assert observation["decision"] == "unresolved"
        record = source.records[observation["source_row"] - 1]
        assert record.sha256 == observation["record_sha256"]
        assert observation["source_sha256"] == source.sha256
        assert (record.fields["target_id"], record.fields["gene_name"]) == (
            "2351",
            "CTSL",
        )
        assert record.fields["HGNC_NAME"] in {"CALM1", "CALM2", "CALM3"}
        entries.append(
            LedgerEntry(
                scope,
                record.fields["HGNC_NAME"],
                "2351",
                "rejected_with_proof",
                Provenance(name, str(record.record_number), record.sha256, "p.312"),
                "Self-reviewed human gene identity conflicts with CTSL target 2351",
            )
        )

    expected_rows = {
        "CALM1": {18, 22, 3783, 3787, 10093, 10097},
        "CALM2": {19, 23, 3784, 3788, 10094, 10098},
        "CALM3": {20, 24, 3785, 3789, 10095, 10099},
    }
    reference = catalog(ledger=tuple(entries), limits=Limits(100, 10))
    for symbol, expected in expected_rows.items():
        result = reference.search(scope, symbol)
        assert result == reference.search(scope, symbol, indexed=False)
        assert result.status == "incompatible" and not result.candidates
        assert {int(entry.provenance.source_row) for entry in result.ledger} == expected
        assert all(entry.decision == "rejected_with_proof" for entry in result.ledger)
    # The bounded review does not claim complete coverage or decide CTSL itself.
    assert reference.search(scope, "CTSL").status == "unknown"


def test_projection_preserves_annotation_without_new_identity_anchor():
    target = CatalogTarget("2362", (), None, None, None, (), ())
    annotation = ProviderAnnotation("2362", None, (), "hash", None, "payload")
    membership = Membership("2362", "0853", None, "target", None, P)
    reference = catalog(memberships=(membership,))
    result = merge_reviewed_catalog(
        (target,), {("2362", ""): annotation}, (), {}, reference_catalog=reference
    )
    assert result.catalog == (target,)
    assert result.annotations[("2362", "")] == annotation
    assert result.reference_catalog is not None
    assert result.reference_catalog.memberships == (membership,)
