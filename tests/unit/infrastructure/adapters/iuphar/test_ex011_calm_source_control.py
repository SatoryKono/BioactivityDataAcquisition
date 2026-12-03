"""EX-011: source observations and family membership are not identity proof.

This is a bounded control for the owner-reviewed seed, not a rejection of CALM
or a claim that no other CALM target exists.
"""

import csv
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_snapshot_manifest
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.reference_annotations import ExactScopeReference, FamilyName
from iuphar_target_class.reference_catalog import Scope

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
RELEASE = ROOT / "configs/reference/iuphar/2026.3.1"
EXTENDED = ROOT / "configs/reference/iuphar/extended-v1"
RAW_SHA256 = "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
SEED_SHA256 = "4798b2a348acf7f98826fe0121c1e9dd5fa4735fde553c80bcb47295d7cd3292"
SNAPSHOT_SHA256 = "2dcfde4b7790845383781b79e540b52ede0abf01def04a53cf952fd2c7bc0f1e"
SOURCE_SHA256 = {
    "_IUPHAR_family.csv": "3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3",
    "_IUPHAR_target.csv": "4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440",
}
CALM_HGNC_IDS = {"CALM1": "1442", "CALM2": "1445", "CALM3": "1449"}


def test_calm_only_does_not_establish_target_2351_identity():
    seed_raw = (EXTENDED / "ex011-three-seeds-reviewed.json").read_bytes()
    assert hashlib.sha256(seed_raw).hexdigest() == SEED_SHA256
    seed = json.loads(seed_raw)
    sources = {
        name: (RELEASE / "sources/reviewed" / name).read_bytes()
        for name in SOURCE_SHA256
    }
    raw = (RELEASE / "sources/acquisition/raw/targets_and_families.csv").read_bytes()
    sources["acquisition:targets_csv"] = raw
    seed_sources = {**SOURCE_SHA256, "acquisition:targets_csv": RAW_SHA256}
    assert seed["source_sha256"] == seed_sources
    assert {name: hashlib.sha256(raw).hexdigest() for name, raw in sources.items()} == (
        seed_sources
    )
    catalog = parse_extended_reviewed_inputs(seed_raw, sources=sources)

    # The supplemental family membership remains unscoped; the separately
    # reviewed CTSL Ensembl identity does not assert identity or rejection for CALM.
    membership = next(
        item
        for item in catalog.memberships
        if item.target_id == "2351"
        and item.provenance.source_hash == SOURCE_SHA256["_IUPHAR_family.csv"]
    )
    assert (membership.family_id, membership.taxon, membership.entity) == (
        "0728",
        None,
        "target",
    )
    assert membership.component is None
    assert membership.provenance.decision_ref == "owner-p312-self-review-ex011-ctsl"
    assert membership.provenance.source_hash == SOURCE_SHA256["_IUPHAR_family.csv"]
    family = parse_supplemental_csv(sources["_IUPHAR_family.csv"], "_IUPHAR_family.csv")
    family_row = family.records[int(membership.provenance.source_row) - 1]
    assert (family_row.fields["family_id"], family_row.fields["family_name"]) == (
        "0728",
        "C1: Papain",
    )
    assert "2351" in family_row.tokens["target_id"]
    assert {edge.target_id for edge in catalog.identity_edges} == {
        "1797",
        "2351",
        "2435",
    }
    assert not catalog.coverage and not catalog.ledger

    # The 18 supplemental CALM/CTSL co-occurrences remain unresolved. Bind each
    # ledger record to its original bytes; do not manufacture rejection entries.
    targets = parse_supplemental_csv(
        sources["_IUPHAR_target.csv"], "_IUPHAR_target.csv"
    )
    calm_rows = {
        row.record_number: row
        for row in targets.records
        if row.fields["target_id"] == "2351"
        and row.fields["HGNC_NAME"] in CALM_HGNC_IDS
    }
    assert len(calm_rows) == 18
    assert {row.fields["HGNC_NAME"] for row in calm_rows.values()} == set(CALM_HGNC_IDS)
    for row in calm_rows.values():
        fields = row.fields
        assert fields["HGNC_ID"] == CALM_HGNC_IDS[fields["HGNC_NAME"]]
        assert (fields["target_name"], fields["gene_name"], fields["name"]) == (
            "cathepsin l",
            "CTSL",
            "calmodulin",
        )
        assert fields["family_id"] == "0728"
    draft = json.loads((EXTENDED / "reviewed-inputs.json").read_bytes())
    assert draft["status"] == "DRAFT"
    assert draft["source_sha256"] == SOURCE_SHA256
    observations = {
        entry["source_row"]: entry
        for entry in draft["ledger"]
        if entry["source"] == "_IUPHAR_target.csv" and "calm_2351" in entry["rules"]
    }
    assert observations.keys() == calm_rows.keys()
    for number, row in calm_rows.items():
        entry = observations[number]
        assert entry["decision"] == "unresolved"
        assert entry["source_sha256"] == targets.sha256
        assert entry["record_sha256"] == row.sha256

    # Verify the raw provider row against its acquisition pin. Its CTSL values
    # support this anchor; the row alone does not exclude other CALM targets.
    acquisition = json.loads(
        (RELEASE / "sources/acquisition/acquisition.json").read_bytes()
    )
    assert acquisition["raw_artifacts"]["targets_csv"]["sha256"] == RAW_SHA256
    assert hashlib.sha256(raw).hexdigest() == RAW_SHA256
    stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
    assert next(csv.reader(stream))[0].startswith("# GtoPdb Version: 2026.3.1")
    provider_rows = [
        row for row in csv.DictReader(stream) if row["Target id"] == "2351"
    ]
    assert len(provider_rows) == 1
    provider = provider_rows[0]
    assert {
        key: provider[key]
        for key in (
            "Target name",
            "HGNC id",
            "HGNC symbol",
            "Human SwissProt",
            "Human Entrez Gene",
        )
    } == {
        "Target name": "cathepsin L",
        "HGNC id": "2537",
        "HGNC symbol": "CTSL",
        "Human SwissProt": "P07711",
        "Human Entrez Gene": "1514",
    }

    # The public loader revalidates the pinned provider snapshot and its
    # projections. Attach only the actual bounded seed.
    profile = json.loads((RELEASE / "profile.json").read_bytes())
    assert profile["snapshot"]["sha256"] == SNAPSHOT_SHA256
    loaded = load_snapshot_manifest(RELEASE / "snapshot.json", SNAPSHOT_SHA256)
    snapshot = replace(loaded.snapshot, reference_catalog=catalog)
    human = next(
        target
        for target in snapshot.catalog
        if (target.target_id, target.species) == ("2351", "9606")
    )
    assert (human.gene_symbol, human.gene_id, human.uniprot_ids, human.hgnc_ids) == (
        provider["HGNC symbol"],
        provider["Human Entrez Gene"],
        (provider["Human SwissProt"],),
        (provider["HGNC id"],),
    )
    reference = ExactScopeReference(
        snapshot.snapshot_id,
        f"ex011-three-seeds@sha256:{SEED_SHA256}",
        catalog,
        tuple(
            FamilyName(item.family_id, item.name, item.provenance)
            for item in catalog.family_definitions
        ),
    )
    provenance = RunProvenance(
        snapshot.snapshot_id,
        "bioetl-iuphar-input-v1",
        "local-rules-2026.11.23",
        "3.3.0",
        loaded.retrieved_at,
        loaded.retrieved_at,
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    scope = Scope("hgnc", "name", "9606", "target")
    for symbol in CALM_HGNC_IDS:
        search = catalog.search(scope, symbol)
        assert search == catalog.search(scope, symbol, indexed=False)
        assert search.status == "unknown" and not search.coverage_complete
        assert "2351" not in search.candidates  # This seed only, not all targets.

    rows = (
        *tuple(
            RawTargetRow(symbol, {"hgnc_name": symbol, "organism": "9606"}, "protein")
            for symbol in CALM_HGNC_IDS
        ),
        RawTargetRow(
            "CTSL-positive",
            {"uniprot": provider["Human SwissProt"], "organism": "9606"},
            "protein",
        ),
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="ex011-calm-source-control",
        extended_reference=reference,
    )
    results = {row.validated.input_row_id: row for row in batch.rows}
    for symbol in CALM_HGNC_IDS:
        row = results[symbol]
        assert row.validated.approved_hgnc_symbols == (symbol,)
        assert row.result.input_validation_status == "valid"
        assert row.result.match_status == "source_unavailable"
        assert row.result.matched_target_id is None
        assert row.result.iuphar_family_id is None
        assert row.result.iuphar_type_name is None
        assert not row.result.accepted_annotation_ids

    # The raw GtoPdb human CTSL UniProt is a positive control.
    positive = results["CTSL-positive"].result
    assert positive.input_validation_status == "valid"
    assert (positive.match_status, positive.matched_target_id) == ("matched", "2351")
    # The raw provider row, not the unscoped supplemental membership, supplies
    # the independently reviewed Human protein family assertion.
    assert (positive.iuphar_family_id, positive.family_scope) == ("728", "9606:protein")
    assert positive.accepted_annotation_ids == (
        "owner-p312-self-review-ex011-ctsl-family",
    )
