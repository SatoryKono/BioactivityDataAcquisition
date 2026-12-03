"""Bounded source-backed self-review, not production qualification."""

import csv
import io
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from bioetl.infrastructure.adapters.iuphar._snapshot_extended_review import (
    ReviewedReferenceCatalog,
    parse_extended_reviewed_inputs,
)
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.reference_annotations import (
    ExactScopeProjection,
    ExactScopeReference,
    FamilyName,
    resolve_reference_projection,
)
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
SOURCES = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
ACQUISITION = (
    ROOT
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)
INPUT = ROOT / "configs/reference/iuphar/extended-v1/ex011-three-seeds-reviewed.json"


def _review_sources():
    return {
        **{
            name: (SOURCES / name).read_bytes()
            for name in ("_IUPHAR_family.csv", "_IUPHAR_target.csv")
        },
        "acquisition:targets_csv": ACQUISITION.read_bytes(),
    }


def test_three_seed_memberships_against_raw_sources_and_parser():
    raw = INPUT.read_bytes()
    doc = json.loads(raw)
    sources = _review_sources()
    catalog = parse_extended_reviewed_inputs(raw, sources=sources)
    assert isinstance(catalog, ReviewedReferenceCatalog)
    expected = {
        "1797": ("EGFR", "0320"),
        "2351": ("CTSL", "0728"),
        "2435": ("ACAT1", "0104"),
    }
    assert len(catalog.memberships) == len(catalog.family_definitions) == 3
    assert len(catalog.identity_edges) == 3 and not catalog.type_assertions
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


def test_three_seed_ensembl_identities_against_pinned_human_source():
    raw = INPUT.read_bytes()
    sources = _review_sources()
    catalog = parse_extended_reviewed_inputs(raw, sources=sources)
    stream = io.StringIO(sources["acquisition:targets_csv"].decode(), newline="")
    assert next(csv.reader(stream))[0].startswith("# GtoPdb Version: 2026.3.1")
    rows = list(csv.DictReader(stream))
    expected = {
        "1797": ("EGFR", "ENSG00000146648", "1019"),
        "2351": ("CTSL", "ENSG00000135047", "1218"),
        "2435": ("ACAT1", "ENSG00000075239", "1676"),
    }
    scope = Scope("ensembl", "gene_id", "9606", "target")
    for edge in catalog.identity_edges:
        symbol, gene_id, ordinal = expected[edge.target_id]
        assert edge.scope == scope and edge.value == gene_id
        assert edge.provenance.source_row == ordinal
        row = rows[int(ordinal) - 1]
        assert (row["Target id"], row["HGNC symbol"], row["Human Ensembl Gene"]) == (
            edge.target_id,
            symbol,
            gene_id,
        )
        assert not row["Subunit id"] and not row["Subunit name"]
        occurrences = [
            item for item in rows if gene_id in item["Human Ensembl Gene"].split("|")
        ]
        assert len(occurrences) == 1 and occurrences[0]["Target id"] == edge.target_id
        assert catalog.search(scope, gene_id, stable_id=True).candidates == (
            edge.target_id,
        )
        assert catalog.search(scope, gene_id, stable_id=True).status == "matched"
        assert catalog.search(scope, gene_id).status == "unknown"
    corrupted = dict(sources)
    corrupted["acquisition:targets_csv"] += b"tampered"
    with pytest.raises(ValueError, match="digest mismatch"):
        parse_extended_reviewed_inputs(raw, sources=corrupted)


def test_three_seed_identities_execute_in_source_bound_candidate(tmp_path):
    release = ROOT / "configs/reference/iuphar/2026.3.1"
    base = json.loads((release / "snapshot.json").read_bytes())
    acquisition = base["acquisition"]
    coverage = base["coverage"]
    evidence = load_source_evidence(
        release / acquisition["path"],
        acquisition["sha256"],
        release / coverage["path"],
        coverage["sha256"],
    )
    policy = json.loads((INPUT.parent / "admission-policy.json").read_bytes())
    policy["status"] = "APPROVED"
    policy["reviewer"] = (
        "owner decision p.302: https://github.com/SatoryKono/"
        "BioactivityDataAcquisition/issues/13518#issuecomment-7345174774"
    )
    sources = _review_sources()
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=INPUT.read_bytes(),
        admission_policy=canonical_json_bytes(policy),
        supplemental_csvs={
            name: sources[name] for name in ("_IUPHAR_family.csv", "_IUPHAR_target.csv")
        },
    )
    output = tmp_path / "source-bound-candidate"
    publish_extended_snapshot_bundle(bundle, output)
    candidate = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    reference = candidate.to_exact_scope_reference()
    with pytest.raises(ValueError):
        load_profile(output / "profile.json", bundle.profile_sha256)
    snapshot = candidate.snapshot
    provenance = RunProvenance(
        snapshot.snapshot_id,
        "bioetl-iuphar-input-v1",
        "local-rules-2026.11.23",
        "3.3.0",
        candidate.base.retrieved_at,
        candidate.base.retrieved_at,
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    seeds = {
        "EGFR": ("ENSG00000146648", "1797"),
        "CTSL": ("ENSG00000135047", "2351"),
        "ACAT1": ("ENSG00000075239", "2435"),
    }
    rows = (
        *(
            RawTargetRow(name, {"ensembl_gene": gene, "organism": "9606"}, "protein")
            for name, (gene, _) in seeds.items()
        ),
        RawTargetRow(
            "wrong_taxon",
            {"ensembl_gene": seeds["EGFR"][0], "organism": "10090"},
            "protein",
        ),
        RawTargetRow(
            "unknown_id",
            {"ensembl_gene": "ENSG99999999999", "organism": "9606"},
            "protein",
        ),
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="ex011-source-bound-seeds",
        extended_reference=reference,
        require_extended_reference=True,
    )
    for row in batch.rows:
        if row.result.input_row_id in {"wrong_taxon", "unknown_id"}:
            assert row.result.match_status == "source_unavailable"
            assert row.result.matched_target_id is None
            continue
        assert (row.result.match_status, row.result.matched_target_id) == (
            "matched",
            seeds[row.result.input_row_id][1],
        )
        assert row.result.iuphar_family_id is None
        assert row.result.iuphar_type_name is None
    assert all(
        not target.ensembl_gene_ids
        for target in candidate.base.snapshot.catalog
        if target.target_id in {item[1] for item in seeds.values()}
    )


@pytest.mark.parametrize("target_id", ["1797", "2351", "2435"])
def test_unscoped_seed_does_not_imply_human_or_unknown_taxon_projection(target_id):
    raw = INPUT.read_bytes()
    sources = _review_sources()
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
