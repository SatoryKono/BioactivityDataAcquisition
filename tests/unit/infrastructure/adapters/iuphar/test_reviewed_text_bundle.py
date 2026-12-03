"""Text source-row checks use synthetic reviews, never biological approval."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
    load_reference_bundle,
    load_snapshot_manifest,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
    parse_supplemental_csv,
)
from iuphar_target_class.reference_catalog import Scope
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle, write_fixture_json

pytestmark = pytest.mark.unit

TARGET = "_IUPHAR_target.csv"
FAMILY = "_IUPHAR_family.csv"


def _csv(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


@pytest.fixture
def bundle_fixture(tmp_path):
    root, base = synthetic_snapshot_bundle(tmp_path)
    snapshot = load_snapshot_manifest(root / "snapshot.json", base.snapshot_sha256)
    sources = {
        TARGET: _csv(
            TARGET_HEADER,
            [
                {
                    "target_id": "1",
                    "target_name": "alpha target",
                    "name": "unrelated joined name",
                    "synonyms": r"first alias| padded alias |alpha\|beta|entity &amp; alias",
                    "gene_name": "GENE1",
                },
                {"target_id": "2", "target_name": "other target", "synonyms": "other"},
                {"target_id": "1", "target_name": "alternate name", "synonyms": "else"},
            ],
        ),
        FAMILY: _csv(FAMILY_HEADER, [{"family_id": "1", "family_name": "family"}]),
    }
    refs = {}
    for name, raw in sources.items():
        (root / name).write_bytes(raw)
        refs[name] = {"path": name, "sha256": sha256(raw)}
    review = {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 2,
        "source_sha256": {name: ref["sha256"] for name, ref in refs.items()},
        "limits": {"max_records": 100, "max_candidates": 10},
        "identity_edges": [],
        "memberships": [],
        "family_graph": [],
        "type_assertions": [],
        "coverage": [],
        "ledger": [],
    }
    bundle = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": snapshot.snapshot.snapshot_id,
        "snapshot_manifest_sha256": base.snapshot_sha256,
        "dictionary_version": "synthetic-contract-only",
        "sources": refs,
        "reviewed_inputs": {"path": "review.json", "sha256": ""},
        "family_names": [],
    }
    return root, snapshot, review, bundle


def _edge(bundle, field, value, *, target="1", row="1", source=TARGET):
    return {
        "target_id": target,
        "scope": {
            "namespace": "text",
            "field": field,
            "taxon": None,
            "entity": "target",
            "component": None,
        },
        "value": value,
        "provenance": {
            "source": source,
            "origin_group": "synthetic-test-only",
            "source_row": row,
            "source_hash": bundle["sources"][source]["sha256"],
            "decision_ref": "synthetic-test-only-not-approval",
        },
    }


def _load(fixture):
    root, snapshot, review, bundle = fixture
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "review.json", review
    )
    digest = write_fixture_json(root / "reference.json", bundle)
    return load_reference_bundle(root / "reference.json", digest, snapshot=snapshot)


@pytest.mark.parametrize(
    "field,value",
    [
        ("full_name", "alpha target"),
        ("synonym", "first alias"),
        ("synonym", " padded alias "),
        ("synonym", r"alpha\|beta"),
        ("synonym", "entity &amp; alias"),
    ],
)
def test_text_identity_is_bound_to_exact_source_token(bundle_fixture, field, value):
    _, _, review, bundle = bundle_fixture
    review["identity_edges"] = [_edge(bundle, field, value)]
    reference = _load(bundle_fixture)
    assert len(reference.catalog.identity_edges) == 1
    edge = reference.catalog.identity_edges[0]
    assert (edge.target_id, edge.scope, edge.value) == (
        "1",
        Scope("text", field, None, "target"),
        value,
    )
    result = reference.catalog.search(edge.scope, value)
    assert (result.status, result.candidates, result.coverage_complete) == (
        "unknown",
        ("1",),
        False,
    )
    assert (
        reference.catalog.search(
            Scope("text", field, "9606", "target"), value
        ).candidates
        == ()
    )
    assert (
        reference.catalog.search(
            Scope("text", field, None, "protein"), value
        ).candidates
        == ()
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("full_name", "unrelated joined name"),
        ("full_name", "first alias"),
        ("full_name", "Alpha target"),
        ("synonym", "alpha target"),
        ("synonym", "unrelated joined name"),
        ("synonym", "GENE1"),
        ("synonym", "irst alia"),
        ("synonym", "first alias| padded alias "),
        ("synonym", "padded alias"),
        ("synonym", "alpha|beta"),
        ("synonym", "entity & alias"),
    ],
)
def test_unrelated_or_transformed_text_is_not_source_verified(
    bundle_fixture, field, value
):
    _, _, review, bundle = bundle_fixture
    review["identity_edges"] = [_edge(bundle, field, value)]
    with pytest.raises(ValueError, match="differs from its pinned source row"):
        _load(bundle_fixture)


@pytest.mark.parametrize(
    "namespace,field,value",
    [
        ("text", "name", "alpha target"),
        ("text", "gene_name", "GENE1"),
        ("other", "synonym", "first alias"),
        ("gene", "full_name", "alpha target"),
    ],
)
def test_unsupported_scope_is_not_verified(bundle_fixture, namespace, field, value):
    _, _, review, bundle = bundle_fixture
    edge = _edge(bundle, field, value)
    edge["scope"]["namespace"] = namespace
    review["identity_edges"] = [edge]
    with pytest.raises(ValueError, match="differs from its pinned source row"):
        _load(bundle_fixture)


@pytest.mark.parametrize(
    "field,value", [("full_name", "alpha target"), ("synonym", "first alias")]
)
@pytest.mark.parametrize(
    "change",
    [
        "target",
        "other_target_row",
        "other_same_target_row",
        "missing_row",
        "leading_zero",
        "family_source",
    ],
)
def test_text_identity_requires_the_cited_target_record(
    bundle_fixture, field, value, change
):
    _, _, review, bundle = bundle_fixture
    kwargs = {
        "target": {"target": "2"},
        "other_target_row": {"row": "2"},
        "other_same_target_row": {"row": "3"},
        "missing_row": {"row": "4"},
        "leading_zero": {"row": "01"},
        "family_source": {"source": FAMILY},
    }[change]
    review["identity_edges"] = [_edge(bundle, field, value, **kwargs)]
    with pytest.raises(ValueError, match="source row"):
        _load(bundle_fixture)


@pytest.mark.parametrize("mutation", ["source_bytes", "provenance_hash"])
def test_text_identity_requires_pinned_source_bytes(bundle_fixture, mutation):
    root, _, review, bundle = bundle_fixture
    edge = _edge(bundle, "synonym", "first alias")
    review["identity_edges"] = [edge]
    if mutation == "source_bytes":
        (root / TARGET).write_bytes((root / TARGET).read_bytes() + b"tampered")
    else:
        edge["provenance"]["source_hash"] = "f" * 64
    with pytest.raises(ValueError, match="digest mismatch|unpinned source"):
        _load(bundle_fixture)


@pytest.mark.parametrize("kind", ["coverage_true", "coverage_false", "ledger"])
def test_source_rows_never_verify_coverage_or_ledger(bundle_fixture, kind):
    _, _, review, bundle = bundle_fixture
    edge = _edge(bundle, "synonym", "first alias")
    review["identity_edges"] = [edge]
    if kind.startswith("coverage"):
        review["coverage"] = [
            {
                "scope": edge["scope"],
                "complete": kind == "coverage_true",
                "provenance": edge["provenance"],
            }
        ]
    else:
        review["ledger"] = [
            {
                **edge,
                "decision": "unresolved",
                "reason": "synthetic-only",
            }
        ]
    with pytest.raises(
        ValueError, match="coverage and ledger relations cannot be verified"
    ):
        _load(bundle_fixture)


def test_pinned_real_source_disambiguates_target_name_and_other_name(bundle_fixture):
    root, _, review, bundle = bundle_fixture
    path = (
        Path(__file__).resolve().parents[5]
        / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv"
    )
    raw = path.read_bytes()
    assert (
        sha256(raw)
        == "4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440"
    )
    record = parse_supplemental_csv(raw, TARGET).records[17]
    assert (
        record.fields["target_id"],
        record.fields["target_name"],
        record.fields["name"],
    ) == ("2351", "cathepsin l", "calmodulin")
    assert record.tokens["synonyms"][0] == "cat l "
    (root / TARGET).write_bytes(raw)
    bundle["sources"][TARGET]["sha256"] = sha256(raw)
    review["source_sha256"][TARGET] = sha256(raw)
    review["identity_edges"] = [
        _edge(bundle, "full_name", "cathepsin l", target="2351", row="18"),
        _edge(bundle, "synonym", "cat l ", target="2351", row="18"),
    ]
    reference = _load(bundle_fixture)
    assert {edge.value for edge in reference.catalog.identity_edges} == {
        "cathepsin l",
        "cat l ",
    }
    review["identity_edges"][0]["value"] = "calmodulin"
    with pytest.raises(ValueError, match="differs from its pinned source row"):
        _load(bundle_fixture)
