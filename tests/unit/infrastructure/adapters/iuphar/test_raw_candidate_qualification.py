"""Source-bound raw species candidate controls."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
import subprocess
import sys
import zlib
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl.infrastructure.adapters.iuphar import _raw_candidate_qualification
from bioetl.infrastructure.adapters.iuphar._extended_qualification import (
    load_isolated_extended_qualification,
)
from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    RAW_SHA256,
    load_raw_candidate_companion,
    load_raw_candidate_qualification,
    render_raw_candidate,
)
from iuphar_target_class.identifier_normalization import (
    approved_symbol_key,
    decode_token_escapes,
    normalize_text,
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    parse_uniprot_isoform,
    split_tokens,
)
from iuphar_target_class.matching import (
    ENSEMBL_GENE,
    ENTREZ_GENE,
    EXACT_NAME,
    EXACT_SYNONYM,
    GENE_NAME,
    HGNC_NAME,
    MatchQuery,
    collect_candidates,
    resolve_match,
    validate_identity,
)
from iuphar_target_class.pipeline import (
    IndexedSnapshot,
    _conflict_catalog,
    _extended_reference_results,
    _shortlist,
)
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    LedgerEntry,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

pytestmark = pytest.mark.unit

RAW = (
    Path(__file__).resolve().parents[5]
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)
TAXA = ("9606", "10090", "10116")
CHANNEL_FIELDS = {
    ("uniprot", "accession"): "uniprot_ids",
    ("entrez", "gene_id"): "entrez_gene_ids",
    ("ensembl", "gene_id"): "ensembl_gene_ids",
    ("hgnc", "id"): "hgnc_ids",
    ("hgnc", "name"): "hgnc_names",
}
MISSING = "__RAW_CANDIDATE_MISSING__"


def test_raw_reference_requires_explicitly_incomplete_isolated_snapshot():
    ref = ReferenceCatalog((), (), (), (), (), (), Limits(100, 10))
    original = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=False,
        admission_complete=False,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={"type": "class"},
        family_to_class={"family": "class"},
        type_to_subclass={"type": "subclass"},
        family_to_subclass={"family": "subclass"},
        complex_ids=frozenset({"complex"}),
    )
    isolated = original.with_isolated_reference(ref)

    assert isolated.reference_catalog is ref
    assert isolated.official_species == frozenset()
    assert isolated.complete is False and isolated.admission_complete is False
    assert original.reference_catalog is None and original.official_species is None
    assert (
        replace(
            isolated,
            reference_catalog=original.reference_catalog,
            official_species=original.official_species,
        )
        == original
    )
    for invalid in (
        replace(original, complete=True),
        replace(original, admission_complete=True),
        replace(original, admission_complete=None),
    ):
        with pytest.raises(ValueError, match="incomplete isolated snapshot"):
            invalid.with_isolated_reference(ref)


def _query_key(channel, value):
    if channel == ("hgnc", "name"):
        return approved_symbol_key(value)
    if channel in {("gene", "gene_name"), ("text", "full_name"), ("text", "synonym")}:
        return normalize_text(value)
    return value


def _shard(value):
    return zlib.crc32(value.encode("utf-8")) % 1024


def _reference_scan_shards(catalog):
    """Partition raw facts, ledger and scope coverage without using their indexes."""
    edges = defaultdict(list)
    ledger = defaultdict(list)
    coverage = defaultdict(list)
    for item in catalog.identity_edges:
        channel = (item.scope.namespace, item.scope.field)
        edges[channel, _shard(_query_key(channel, item.value))].append(item)
    for item in catalog.ledger:
        channel = (item.scope.namespace, item.scope.field)
        ledger[channel, _shard(_query_key(channel, item.value))].append(item)
    for item in catalog.coverage:
        coverage[item.scope.namespace, item.scope.field].append(item)
    shards = {
        key: ReferenceCatalog(
            tuple(edges[key]),
            (),
            (),
            (),
            tuple(coverage[key[0]]),
            tuple(ledger[key]),
            catalog.limits,
        )
        for key in edges.keys() | ledger.keys()
    }
    empty = {
        channel: ReferenceCatalog((), (), (), (), tuple(group), (), catalog.limits)
        for channel, group in coverage.items()
    }
    return shards, empty, ReferenceCatalog((), (), (), (), (), (), catalog.limits)


def _scan_reference_results(query, scan_shards):
    """Reconstruct query references through public unindexed searches only."""
    if query.organism is None:
        return ()
    shards, empty, default = scan_shards
    hgnc_names = tuple(dict.fromkeys((*query.hgnc_names, *query.approved_hgnc_symbols)))
    synonyms = ()
    if query.use_synonyms and query.ec_state == "absent":
        names = (query.name,) if query.name else ()
        synonyms = tuple(dict.fromkeys((*query.synonyms, *names)))
    channels = (
        (ENSEMBL_GENE, ("ensembl", "gene_id"), query.ensembl_gene_ids, True),
        (ENTREZ_GENE, ("entrez", "gene_id"), query.entrez_gene_ids, True),
        (HGNC_NAME, ("hgnc", "name"), hgnc_names, False),
        (GENE_NAME, ("gene", "gene_name"), query.gene_names, False),
        (EXACT_NAME, ("text", "full_name"), (query.name,) if query.name else (), False),
        (EXACT_SYNONYM, ("text", "synonym"), synonyms, False),
    )
    return tuple(
        (
            method,
            value,
            shards.get(
                (channel, _shard(_query_key(channel, value))),
                empty.get(channel, default),
            ).search(
                Scope(*channel, query.organism, "target"),
                value,
                stable_id=stable,
                indexed=False,
            ),
        )
        for method, channel, values, stable in channels
        for value in values
    )


def _reference_query_pair(query, snapshot, scan_shards):
    indexed = _extended_reference_results(query, snapshot)
    scanned = _scan_reference_results(query, scan_shards)
    assert indexed == scanned, query
    return replace(query, reference_results=indexed), replace(
        query, reference_results=scanned
    )


def _match_query(channel, value, taxon):
    fields = {"uniprot_ids": ()}
    fields[CHANNEL_FIELDS[channel]] = (value,)
    return MatchQuery(
        target_id=None,
        gene_symbol=None,
        gene_id=None,
        organism=taxon,
        name=None,
        synonyms=(),
        extended_policy=True,
        **fields,
    )


@pytest.fixture(scope="module")
def qualified():
    return load_raw_candidate_qualification(
        RAW, usage="isolated_qualification", limits=Limits(100000, 10000)
    )


@pytest.fixture(scope="module")
def reference_scan_shards(qualified):
    return _reference_scan_shards(qualified.snapshot.reference_catalog)


@pytest.fixture(scope="module")
def reference_queries(qualified):
    catalog = qualified.snapshot.reference_catalog
    # The shard oracle below is valid for this raw candidate only: there are no
    # coverage or ledger entries that also need partitioning.
    assert not catalog.coverage and not catalog.ledger
    values = defaultdict(set)
    candidates = defaultdict(set)
    edges = defaultdict(list)
    for edge in catalog.identity_edges:
        channel = (edge.scope.namespace, edge.scope.field)
        value = _query_key(channel, edge.value)
        values[channel].add(value)
        candidates[edge.scope, value].add(edge.target_id)
        edges[channel, _shard(value)].append(edge)
    expected_scopes = {
        Scope(namespace, field, taxon, "target")
        for namespace, field in CHANNEL_FIELDS
        for taxon in (TAXA if namespace != "hgnc" else ("9606",))
    }
    assert {scope for scope, _ in candidates} == expected_scopes
    assert all(MISSING not in group and "" not in group for group in values.values())
    shards = {
        key: ReferenceCatalog(tuple(group), (), (), (), (), (), catalog.limits)
        for key, group in edges.items()
    }
    empty = ReferenceCatalog((), (), (), (), (), (), catalog.limits)
    return values, candidates, shards, empty


@pytest.fixture(scope="module")
def matcher_shards(qualified):
    # Build independently from target fields, not snapshot.lookup. Include every
    # species variant of each target ID for the conflict-catalog stage.
    variants = defaultdict(list)
    groups = defaultdict(set)
    for index, target in enumerate(qualified.snapshot.catalog):
        variants[target.target_id].append((index, target))
        for channel, field in CHANNEL_FIELDS.items():
            for value in getattr(target, field):
                groups[channel, _shard(_query_key(channel, value))].add(
                    target.target_id
                )
    return {
        key: tuple(
            target
            for _, target in sorted(
                (item for target_id in ids for item in variants[target_id]),
                key=lambda item: item[0],
            )
        )
        for key, ids in groups.items()
    }


def _values_to_check(channel, values):
    queries = values | {"", MISSING}
    if channel == ("hgnc", "name"):
        queries |= {value.lower() for value in values}
    return sorted(queries)


def _expected_matcher_buckets(snapshot):
    """Rebuild all lookup buckets directly from target fields, not _channels."""
    buckets = defaultdict(list)
    for index, target in enumerate(snapshot.catalog):
        pairs = {("id", target.target_id)}
        for channel, values in (
            ("uniprot", target.uniprot_ids),
            ("hgnc", target.hgnc_ids),
            (
                "hgnc_name",
                tuple(
                    approved_symbol_key(value)
                    for value in (*target.hgnc_names, *target.approved_hgnc_symbols)
                ),
            ),
            ("ensembl_gene", target.ensembl_gene_ids),
            ("entrez_gene", target.entrez_gene_ids),
            ("gene_name", tuple(normalize_text(value) for value in target.gene_names)),
        ):
            pairs.update((channel, value) for value in values)
        for value in (*target.names, *target.synonyms, *(target.full_names or ())):
            pairs.add(("text", value))
            normalized = normalize_text(value)
            if normalized != value:
                pairs.add(("text_normalized", normalized))
        for channel, value in (
            ("gene_id", target.gene_id),
            ("gene_symbol", target.gene_symbol),
        ):
            if value:
                pairs.add((channel, value))
        for key in pairs:
            buckets[key].append(index)
    return {key: tuple(indices) for key, indices in buckets.items()}


@pytest.mark.parametrize(
    ("limits", "status"),
    ((Limits(100, 10), "ambiguous"), (Limits(100, 1), "resource_limit")),
)
def test_reference_scan_oracle_keeps_coverage_ledger_and_detects_index_loss(
    limits, status
):
    gene = Scope("gene", "gene_name", "9606", "target")
    full_name = Scope("text", "full_name", "9606", "target")
    synonym = Scope("text", "synonym", "9606", "target")
    origin = Provenance("source", "1", "digest", "decision")
    catalog = ReferenceCatalog(
        (
            IdentityEdge("A", gene, "alpha", origin),
            IdentityEdge("A", full_name, "alpha", origin),
        ),
        (),
        (),
        (),
        (Coverage(gene, True, origin), Coverage(full_name, True, origin)),
        (LedgerEntry(gene, "alpha", "B", "unresolved", origin, "needs review"),),
        limits,
    )
    snapshot = SimpleNamespace(reference_catalog=catalog)
    scan_shards = _reference_scan_shards(catalog)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "alpha",
        ("missing",),
        gene_names=("ALPHA", "absent"),
        extended_policy=True,
        ec_state="absent",
    )
    scanned = _scan_reference_results(query, scan_shards)
    assert scanned == (
        (GENE_NAME, "ALPHA", catalog.search(gene, "ALPHA", indexed=False)),
        (GENE_NAME, "absent", catalog.search(gene, "absent", indexed=False)),
        (EXACT_NAME, "alpha", catalog.search(full_name, "alpha", indexed=False)),
        (EXACT_SYNONYM, "missing", catalog.search(synonym, "missing", indexed=False)),
        (EXACT_SYNONYM, "alpha", catalog.search(synonym, "alpha", indexed=False)),
    )
    assert scanned[0][2].status == status
    assert scanned[0][2].candidates == ("A", "B")
    assert scanned[0][2].ledger and scanned[0][2].coverage_complete
    assert scanned[1][2].status == "no_hit"
    assert scanned[2][2].status == "matched"
    assert scanned[3][2].status == "unknown"
    for variant in (
        query,
        replace(query, use_synonyms=False),
        replace(query, ec_state="present"),
        replace(query, organism=None),
    ):
        _reference_query_pair(variant, snapshot, scan_shards)
    # The scan must not inherit a lost edge, ledger entry, or coverage scope.
    for index_name in ("_edge_index", "_ledger_index", "_coverage_index"):
        original = getattr(catalog, index_name)
        object.__setattr__(catalog, index_name, {})
        assert _extended_reference_results(query, snapshot) != scanned
        with pytest.raises(AssertionError):
            _reference_query_pair(query, snapshot, scan_shards)
        object.__setattr__(catalog, index_name, original)


def test_species_and_calm_controls(qualified):
    catalog = qualified.snapshot.reference_catalog
    human = Scope("uniprot", "accession", "9606", "target")
    mouse = Scope("uniprot", "accession", "10090", "target")
    assert "1797" in catalog.search(human, "P00533", stable_id=True).candidates
    assert "1797" in catalog.search(mouse, "Q01279", stable_id=True).candidates
    assert "1797" not in catalog.search(mouse, "P00533", stable_id=True).candidates
    assert "1797" not in catalog.search(human, "Q01279", stable_id=True).candidates
    symbol = Scope("hgnc", "name", "9606", "target")
    assert "2351" in catalog.search(symbol, "CTSL").candidates
    assert "2351" not in catalog.search(symbol, "CALM").candidates
    assert not catalog.coverage
    assert qualified.snapshot.complete is False
    assert qualified.snapshot.admission_complete is False
    assert qualified.snapshot.accepted_reference is None
    assert all(
        e.provenance.source_hash == RAW_SHA256 and "#" in e.provenance.origin_group
        for e in catalog.identity_edges
    )


def test_every_edge_has_source_record_and_column_witness(qualified):
    with RAW.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        next(reader)
        headers = next(reader)
        rows = {
            number: dict(zip(headers, row, strict=True))
            for number, row in enumerate(reader, 3)
        }
    for edge in qualified.snapshot.reference_catalog.identity_edges:
        row = rows[int(edge.provenance.source_row)]
        column = edge.provenance.origin_group.rsplit("#", 1)[1]
        source_value = row[column].strip()
        assert row["Target id"] == edge.target_id
        assert edge.value == (
            "HGNC:" + source_value if column == "HGNC id" else source_value.upper()
        )


def test_every_eligible_source_identifier_is_in_candidate(qualified):
    """Compare against CSV rows, not the candidate index derived from them."""
    with RAW.open(encoding="utf-8-sig", newline="") as stream:
        next(csv.reader(stream))  # Source version record.
        rows = list(csv.DictReader(stream))
    complex_ids = {
        row["Target id"].strip()
        for row in rows
        if row["Subunit id"].strip() or row["Subunit name"].strip()
    }
    expected = set()
    for number, row in enumerate(rows, 3):
        target = row["Target id"].strip()
        if (
            target in complex_ids
            or re.fullmatch(r"[1-9][0-9]*", target, re.ASCII) is None
        ):
            continue
        for taxon, prefix in (("9606", "Human"), ("10116", "Rat"), ("10090", "Mouse")):
            columns = [
                (f"{prefix} SwissProt", "uniprot", "accession", parse_uniprot_isoform),
                (f"{prefix} Entrez Gene", "entrez", "gene_id", parse_entrez_gene),
                (f"{prefix} Ensembl Gene", "ensembl", "gene_id", parse_ensembl_gene),
            ]
            if taxon == "9606":
                columns.append(("HGNC symbol", "hgnc", "name", parse_approved_symbol))
            for column, namespace, field, parse in columns:
                token = row[column].strip()
                if not token:
                    continue
                parsed = parse(token)
                if parsed.valid and not parsed.isoform_suffix and not parsed.version:
                    expected.add(
                        (
                            str(number),
                            target,
                            taxon,
                            namespace,
                            field,
                            parsed.value,
                            column,
                        )
                    )
            hgnc_id = row["HGNC id"].strip()
            if taxon == "9606" and re.fullmatch(r"[1-9][0-9]*", hgnc_id, re.ASCII):
                expected.add(
                    (
                        str(number),
                        target,
                        taxon,
                        "hgnc",
                        "id",
                        "HGNC:" + hgnc_id,
                        "HGNC id",
                    )
                )
    actual = {
        (
            edge.provenance.source_row,
            edge.target_id,
            edge.scope.taxon,
            edge.scope.namespace,
            edge.scope.field,
            edge.value,
            edge.provenance.origin_group.rsplit("#", 1)[1],
        )
        for edge in qualified.snapshot.reference_catalog.identity_edges
    }
    assert actual == expected


def test_reference_index_exactly_matches_exhaustive_buckets(qualified):
    catalog = qualified.snapshot.reference_catalog
    # Compare the complete index to an independent full traversal, including
    # duplicate source provenance and all colliding candidate targets.
    buckets = {}
    for edge in catalog.identity_edges:
        channel = (edge.scope.namespace, edge.scope.field)
        buckets.setdefault((edge.scope, _query_key(channel, edge.value)), []).append(
            edge
        )
    assert {key: tuple(value) for key, value in buckets.items()} == dict(
        catalog._edge_index
    )


def test_matcher_lookup_exactly_matches_exhaustive_channels(qualified):
    snapshot = qualified.snapshot
    assert _expected_matcher_buckets(snapshot) == dict(snapshot.lookup)


@pytest.mark.parametrize("channel", CHANNEL_FIELDS)
def test_reference_search_parity_for_all_raw_values(
    qualified, reference_queries, channel
):
    catalog = qualified.snapshot.reference_catalog
    values, candidates, shards, empty = reference_queries
    count = 0
    # Every value is searched in all three species, including scopes where it
    # is absent; HGNC names additionally use lowercase queries. Each shard
    # retains ALL edges for its normalized value, including other species and
    # colliding targets. Its public indexed=False search therefore has exactly
    # the same relevant facts as a full scan, without O(values * 32k edges).
    for value in _values_to_check(channel, values[channel]):
        key = _query_key(channel, value)
        exhaustive = shards.get((channel, _shard(key)), empty)
        for taxon in TAXA:
            scope = Scope(*channel, taxon, "target")
            expected_ids = tuple(sorted(candidates.get((scope, key), ())))
            for stable_id in (False, True):
                result = catalog.search(scope, value, stable_id=stable_id)
                assert result == exhaustive.search(
                    scope, value, stable_id=stable_id, indexed=False
                ), (scope, value, stable_id)
                assert result.candidates == expected_ids, (scope, value, stable_id)
                assert result.status == (
                    "ambiguous"
                    if len(expected_ids) > 1
                    else "matched"
                    if expected_ids and stable_id
                    else "unknown"
                ), (scope, value, stable_id)
                count += 1
    print(f"reference {channel}: {count} scoped/stable searches")


@pytest.mark.parametrize("channel", CHANNEL_FIELDS)
def test_matcher_shortlist_parity_for_each_indexed_channel(
    qualified, reference_queries, matcher_shards, reference_scan_shards, channel
):
    snapshot = qualified.snapshot
    values, _, _, _ = reference_queries
    count = 0
    # Indexed shortlist runs on the original full snapshot. The exhaustive
    # matcher scans a value shard constructed from catalog fields, with every
    # species variant of those target IDs retained for conflict detection.
    # These are single-channel queries, not all combinations of identifiers.
    for value in _values_to_check(channel, values[channel]):
        key = _query_key(channel, value)
        rows = matcher_shards.get((channel, _shard(key)), ())
        for taxon in TAXA:
            indexed_query, scan_query = _reference_query_pair(
                _match_query(channel, value, taxon), snapshot, reference_scan_shards
            )
            subset = _shortlist(indexed_query, snapshot)
            expected_subset = tuple(
                row
                for row in rows
                if key
                in {
                    _query_key(channel, item)
                    for item in getattr(row, CHANNEL_FIELDS[channel])
                }
            )
            assert subset == expected_subset, (channel, value, taxon)
            indexed_hits = collect_candidates(indexed_query, subset)
            exhaustive_hits = collect_candidates(scan_query, rows)
            assert indexed_hits == exhaustive_hits, (channel, value, taxon)
            indexed = validate_identity(
                indexed_query,
                _conflict_catalog(subset, SimpleNamespace(catalog=rows)),
                indexed_hits,
                snapshot_complete=snapshot.complete,
            )
            exhaustive = validate_identity(
                scan_query, rows, exhaustive_hits, snapshot_complete=snapshot.complete
            )
            assert indexed == exhaustive, (channel, value, taxon)
            count += 1
    print(f"matcher {channel}: {count} single-channel queries")


@pytest.mark.parametrize(
    ("value", "taxon"),
    (("P00533", "9606"), ("P00533", "10090"), ("Q01279", "10090")),
)
def test_legacy_uniprot_shortlist_parity(qualified, value, taxon):
    # Preserve the original legacy-policy species controls as well as the
    # extended-policy sweep above.
    snapshot = qualified.snapshot
    query = MatchQuery(None, (value,), None, None, taxon, None, ())
    subset = _shortlist(query, snapshot)
    hits = collect_candidates(query, subset)
    assert hits == collect_candidates(query, snapshot.catalog)
    assert validate_identity(
        query,
        _conflict_catalog(subset, snapshot),
        hits,
        snapshot_complete=snapshot.complete,
    ) == resolve_match(query, snapshot.catalog, snapshot_complete=snapshot.complete)


def test_full_catalog_exhaustive_controls(
    qualified, reference_queries, reference_scan_shards
):
    snapshot = qualified.snapshot
    catalog = snapshot.reference_catalog
    values, candidates, _, _ = reference_queries
    cases = set()
    for scope in {scope for scope, _ in candidates}:
        channel = (scope.namespace, scope.field)
        first = min(
            value for candidate_scope, value in candidates if candidate_scope == scope
        )
        cases.update((channel, first, taxon) for taxon in TAXA)
    # Full-catalog controls include every actual multi-target collision, not a
    # sampled index slice, plus missing values and wrong-species queries.
    for (scope, value), target_ids in candidates.items():
        if len(target_ids) > 1:
            channel = (scope.namespace, scope.field)
            cases.update((channel, value, taxon) for taxon in TAXA)
    for channel in CHANNEL_FIELDS:
        cases.update(
            (channel, value, taxon) for value in ("", MISSING) for taxon in TAXA
        )
    hgnc_name = ("hgnc", "name")
    cases.add((hgnc_name, min(values[hgnc_name]).lower(), "9606"))
    for channel, value, taxon in sorted(cases):
        scope = Scope(*channel, taxon, "target")
        for stable_id in (False, True):
            assert catalog.search(scope, value, stable_id=stable_id) == catalog.search(
                scope, value, stable_id=stable_id, indexed=False
            ), (scope, value, stable_id)
        indexed_query, scan_query = _reference_query_pair(
            _match_query(channel, value, taxon), snapshot, reference_scan_shards
        )
        subset = _shortlist(indexed_query, snapshot)
        indexed_hits = collect_candidates(indexed_query, subset)
        assert indexed_hits == collect_candidates(scan_query, snapshot.catalog), (
            channel,
            value,
            taxon,
        )
        indexed = validate_identity(
            indexed_query,
            _conflict_catalog(subset, snapshot),
            indexed_hits,
            snapshot_complete=snapshot.complete,
        )
        assert indexed == resolve_match(
            scan_query, snapshot.catalog, snapshot_complete=snapshot.complete
        ), (channel, value, taxon)
    # An actually absent field is distinct from a supplied empty string.
    for taxon in TAXA:
        query = replace(
            _match_query(("uniprot", "accession"), "", taxon), uniprot_ids=()
        )
        subset = _shortlist(query, snapshot)
        assert validate_identity(
            query,
            _conflict_catalog(subset, snapshot),
            collect_candidates(query, subset),
            snapshot_complete=snapshot.complete,
        ) == resolve_match(query, snapshot.catalog, snapshot_complete=snapshot.complete)
    print(f"full catalog controls: {len(cases)} values, plus {len(TAXA)} empty queries")


def test_rejects_production_and_unpinned_source(tmp_path):
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_raw_candidate_qualification(
            RAW, usage="production", limits=Limits(100000, 100)
        )
    changed = tmp_path / "targets_and_families.csv"
    changed.write_bytes(RAW.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_raw_candidate_qualification(
            changed, usage="isolated_qualification", limits=Limits(100000, 100)
        )


def test_ambiguous_cells_and_any_subunit_row_fail_closed(tmp_path, monkeypatch):
    with RAW.open(encoding="utf-8", newline="") as stream:
        source = csv.reader(stream)
        version, headers = next(source), next(source)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers)
    csv.writer(output).writerow(version)
    writer.writeheader()
    writer.writerow({"Target id": "1797", "Human SwissProt": "P00533|P08908"})
    writer.writerow({"Target id": "2351", "Human SwissProt": "P07711"})
    writer.writerow(
        {"Target id": "2351", "Subunit id": "3", "Human SwissProt": "P07711"}
    )
    path = tmp_path / "raw.csv"
    path.write_text(output.getvalue(), encoding="utf-8", newline="")
    monkeypatch.setattr(
        _raw_candidate_qualification,
        "RAW_SHA256",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    result = load_raw_candidate_qualification(
        path, usage="isolated_qualification", limits=Limits(100, 10)
    )
    assert not result.snapshot.reference_catalog.identity_edges
    assert result.excluded_cells == 1
    assert result.excluded_subunit_rows == 2


def test_v2_text_scopes_require_same_row_species_witness(tmp_path, monkeypatch):
    with RAW.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        version, headers = next(reader), next(reader)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers)
    csv.writer(output).writerow(version)
    writer.writeheader()
    writer.writerow(
        {
            "Target id": "1797",
            "Human SwissProt": "P00533",
            "Target name": "Example receptor",
            "HGNC name": "Example gene",
            "synonyms": r"Alpha\|Beta|Gamma",
        }
    )
    writer.writerow({"Target id": "1", "Target name": "Unscoped"})
    writer.writerow(
        {
            "Target id": "2",
            "Subunit id": "3",
            "Human SwissProt": "P00533",
            "Target name": "Complex",
        }
    )
    path = tmp_path / "raw.csv"
    path.write_text(output.getvalue(), encoding="utf-8", newline="")
    monkeypatch.setattr(
        _raw_candidate_qualification,
        "RAW_SHA256",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    candidate = load_raw_candidate_qualification(
        path, usage="isolated_qualification", limits=Limits(100, 10), version=2
    )
    catalog = candidate.snapshot.reference_catalog
    assert catalog is not None
    for field, value in (
        ("full_name", "example receptor"),
        ("synonym", "alpha|beta"),
        ("synonym", "gamma"),
    ):
        result = catalog.search(Scope("text", field, "9606", "target"), value)
        assert result.candidates == ("1797",)
        assert (
            result.status == "unknown"
        )  # incomplete text coverage cannot establish identity
        assert not catalog.search(
            Scope("text", field, "10090", "target"), value
        ).candidates
    assert catalog.search(
        Scope("gene", "gene_name", "9606", "target"), "EXAMPLE GENE"
    ).candidates == ("1797",)
    assert not catalog.search(
        Scope("text", "full_name", "9606", "target"), "unscoped"
    ).candidates
    assert not catalog.search(
        Scope("text", "full_name", "9606", "target"), "complex"
    ).candidates
    assert all(
        "scope=Human SwissProt" in edge.provenance.decision_ref
        for edge in catalog.identity_edges
        if edge.scope.namespace in {"text", "gene"}
    )


def test_v2_scalar_text_keeps_backslashes_but_synonyms_decode(tmp_path, monkeypatch):
    with RAW.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        version, headers = next(reader), next(reader)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers)
    csv.writer(output).writerow(version)
    writer.writeheader()
    writer.writerow(
        {
            "Target id": "1797",
            "Human SwissProt": "P00533",
            "Rat SwissProt": "P00533",
            "Mouse SwissProt": "Q01279",
            "HGNC name": r"Human\|Gene",
            "RGD name": r"Rat\Gene",
            "MGI name": r"Mouse\\Gene",
            "Target name": r"Target\Name|Literal",
            "synonyms": r"Alpha\|Beta|Slash\\Name|Other\q|Trail\\",
        }
    )
    path = tmp_path / "raw.csv"
    path.write_text(output.getvalue(), encoding="utf-8", newline="")
    monkeypatch.setattr(
        _raw_candidate_qualification,
        "RAW_SHA256",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    candidate = load_raw_candidate_qualification(
        path, usage="isolated_qualification", limits=Limits(100, 10), version=2
    )
    catalog = candidate.snapshot.reference_catalog
    assert catalog is not None
    for taxon, value in (
        ("9606", r"human\|gene"),
        ("10116", r"rat\gene"),
        ("10090", r"mouse\\gene"),
    ):
        scope = Scope("gene", "gene_name", taxon, "target")
        assert catalog.search(scope, value).candidates == ("1797",)
        assert not catalog.search(scope, decode_token_escapes(value)).candidates
    for taxon in TAXA:
        full_name = Scope("text", "full_name", taxon, "target")
        assert catalog.search(full_name, r"target\name|literal").candidates == ("1797",)
        assert not catalog.search(full_name, "targetname|literal").candidates
        synonym = Scope("text", "synonym", taxon, "target")
        for value in ("alpha|beta", r"slash\name", "otherq", "trail\\"):
            result = catalog.search(synonym, value)
            assert result.candidates == ("1797",)
            assert result.status == "unknown"
        assert not catalog.search(synonym, r"alpha\|beta").candidates
    with pytest.raises(ValueError, match="resource_limit"):
        load_raw_candidate_qualification(
            path, usage="isolated_qualification", limits=Limits(3, 10), version=2
        )


@pytest.fixture(scope="module")
def qualified_v2():
    profile = RAW.parents[4] / "raw-species-v2/candidate-profile.json"
    return load_raw_candidate_companion(
        profile,
        hashlib.sha256(profile.read_bytes()).hexdigest(),
        usage="isolated_qualification",
        limits=Limits(1_000_000, 10_000),
    )


def test_v2_saved_text_edges_and_indexed_exhaustive_controls(qualified_v2):
    candidate = qualified_v2
    snapshot = candidate.candidate.snapshot
    catalog = snapshot.reference_catalog
    assert catalog is not None
    scan_shards = _reference_scan_shards(catalog)
    for namespace, field, value in (
        ("gene", "gene_name", "epidermal growth factor receptor"),
        ("text", "full_name", "epidermal growth factor receptor"),
        ("text", "synonym", "her1"),
    ):
        scope = Scope(namespace, field, "9606", "target")
        assert "1797" in catalog.search(scope, value).candidates
        assert catalog.search(scope, value) == catalog.search(
            scope, value, indexed=False
        )
    assert json.loads(candidate.snapshot_bytes)["identity_edges"]
    assert snapshot.complete is False and snapshot.admission_complete is False
    for query in (
        MatchQuery(
            None,
            ("P00533",),
            None,
            None,
            "9606",
            "epidermal growth factor receptor",
            ("her1",),
            extended_policy=True,
            gene_names=("epidermal growth factor receptor",),
            ec_state="absent",
        ),
        MatchQuery(
            None,
            ("P00533",),
            None,
            None,
            "10090",
            None,
            ("her1",),
            extended_policy=True,
            ec_state="absent",
        ),
    ):
        indexed_query, scan_query = _reference_query_pair(query, snapshot, scan_shards)
        subset = _shortlist(indexed_query, snapshot)
        hits = collect_candidates(indexed_query, subset)
        assert hits == collect_candidates(scan_query, snapshot.catalog)
        assert validate_identity(
            indexed_query,
            _conflict_catalog(subset, snapshot),
            hits,
            snapshot_complete=False,
        ) == resolve_match(scan_query, snapshot.catalog, snapshot_complete=False)


def test_v2_mixed_queries_match_full_unindexed_catalog(qualified_v2):
    """Mix values from unrelated rows with absent and non-source text controls."""
    snapshot = qualified_v2.candidate.snapshot
    catalog = snapshot.reference_catalog
    assert catalog is not None
    rng = random.Random(13520)
    rows = snapshot.catalog
    channels = {
        ENSEMBL_GENE: ("ensembl", "gene_id", True),
        ENTREZ_GENE: ("entrez", "gene_id", True),
        HGNC_NAME: ("hgnc", "name", False),
        GENE_NAME: ("gene", "gene_name", False),
        EXACT_NAME: ("text", "full_name", False),
        EXACT_SYNONYM: ("text", "synonym", False),
    }
    for index in range(32):
        first, second, third = rng.sample(rows, 3)
        query = MatchQuery(
            target_id=first.target_id if index % 4 == 0 else None,
            uniprot_ids=first.uniprot_ids[:1],
            gene_symbol=second.gene_symbol,
            gene_id=third.gene_id,
            organism=("9606", "10090", "10116", None)[index % 4],
            name=(
                "&nbsp;",
                "synthetic &amp; absent",
                None,
                *(second.full_names or (None,)),
            )[index % 4],
            synonyms=("unknown alias", *third.synonyms[:1]),
            hgnc_names=first.hgnc_names[:1],
            ensembl_gene_ids=second.ensembl_gene_ids[:1],
            entrez_gene_ids=third.entrez_gene_ids[:1],
            gene_names=("synthetic gene", *first.gene_names[:1]),
            extended_policy=True,
            ec_state="absent" if index % 2 else "present",
        )
        indexed_references = _extended_reference_results(query, snapshot)
        for method, value, indexed in indexed_references:
            namespace, field, stable = channels[method]
            assert indexed == catalog.search(
                Scope(namespace, field, query.organism, "target"),
                value,
                stable_id=stable,
                indexed=False,
            )
        query = replace(query, reference_results=indexed_references)
        subset = _shortlist(query, snapshot)
        hits = collect_candidates(query, subset)
        assert hits == collect_candidates(query, snapshot.catalog)
        assert validate_identity(
            query, _conflict_catalog(subset, snapshot), hits, snapshot_complete=False
        ) == resolve_match(query, snapshot.catalog, snapshot_complete=False)


def test_v2_every_reference_and_matcher_index_bucket(qualified_v2):
    snapshot = qualified_v2.candidate.snapshot
    catalog = snapshot.reference_catalog
    assert catalog is not None
    edge_buckets = defaultdict(list)
    for edge in catalog.identity_edges:
        edge_buckets[
            (
                edge.scope,
                _query_key((edge.scope.namespace, edge.scope.field), edge.value),
            )
        ].append(edge)
    assert dict(catalog._edge_index) == {
        key: tuple(edges) for key, edges in edge_buckets.items()
    }

    assert dict(snapshot.lookup) == _expected_matcher_buckets(snapshot)


def test_v2_normalized_text_shortlists_cover_all_catalog_values(qualified_v2):
    snapshot = qualified_v2.candidate.snapshot
    expected = defaultdict(set)
    for index, target in enumerate(snapshot.catalog):
        for value in (*target.names, *target.synonyms, *(target.full_names or ())):
            expected[normalize_text(value)].add(index)

    assert expected
    for value, indices in expected.items():
        actual = set(snapshot.lookup.get(("text", value), ())) | set(
            snapshot.lookup.get(("text_normalized", value), ())
        )
        assert actual == indices, value


def test_v2_text_edges_have_complete_source_and_species_witnesses(qualified_v2):
    catalog = qualified_v2.candidate.snapshot.reference_catalog
    assert catalog is not None
    with RAW.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        next(reader)
        headers = next(reader)
        rows = {
            str(number): dict(zip(headers, row, strict=True))
            for number, row in enumerate(reader, 3)
        }
    witnesses = defaultdict(set)
    for edge in catalog.identity_edges:
        if edge.provenance.decision_ref == "unreviewed:raw-species-v1":
            key = (edge.provenance.source_row, edge.target_id, edge.scope.taxon)
            witnesses[key].add(edge.provenance.origin_group.rsplit("#", 1)[1])
    expected = set()
    for (number, target, taxon), columns in witnesses.items():
        row = rows[number]
        gene_column = {"9606": "HGNC name", "10116": "RGD name", "10090": "MGI name"}[
            taxon
        ]
        for column, namespace, field in (
            (gene_column, "gene", "gene_name"),
            ("Target name", "text", "full_name"),
            ("synonyms", "text", "synonym"),
        ):
            raw = row[column].strip()
            values = (
                (decode_token_escapes(token) for token in split_tokens(raw))
                if column == "synonyms"
                else (raw,)
            )
            for source_value in values:
                value = normalize_text(source_value)
                if value:
                    expected.add(
                        (
                            number,
                            target,
                            taxon,
                            namespace,
                            field,
                            value,
                            column,
                            min(columns),
                        )
                    )
    actual = {
        (
            edge.provenance.source_row,
            edge.target_id,
            edge.scope.taxon,
            edge.scope.namespace,
            edge.scope.field,
            edge.value,
            edge.provenance.origin_group.rsplit("#", 1)[1],
            edge.provenance.decision_ref.removeprefix(
                "unreviewed:raw-species-v2:scope="
            ),
        )
        for edge in catalog.identity_edges
        if edge.scope.namespace in {"gene", "text"}
    }
    assert actual == expected


def test_resource_limit_is_enforced():
    with pytest.raises(ValueError, match="resource_limit"):
        load_raw_candidate_qualification(
            RAW, usage="isolated_qualification", limits=Limits(1, 1)
        )


@pytest.fixture
def companion_files(tmp_path):
    source = tmp_path / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    source.parent.mkdir(parents=True)
    source.write_bytes(RAW.read_bytes())
    output = tmp_path / "raw-species-v1"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.ops.generate_iuphar_raw_species_candidate",
            "--output",
            str(output),
        ],
        check=True,
    )
    return output / "candidate-profile.json", source


def test_companion_roundtrip_and_determinism(companion_files):
    path, source = companion_files
    limits = Limits(100000, 10000)
    profile_bytes, snapshot_bytes = render_raw_candidate(source, limits=limits)
    assert path.read_bytes() == profile_bytes
    assert (path.parent / "snapshot.json").read_bytes() == snapshot_bytes
    result = load_raw_candidate_companion(
        path,
        hashlib.sha256(profile_bytes).hexdigest(),
        usage="isolated_qualification",
        limits=limits,
    )
    assert result.snapshot_bytes == snapshot_bytes
    assert result.candidate.snapshot.complete is False
    assert result.candidate.snapshot.admission_complete is False
    assert result.candidate.snapshot.accepted_reference is None
    assert len(json.loads(snapshot_bytes)["identity_edges"]) == len(
        result.candidate.snapshot.reference_catalog.identity_edges
    )
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_raw_candidate_companion(
            path,
            hashlib.sha256(profile_bytes).hexdigest(),
            usage="production",
            limits=limits,
        )


@pytest.mark.parametrize(
    "tamper", ["edge", "record", "column", "drop", "source_path", "source_hash", "raw"]
)
def test_companion_rejects_rehashed_tampering(companion_files, tamper):
    path, source = companion_files
    profile = json.loads(path.read_bytes())
    snapshot_path = path.parent / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    if tamper == "edge":
        snapshot["identity_edges"][0]["value"] = "invented"
    elif tamper == "record":
        snapshot["identity_edges"][0]["provenance"]["source_row"] = "999999"
    elif tamper == "column":
        snapshot["identity_edges"][0]["provenance"]["origin_group"] += "-invented"
    elif tamper == "drop":
        snapshot["identity_edges"].pop()
    elif tamper == "source_path":
        profile["source"]["path"] = "../other.csv"
    elif tamper == "source_hash":
        profile["source"]["sha256"] = "0" * 64
    else:
        source.write_bytes(source.read_bytes() + b"\n")
    snapshot_bytes = (
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    snapshot_path.write_bytes(snapshot_bytes)
    profile["snapshot"]["sha256"] = hashlib.sha256(snapshot_bytes).hexdigest()
    profile_bytes = (
        json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    path.write_bytes(profile_bytes)
    with pytest.raises(ValueError):
        load_raw_candidate_companion(
            path,
            hashlib.sha256(profile_bytes).hexdigest(),
            usage="isolated_qualification",
            limits=Limits(100000, 10000),
        )


@pytest.mark.timeout(300)
def test_combined_candidate_row_queries_match_independent_source_shards():
    """Compare indexed matches with a source-derived superset for every row."""
    profile = RAW.parents[4] / "extended-v3/candidate-profile.json"
    raw = RAW.parents[4] / "raw-species-v2/candidate-profile.json"

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    candidate = load_isolated_extended_qualification(
        profile,
        digest(profile),
        usage="isolated_qualification",
        limits=Limits(1_000_000, 10_000),
        raw_profile=raw,
        raw_profile_sha256=digest(raw),
    )
    snapshot = candidate.snapshot
    assert len(snapshot.catalog) > 1
    assert snapshot.reference_catalog is not None
    scan_shards = _reference_scan_shards(snapshot.reference_catalog)

    def keys(value, *, target):
        fields = (
            ("id", (value.target_id,) if value.target_id else ()),
            ("uniprot", value.uniprot_ids),
            ("hgnc", value.hgnc_ids),
            (
                "hgnc_name",
                tuple(
                    approved_symbol_key(item)
                    for item in (*value.hgnc_names, *value.approved_hgnc_symbols)
                ),
            ),
            ("ensembl_gene", value.ensembl_gene_ids),
            ("entrez_gene", value.entrez_gene_ids),
            ("gene_name", tuple(normalize_text(item) for item in value.gene_names)),
            ("gene_id", (value.gene_id,) if value.gene_id else ()),
            ("gene_symbol", (value.gene_symbol,) if value.gene_symbol else ()),
        )
        text = (
            (*value.names, *value.synonyms, *(value.full_names or ()))
            if target
            else (*value.synonyms, *((value.name,) if value.name else ()))
        )
        return {(channel, item) for channel, items in fields for item in items} | {
            ("text", normalize_text(item)) for item in text
        }

    # Coarse CRC shards are derived from source fields, not snapshot.lookup;
    # all species variants of a selected target remain in the scan oracle.
    variants = defaultdict(list)
    groups = defaultdict(set)
    for index, row in enumerate(snapshot.catalog):
        variants[row.target_id].append(index)
        for channel, value in keys(row, target=True):
            groups[channel, _shard(value)].add(row.target_id)

    for index, row in enumerate(snapshot.catalog):
        other = snapshot.catalog[(index + 37) % len(snapshot.catalog)]
        base = MatchQuery(
            target_id=row.target_id,
            uniprot_ids=row.uniprot_ids,
            gene_symbol=row.gene_symbol,
            gene_id=row.gene_id,
            organism=row.species or "9606",
            name=(row.full_names or (None,))[0],
            synonyms=row.synonyms,
            hgnc_ids=row.hgnc_ids,
            hgnc_names=row.hgnc_names,
            ensembl_gene_ids=row.ensembl_gene_ids,
            entrez_gene_ids=row.entrez_gene_ids,
            gene_names=row.gene_names,
            extended_policy=True,
            ec_state="absent",
        )
        for query in (
            base,
            replace(
                base,
                target_id=None,
                uniprot_ids=(*base.uniprot_ids, *other.uniprot_ids),
            ),
        ):
            indexed_query, scan_query = _reference_query_pair(
                query, snapshot, scan_shards
            )
            ids = set().union(
                *(
                    groups[channel, _shard(value)]
                    for channel, value in keys(scan_query, target=False)
                )
            )
            oracle = tuple(
                snapshot.catalog[item]
                for item in sorted(
                    index for target_id in ids for index in variants[target_id]
                )
            )
            subset = _shortlist(indexed_query, snapshot)
            hits = collect_candidates(indexed_query, subset)
            assert hits == collect_candidates(scan_query, oracle)
            assert validate_identity(
                indexed_query,
                _conflict_catalog(subset, snapshot),
                hits,
                snapshot_complete=False,
            ) == resolve_match(scan_query, oracle, snapshot_complete=False)
