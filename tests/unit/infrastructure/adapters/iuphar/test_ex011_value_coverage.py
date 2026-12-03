"""Value completeness is source-closed and never an admission decision."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
)
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import (
    synthetic_export_row,
    synthetic_snapshot_sources,
    write_fixture_json,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
RELEASE = ROOT / "configs/reference/iuphar/2026.3.1"
SOURCE = "acquisition:targets_csv"
SCOPE = {
    "namespace": "hgnc",
    "field": "name",
    "taxon": "9606",
    "entity": "target",
    "component": None,
}


def _source_rows(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=TARGET_HEADER, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in TARGET_HEADER})
    return stream.getvalue().encode()


def _case(tmp_path, *, symbols=("EGFR", "CTSL"), included=None):
    rows = []
    supplements = []
    for number, symbol in enumerate(symbols, 1):
        row = synthetic_export_row(target_id=str(number))
        row["HGNC symbol"] = symbol
        row["HGNC id"] = str(100 + number)
        if number > 1:
            row["Human SwissProt"] = f"Q{number:05d}"
            row["Human Entrez Gene"] = str(number * 10)
        rows.append(row)
        supplements.append(
            {
                "target_id": str(number),
                "HGNC_NAME": symbol,
                "HGNC_ID": str(100 + number),
                "gene_name": symbol,
            }
        )
    paths = synthetic_snapshot_sources(
        tmp_path / "source", rows=rows, included=included
    )
    evidence = load_source_evidence(*paths)
    supplemental = {
        "_IUPHAR_target.csv": _source_rows(supplements),
        "_IUPHAR_family.csv": (",".join(FAMILY_HEADER) + "\n").encode(),
    }
    sources = {**supplemental, SOURCE: evidence.raw_artifacts["targets_csv"]}
    provenance = {
        "source": SOURCE,
        "origin_group": "synthetic",
        "source_row": "1",
        "source_hash": sha256(sources[SOURCE]),
        "decision_ref": "synthetic-only",
    }
    review = {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 4,
        "source_sha256": {name: sha256(raw) for name, raw in sources.items()},
        "limits": {"max_records": 20, "max_candidates": 5},
        "identity_edges": [
            {
                "target_id": str(i),
                "scope": dict(SCOPE),
                "value": symbol,
                "provenance": {**provenance, "source_row": str(i)},
            }
            for i, symbol in enumerate(symbols, 1)
        ],
        "memberships": [],
        "family_graph": [],
        "type_assertions": [],
        "coverage": [
            {
                "scope": dict(SCOPE),
                "complete": True,
                "covered_values": list(dict.fromkeys(symbols)),
                "provenance": provenance,
            }
        ],
        "ledger": [],
        "family_definitions": [],
        "type_pairs": [],
    }
    policy = {
        "schema": "bioetl_iuphar_admission_policy",
        "schema_version": 1,
        "status": "APPROVED",
        "reviewer": "synthetic fixture only",
        "limits": review["limits"],
        "methods": [
            {
                "name": "fixture",
                "scopes": ["test"],
                "max_error": 0.1,
                "confidence": 0.95,
                "min_support": 1,
                "statistical_method": "synthetic",
            }
        ],
    }
    return evidence, sources, supplemental, review, policy


def _parse(evidence, sources, review):
    return parse_extended_reviewed_inputs(
        canonical_json_bytes(review), sources=sources, source_evidence=evidence
    )


def test_many_source_closed_values_share_one_candidate_without_raising_limits(tmp_path):
    # Synthetic identifiers and provenance exercise the contract only; they are
    # not independently reviewed biological labels or admission evidence.
    symbols = tuple(f"GENE{i:04d}" for i in range(1, 1002))
    evidence, sources, supplemental, review, policy = _case(
        tmp_path, symbols=(*symbols, symbols[0])
    )
    review["limits"]["max_records"] = 100
    review["coverage"] = [
        {
            "scope": dict(SCOPE),
            "complete": True,
            "covered_values": [symbol],
            "provenance": dict(review["identity_edges"][i]["provenance"]),
        }
        for i, symbol in enumerate(symbols)
    ]
    reference = _parse(evidence, sources, review)
    scope = Scope(**SCOPE)
    for number, symbol in enumerate(symbols[1:], 2):
        result = reference.search(scope, symbol.lower())
        assert (result.status, result.candidates, result.coverage_complete) == (
            "matched",
            (str(number),),
            True,
        )
    collision = reference.search(scope, symbols[0])
    assert (collision.status, collision.candidates) == ("ambiguous", ("1", "1002"))
    for symbol in (symbols[0], symbols[500], symbols[-1], "NOTREVIEWED"):
        assert reference.search(scope, symbol) == reference.search(
            scope, symbol, indexed=False
        )
    assert reference.search(scope, "NOTREVIEWED").status == "unknown"
    assert not reference.search(scope, "NOTREVIEWED").coverage_complete

    # The same values may be carried in one claim without imposing a per-lookup
    # policy limit on the size of that claim's list.
    review["coverage"] = [{**review["coverage"][0], "covered_values": list(symbols)}]
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=canonical_json_bytes(review),
        admission_policy=canonical_json_bytes(policy),
        supplemental_csvs=supplemental,
    )
    output = tmp_path / "large-candidate"
    publish_extended_snapshot_bundle(bundle, output)
    candidate = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    assert candidate.reference_catalog.search(scope, symbols[-1]).candidates == (
        "1001",
    )
    assert json.loads(bundle.files["profile.json"])["acceptance"] is None
    snapshot = candidate.snapshot
    provenance = RunProvenance(
        snapshot.snapshot_id,
        *EXTENDED_PROFILE_VERSIONS[:3],
        candidate.base.retrieved_at,
        candidate.base.retrieved_at,
        matching_policy_version=EXTENDED_PROFILE_VERSIONS[3],
    )
    rows = (
        *tuple(
            RawTargetRow(
                f"case-{number:04d}",
                {"hgnc_name": symbol, "organism": "9606"},
                "protein",
            )
            for number, symbol in enumerate(symbols[1:302], 2)
        ),
        RawTargetRow(
            "unknown", {"hgnc_name": "NOTREVIEWED", "organism": "9606"}, "protein"
        ),
        RawTargetRow(
            "collision", {"hgnc_name": symbols[0], "organism": "9606"}, "protein"
        ),
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="synthetic-large-value-coverage",
        extended_reference=candidate.to_exact_scope_reference(),
    )
    results = {row.result.input_row_id: row.result for row in batch.rows}
    for number in range(2, 303):
        result = results[f"case-{number:04d}"]
        assert (result.match_status, result.matched_target_id) == (
            "matched",
            str(number),
        )
    assert results["unknown"].matched_target_id is None
    assert results["collision"].matched_target_id is None

    review["identity_edges"].pop()
    with pytest.raises(ValueError, match="omits or invents"):
        _parse(evidence, sources, review)


def test_per_lookup_edge_limit_is_not_a_global_catalog_limit(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path, symbols=("EGFR",))
    review["limits"]["max_records"] = 2
    edge = review["identity_edges"][0]
    review["identity_edges"].append(
        {**edge, "provenance": {**edge["provenance"], "decision_ref": "2"}}
    )
    assert _parse(evidence, sources, review).search(Scope(**SCOPE), "EGFR").status == (
        "matched"
    )
    review["identity_edges"].append(
        {**edge, "provenance": {**edge["provenance"], "decision_ref": "3"}}
    )
    # One official and one supplemental record fit the source limit, but the
    # three distinct reviewed edges exceed the exact lookup's own limit.
    with pytest.raises(ValueError, match="resource_limit"):
        _parse(evidence, sources, review)


def test_per_lookup_combined_source_record_limit_is_enforced(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path, symbols=("EGFR",))
    review["limits"]["max_records"] = 2
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records.append(dict(records[0]))
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    with pytest.raises(ValueError, match="HGNC source records resource_limit"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize("field", ["coverage", "identity_edges", "covered_values"])
def test_absolute_review_bounds_reject_excess_before_source_processing(field):
    from bioetl.infrastructure.adapters.iuphar._snapshot_value_coverage import (
        _MAX_CLAIMS,
        validate_value_coverage_bounds,
    )

    sources = {"_IUPHAR_target.csv": b"", "_IUPHAR_family.csv": b"", SOURCE: b""}
    review = {
        "limits": {"max_records": 100},
        **{
            key: []
            for key in (
                "coverage",
                "identity_edges",
                "memberships",
                "family_graph",
                "type_assertions",
                "ledger",
                "family_definitions",
                "type_pairs",
            )
        },
    }
    if field == "covered_values":
        review["coverage"] = [{"covered_values": ["EGFR"] * (_MAX_CLAIMS + 1)}]
    else:
        review[field] = [{}] * (_MAX_CLAIMS + 1)
    with pytest.raises(ValueError, match="resource_limit"):
        validate_value_coverage_bounds(review, sources)


def test_source_line_limit_precedes_csv_parsing():
    from bioetl.infrastructure.adapters.iuphar._snapshot_value_coverage import (
        _MAX_SOURCE_LINES,
        validate_value_coverage_bounds,
    )

    review = {
        "limits": {"max_records": 100},
        **{
            key: []
            for key in (
                "coverage",
                "identity_edges",
                "memberships",
                "family_graph",
                "type_assertions",
                "ledger",
                "family_definitions",
                "type_pairs",
            )
        },
    }
    sources = {
        "_IUPHAR_target.csv": b"\r\n" * (_MAX_SOURCE_LINES - 3),
        "_IUPHAR_family.csv": b"",
        SOURCE: b"",
    }
    validate_value_coverage_bounds(review, sources)  # CRLF is one line break.
    sources["_IUPHAR_target.csv"] += b"\r\n"
    with pytest.raises(ValueError, match="source resource_limit"):
        validate_value_coverage_bounds(review, sources)


def test_family_dictionary_retains_global_policy_limit(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path, symbols=("EGFR",))
    review["limits"]["max_records"] = 2
    review["family_definitions"] = [{}] * 3
    with pytest.raises(ValueError, match="reviewed facts resource_limit"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize("separator", ["|", "&#124;"])
def test_repeated_source_separators_exhaust_work_before_token_expansion(
    monkeypatch, separator
):
    from bioetl.infrastructure.adapters.iuphar import _snapshot_value_coverage as value

    monkeypatch.setattr(value, "_MAX_SCAN_WORK", 1000)
    with pytest.raises(ValueError, match="source scan resource_limit"):
        value._symbols(separator * 2000, value._ScanBudget())
    with pytest.raises(ValueError, match="source scan resource_limit"):
        value._hgnc_ids(separator * 2000, value._ScanBudget())


@pytest.mark.parametrize("source_kind", ["official", "supplemental"])
def test_shared_anchor_fanout_is_bounded_during_expansion(monkeypatch, source_kind):
    from bioetl.infrastructure.adapters.iuphar import _snapshot_value_coverage as value
    from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
        parse_supplemental_csv,
    )

    monkeypatch.setattr(value, "_MAX_SCAN_WORK", 2000)
    official = [
        {
            "HGNC symbol": f"GENE{i}",
            "HGNC id": str(i),
            "Human SwissProt": "SHARED",
        }
        for i in range(1, 61)
    ]
    occurrences = {row["HGNC symbol"]: [row] for row in official}
    if source_kind == "official":
        with pytest.raises(ValueError, match="source scan resource_limit"):
            value._expand_official_occurrences(
                official, occurrences, max_records=100, budget=value._ScanBudget()
            )
        assert sum(map(len, occurrences.values())) < len(official) ** 2
    else:
        symbols = set(occurrences)
        records = parse_supplemental_csv(
            _source_rows(
                [
                    {"HGNC_NAME": symbol, "gene_name": symbol, "swissprot": "SHARED"}
                    for symbol in sorted(symbols)
                ]
            ),
            "_IUPHAR_target.csv",
        ).records
        anchors = {("swissprot", "SHARED"): symbols}
        assert len(
            value._supplemental_occurrences(
                records[:1], symbols, {}, anchors, occurrences, 100, value._ScanBudget()
            )
        ) == len(symbols)
        with pytest.raises(ValueError, match="source scan resource_limit"):
            value._supplemental_occurrences(
                records, symbols, {}, anchors, occurrences, 100, value._ScanBudget()
            )


def test_non_hgnc_candidate_rescans_count_raw_duplicate_assertions(
    tmp_path, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import _snapshot_value_coverage as value

    evidence, sources, _, review, _ = _case(tmp_path)
    non_hgnc = {
        "target_id": "1",
        "scope": {
            "namespace": "ensembl",
            "field": "gene_id",
            "taxon": "9606",
            "entity": "target",
            "component": None,
        },
        "value": "ENSG00000000001",
        "provenance": dict(review["identity_edges"][0]["provenance"]),
    }
    review["identity_edges"].extend([non_hgnc] * 12)
    monkeypatch.setattr(value, "_MAX_SCAN_WORK", 100)

    def unexpected_projection(_evidence):
        pytest.fail("unbounded downstream rescans must fail before projection")

    monkeypatch.setattr(value, "project_official_export", unexpected_projection)
    with pytest.raises(ValueError, match="source scan resource_limit"):
        _parse(evidence, sources, review)


def test_indexed_scan_handles_many_unrelated_supplemental_rows(tmp_path):
    symbols = tuple(f"GENE{i:04d}" for i in range(1, 312))
    evidence, sources, _, review, _ = _case(tmp_path, symbols=symbols)
    review["limits"]["max_records"] = 100
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    # These unclaimed synthetic records cannot establish any new completeness.
    records.extend(
        {"HGNC_NAME": "UNREVIEWED", "gene_name": "UNREVIEWED"} for _ in range(24_000)
    )
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    catalog = _parse(evidence, sources, review)
    assert catalog.search(Scope(**SCOPE), symbols[-1]).candidates == ("311",)
    assert catalog.search(Scope(**SCOPE), "UNREVIEWED").status == "unknown"


def test_closed_fixture_roundtrips_and_unknown_does_not_become_no_hit(tmp_path):
    evidence, sources, supplemental, review, policy = _case(tmp_path)
    reference = _parse(evidence, sources, review)
    scope = Scope(**SCOPE)
    for symbol, target in (("EGFR", "1"), ("CTSL", "2")):
        result = reference.search(scope, symbol.lower())
        assert result == reference.search(scope, symbol.lower(), indexed=False)
        assert (result.status, result.candidates, result.coverage_complete) == (
            "matched",
            (target,),
            True,
        )
    assert reference.search(scope, "CALM1").status == "unknown"
    assert not reference.search(scope, "CALM1").coverage_complete
    assert (
        reference.search(Scope("hgnc", "name", "10090", "target"), "EGFR").status
        == "unknown"
    )
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=canonical_json_bytes(review),
        admission_policy=canonical_json_bytes(policy),
        supplemental_csvs=supplemental,
    )
    output = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, output)
    candidate = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    assert candidate.reference_catalog.search(scope, "EGFR").status == "matched"
    assert json.loads(bundle.files["profile.json"])["acceptance"] is None
    snapshot = candidate.snapshot
    provenance = RunProvenance(
        snapshot.snapshot_id,
        *EXTENDED_PROFILE_VERSIONS[:3],
        candidate.base.retrieved_at,
        candidate.base.retrieved_at,
        matching_policy_version=EXTENDED_PROFILE_VERSIONS[3],
    )
    rows = tuple(
        RawTargetRow(name, {"hgnc_name": value, "organism": taxon}, "protein")
        for name, value, taxon in (
            ("covered", "EGFR", "9606"),
            ("unknown", "CALM1", "9606"),
            ("mixed", "EGFR|CALM1", "9606"),
            ("wrong-species", "EGFR", "10090"),
        )
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="synthetic-per-value-coverage",
        extended_reference=candidate.to_exact_scope_reference(),
    )
    results = {row.result.input_row_id: row.result for row in batch.rows}
    assert (results["covered"].match_status, results["covered"].matched_target_id) == (
        "matched",
        "1",
    )
    for name in ("unknown", "mixed", "wrong-species"):
        assert results[name].matched_target_id is None

    # The profile path must execute the same bounded reference as the candidate;
    # this unaccepted synthetic profile must still fail production admission.
    reference_hash = write_fixture_json(
        output / "reference.json",
        {
            "artifact": "bioetl_iuphar_exact_scope_reference",
            "schema_version": 2,
            "snapshot_id": candidate.base.snapshot.snapshot_id,
            "snapshot_manifest_sha256": candidate.base.snapshot_manifest_sha256,
            "candidate": {"path": "profile.json", "sha256": bundle.profile_sha256},
        },
    )
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    profile_hash = write_fixture_json(
        output / "v33-profile.json",
        {
            "artifact": "bioetl_iuphar_profile",
            "schema_version": 3,
            "snapshot": {
                "path": "base-snapshot.json",
                "sha256": candidate.base.snapshot_manifest_sha256,
            },
            "reference_bundle": {"path": "reference.json", "sha256": reference_hash},
            "acceptance": None,
            **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
        },
    )
    with pytest.raises(ValueError, match="requires executed"):
        load_profile(output / "v33-profile.json", profile_hash)
    profile = load_profile(
        output / "v33-profile.json", profile_hash, require_acceptance=False
    )
    profile_batch = classify_batch(
        rows,
        snapshot=profile.snapshot.snapshot,
        provenance=provenance,
        run_id="synthetic-per-value-coverage",
        extended_reference=profile.extended_reference,
    )
    assert [row.result for row in profile_batch.rows] == [
        row.result for row in batch.rows
    ]
    (output / "reviewed-inputs.json").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        load_extended_candidate(output / "profile.json", bundle.profile_sha256)


@pytest.mark.parametrize(
    "tamper",
    [
        "missing_edge",
        "wrong_target",
        "wrong_scope",
        "wrong_edge_taxon",
        "unknown",
        "duplicate",
        "global",
        "unverified_ledger",
        "wrong_provenance",
        "limit",
    ],
)
def test_rejects_tampered_value_claims(tmp_path, tamper):
    evidence, sources, _, review, _ = _case(tmp_path)
    claim = review["coverage"][0]
    if tamper == "missing_edge":
        review["identity_edges"].pop()
    elif tamper == "wrong_target":
        review["identity_edges"][0]["target_id"] = "999"
    elif tamper == "wrong_scope":
        claim["scope"]["taxon"] = "10090"
    elif tamper == "wrong_edge_taxon":
        review["identity_edges"][0]["scope"]["taxon"] = "10090"
    elif tamper == "unknown":
        claim["covered_values"].append("CALM1")
    elif tamper == "duplicate":
        claim["covered_values"].append("egfr")
    elif tamper == "global":
        claim["covered_values"] = None
    elif tamper == "unverified_ledger":
        review["ledger"] = [
            {
                "scope": dict(SCOPE),
                "value": "EGFR",
                "target_id": "3",
                "decision": "rejected_with_proof",
                "reason": "unsupported",
                "provenance": claim["provenance"],
            }
        ]
    elif tamper == "wrong_provenance":
        review["identity_edges"][0]["provenance"]["source_row"] = "2"
    else:
        review["limits"]["max_records"] = 1
    with pytest.raises(ValueError):
        _parse(evidence, sources, review)


def test_requires_evidence_and_exact_source_pins(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path)
    with pytest.raises(ValueError, match="requires verified acquisition"):
        parse_extended_reviewed_inputs(canonical_json_bytes(review), sources=sources)
    with pytest.raises(ValueError, match="digest mismatch"):
        _parse(evidence, {**sources, "_IUPHAR_target.csv": b"changed"}, review)


def test_mutated_source_evidence_scope_is_not_accepted(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path, included=("1",))
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["identity_edges"].pop()
    mutated = replace(
        evidence,
        scope={
            **evidence.scope,
            "included_target_ids": ["1", "2"],
            "excluded_targets": [],
            "expected_variant_count": 2,
        },
    )
    with pytest.raises(ValueError, match="evidence scope"):
        _parse(mutated, sources, review)


def test_oversized_review_is_rejected_before_json_decoding(monkeypatch):
    from bioetl.infrastructure.adapters.iuphar import (
        _snapshot_extended_review as parser,
    )
    from bioetl.infrastructure.adapters.iuphar import snapshot_candidate_review

    def unexpected_decode(_raw):
        pytest.fail("oversized review must not reach JSON decoding")

    monkeypatch.setattr(parser, "_MAX_REVIEW_BYTES", 32)
    monkeypatch.setattr(parser, "object_document", unexpected_decode)
    monkeypatch.setattr(snapshot_candidate_review, "object_document", unexpected_decode)
    oversized = b" " * 33
    with pytest.raises(ValueError, match="resource_limit"):
        parser.parse_extended_reviewed_inputs(oversized, sources={})
    with pytest.raises(ValueError, match="resource_limit"):
        snapshot_candidate_review.candidate_review_sources(oversized, {}, {})
    with pytest.raises(ValueError, match="resource_limit"):
        snapshot_candidate_review.validate_candidate_review(oversized, b"{}", {})


@pytest.mark.parametrize("version", [2, 3])
def test_legacy_global_coverage_remains_explicit_and_unchanged(tmp_path, version):
    _, sources, _, review, _ = _case(tmp_path)
    review["schema_version"] = version
    if version == 2:
        review.pop("family_definitions")
        review.pop("type_pairs")
    with pytest.raises(ValueError, match="fields"):
        parse_extended_reviewed_inputs(canonical_json_bytes(review), sources=sources)
    review["coverage"][0].pop("covered_values")
    catalog = parse_extended_reviewed_inputs(
        canonical_json_bytes(review), sources=sources
    )
    assert catalog.search(Scope(**SCOPE), "UNKNOWN").status == "no_hit"


def test_candidate_rechecks_non_hgnc_facts_at_compile(tmp_path):
    evidence, sources, supplemental, review, policy = _case(tmp_path)
    review["identity_edges"].append(
        {
            "target_id": "1",
            "scope": {
                "namespace": "ensembl",
                "field": "gene_id",
                "taxon": "9606",
                "entity": "target",
                "component": None,
            },
            "value": "ENSG00000000001",
            "provenance": dict(review["identity_edges"][0]["provenance"]),
        }
    )
    # Parsing establishes the HGNC claim, not other reviewed assertions.
    assert (
        _parse(evidence, sources, review).search(Scope(**SCOPE), "EGFR").status
        == "matched"
    )
    with pytest.raises(ValueError, match="identity_edges differs"):
        compile_extended_snapshot_bundle(
            evidence,
            reviewed_inputs=canonical_json_bytes(review),
            admission_policy=canonical_json_bytes(policy),
            supplemental_csvs=supplemental,
        )


@pytest.mark.parametrize("target", ["999", "2"])
def test_repinned_supplemental_collision_is_not_ignored(tmp_path, target):
    evidence, sources, _, review, _ = _case(tmp_path)
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records.append(
        {
            "target_id": target,
            "HGNC_NAME": "EGFR",
            "HGNC_ID": "101",
            "gene_name": "EGFR",
        }
    )
    source = _source_rows(records)
    sources["_IUPHAR_target.csv"] = source
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(source)
    with pytest.raises(ValueError, match="supplemental HGNC alternative"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize(
    "matching_field", ["gene_name", "HGNC_ID", "prefixed_id", "encoded_id"]
)
def test_conflicting_supplemental_fields_cannot_hide_alternative(
    tmp_path, matching_field
):
    evidence, sources, _, review, _ = _case(tmp_path)
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["identity_edges"].pop()
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records.append(
        {
            "target_id": "2",
            "HGNC_NAME": "CTSL",
            "HGNC_ID": {
                "gene_name": "102",
                "HGNC_ID": "101",
                "prefixed_id": "HGNC:101",
                "encoded_id": "HGNC:&#32;00101",
            }[matching_field],
            "gene_name": "EGFR" if matching_field == "gene_name" else "CTSL",
        }
    )
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    with pytest.raises(ValueError, match="supplemental HGNC alternative"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize(
    ("field", "conflicting_value"),
    [
        ("swissprot", "Q99999"),
        ("entrez_gene", "30"),
        ("ensembl_gene", "ENSMUSG00000000001"),
    ],
)
def test_supplemental_foreign_or_unverified_identity_fails_closed(
    tmp_path, field, conflicting_value
):
    evidence, sources, _, review, _ = _case(tmp_path)
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records[0][field] = conflicting_value
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    with pytest.raises(ValueError, match="supplemental HGNC alternative"):
        _parse(evidence, sources, review)


def test_supplemental_human_identity_matches_pinned_official_anchor(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path)
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records[0].update(swissprot="P12345", entrez_gene="10")
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    assert _parse(evidence, sources, review).search(Scope(**SCOPE), "EGFR").status == (
        "matched"
    )


def test_shared_human_anchor_cannot_hide_supplemental_alternative(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path)
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["identity_edges"].pop()
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records[1]["swissprot"] = "P12345"
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    with pytest.raises(ValueError, match="supplemental HGNC alternative"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize("shared", ["hgnc_id", "swissprot", "entrez_gene"])
def test_official_anchor_collision_is_not_hidden_by_another_symbol(tmp_path, shared):
    _, sources, _, review, _ = _case(tmp_path)
    rows = []
    for number, symbol in enumerate(("EGFR", "CTSL"), 1):
        row = synthetic_export_row(target_id=str(number))
        row["HGNC symbol"] = symbol
        row["HGNC id"] = "101" if shared == "hgnc_id" else str(100 + number)
        if number > 1:
            if shared != "swissprot":
                row["Human SwissProt"] = f"Q{number:05d}"
            if shared != "entrez_gene":
                row["Human Entrez Gene"] = str(number * 10)
        rows.append(row)
    paths = synthetic_snapshot_sources(tmp_path / "id-collision", rows=rows)
    evidence = load_source_evidence(*paths)
    sources[SOURCE] = evidence.raw_artifacts["targets_csv"]
    digest = sha256(sources[SOURCE])
    review["source_sha256"][SOURCE] = digest
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["coverage"][0]["provenance"]["source_hash"] = digest
    review["identity_edges"].pop()
    review["identity_edges"][0]["provenance"]["source_hash"] = digest
    with pytest.raises(ValueError, match="omits or invents"):
        _parse(evidence, sources, review)


def test_excluded_subunit_target_cannot_hide_a_claimed_alternative(tmp_path):
    _, sources, _, review, _ = _case(tmp_path)
    rows = []
    for number, symbol in enumerate(("EGFR", "CTSL"), 1):
        row = synthetic_export_row(target_id=str(number))
        row["HGNC symbol"] = symbol
        row["HGNC id"] = str(100 + number)
        rows.append(row)
    rows[1]["Subunit id"] = "1"
    rows[1]["Subunit name"] = "EGFR"
    paths = synthetic_snapshot_sources(
        tmp_path / "excluded-complex", rows=rows, included=("1",)
    )
    evidence = load_source_evidence(*paths)
    sources[SOURCE] = evidence.raw_artifacts["targets_csv"]
    digest = sha256(sources[SOURCE])
    review["source_sha256"][SOURCE] = digest
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["coverage"][0]["provenance"]["source_hash"] = digest
    review["identity_edges"].pop()
    review["identity_edges"][0]["provenance"]["source_hash"] = digest
    with pytest.raises(ValueError, match="subunit uncertainty"):
        _parse(evidence, sources, review)


def test_supplemental_subunit_uncertainty_is_not_discarded(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path)
    review["coverage"][0]["covered_values"] = ["EGFR"]
    review["identity_edges"].pop()
    records = list(csv.DictReader(io.StringIO(sources["_IUPHAR_target.csv"].decode())))
    records[1]["subunit_id"] = "1"
    sources["_IUPHAR_target.csv"] = _source_rows(records)
    review["source_sha256"]["_IUPHAR_target.csv"] = sha256(
        sources["_IUPHAR_target.csv"]
    )
    with pytest.raises(ValueError, match="subunit uncertainty"):
        _parse(evidence, sources, review)


def test_all_colliding_targets_are_required_and_ambiguous(tmp_path):
    evidence, sources, _, review, _ = _case(tmp_path, symbols=("EGFR", "EGFR"))
    reference = _parse(evidence, sources, review)
    result = reference.search(Scope(**SCOPE), "EGFR")
    assert (result.status, result.candidates) == ("ambiguous", ("1", "2"))
    review["limits"]["max_candidates"] = 1
    with pytest.raises(ValueError, match="resource_limit"):
        _parse(evidence, sources, review)
    review["limits"]["max_candidates"] = 5
    review["identity_edges"].pop()
    with pytest.raises(ValueError, match="omits or invents"):
        _parse(evidence, sources, review)


def test_excluded_colliding_target_is_not_silently_discarded(tmp_path):
    evidence, sources, _, review, _ = _case(
        tmp_path, symbols=("EGFR", "EGFR"), included=("1",)
    )
    with pytest.raises(ValueError, match="excluded"):
        _parse(evidence, sources, review)


def test_excluded_target_without_hgnc_does_not_prove_absence(tmp_path):
    evidence, sources, _, review, _ = _case(
        tmp_path, symbols=("EGFR", ""), included=("1",)
    )
    review["identity_edges"].pop()
    review["coverage"][0]["covered_values"] = ["EGFR"]
    with pytest.raises(ValueError, match="HGNC identity; coverage unproven"):
        _parse(evidence, sources, review)


@pytest.mark.parametrize(
    ("symbol", "target", "edge_index"), [("EGFR", "1797", 0), ("CALM1", "2351", 1)]
)
def test_actual_sources_cannot_prove_closed_hgnc_coverage(symbol, target, edge_index):
    base = json.loads((RELEASE / "snapshot.json").read_bytes())
    acquisition, coverage = base["acquisition"], base["coverage"]
    evidence = load_source_evidence(
        RELEASE / acquisition["path"],
        acquisition["sha256"],
        RELEASE / coverage["path"],
        coverage["sha256"],
    )
    sources = {
        name: (RELEASE / "sources/reviewed" / name).read_bytes()
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    sources[SOURCE] = evidence.raw_artifacts["targets_csv"]
    stream = io.StringIO(sources[SOURCE].decode("utf-8-sig"), newline="")
    next(stream)
    rows = list(csv.DictReader(stream))
    missing = {row["Target id"] for row in rows if not row["HGNC symbol"]}
    assert len(missing) == 151 and "428" in missing

    review = json.loads(
        (
            ROOT
            / "configs/reference/iuphar/extended-v1/ex011-eight-seeds-reviewed.json"
        ).read_bytes()
    )
    review["schema_version"] = 4
    origin = dict(review["identity_edges"][edge_index]["provenance"])
    review["identity_edges"].append(
        {
            "target_id": target,
            "scope": dict(SCOPE),
            "value": symbol,
            "provenance": origin,
        }
    )
    review["coverage"] = [
        {
            "scope": dict(SCOPE),
            "complete": True,
            "covered_values": [symbol],
            "provenance": origin,
        }
    ]
    with pytest.raises(ValueError, match="HGNC identity; coverage unproven"):
        _parse(evidence, sources, review)
