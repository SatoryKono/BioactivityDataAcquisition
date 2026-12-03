"""Eight source-bound cases; these do not establish method qualification."""

import csv
import gzip
import io
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_bytes

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
RELEASE = ROOT / "configs/reference/iuphar/2026.3.1"
REVIEW = ROOT / "configs/reference/iuphar/extended-v1"
SOURCE_FIXTURES = ROOT / "tests/fixtures/iuphar/ex011"
SEEDS = {
    "EGFR": (
        "1797",
        "ENSG00000146648",
        "320",
        "Type I RTKs: ErbB (epidermal growth factor) receptor family",
        1019,
    ),
    "CTSL": ("2351", "ENSG00000135047", "728", "C1: Papain", 1218),
    "ACAT1": (
        "2435",
        "ENSG00000075239",
        "104",
        "Lanosterol biosynthesis pathway",
        1676,
    ),
    "HTR2A": ("6", "ENSG00000102468", "1", "5-Hydroxytryptamine receptors", 6),
    "ADRB2": ("29", "ENSG00000169252", "4", "Adrenoceptors", 63),
    "DRD2": ("215", "ENSG00000149295", "20", "Dopamine receptors", 206),
    "ESR1": ("620", "ENSG00000091831", "96", "3A. Estrogen receptors", 448),
    "ACE": (
        "1613",
        "ENSG00000159640",
        "741",
        "M2: Angiotensin-converting enzymes (ACE and ACE2)",
        1836,
    ),
}

# Inputs selected before comparing outputs. These cross-checks do not show that
# ChEMBL, UniProt and GtoPdb are biologically independent or representative.
SEED_CHEMBL_UNIPROT = {
    "EGFR": ("CHEMBL203", "P00533"),
    "CTSL": ("CHEMBL3837", "P07711"),
    "ACAT1": ("CHEMBL2616", "P24752"),
    "HTR2A": ("CHEMBL224", "P28223"),
    "ADRB2": ("CHEMBL210", "P07550"),
    "DRD2": ("CHEMBL217", "P14416"),
    "ESR1": ("CHEMBL206", "P03372"),
    "ACE": ("CHEMBL1808", "P12821"),
}


def test_eight_seed_decisions_match_pinned_source_and_all_alternatives():
    review = json.loads((REVIEW / "ex011-eight-seeds-reviewed.json").read_bytes())
    original = json.loads((REVIEW / "ex011-three-seeds-reviewed.json").read_bytes())
    for kind in ("identity_edges", "memberships", "family_definitions"):
        assert all(item in review[kind] for item in original[kind])
    raw = (RELEASE / "sources/acquisition/raw/targets_and_families.csv").read_bytes()
    assert sha256_bytes(raw) == review["source_sha256"]["acquisition:targets_csv"]
    stream = io.StringIO(raw.decode(), newline="")
    assert next(csv.reader(stream))[0].startswith("# GtoPdb Version: 2026.3.1")
    rows = list(csv.DictReader(stream))
    edges = {item["target_id"]: item for item in review["identity_edges"]}
    memberships = {
        item["target_id"]: item
        for item in review["memberships"]
        if item["provenance"]["source"] == "acquisition:targets_csv"
    }
    definitions = {item["family_id"]: item for item in review["family_definitions"]}
    assert len(edges) == len(memberships) == len(SEEDS)
    assert len(definitions) == len(SEEDS) + 3
    metadata = json.loads((SOURCE_FIXTURES / "source-metadata.json").read_bytes())
    sources = {}
    for name, source in metadata["sources"].items():
        source_bytes = gzip.decompress((SOURCE_FIXTURES / name).read_bytes())
        assert sha256_bytes(source_bytes) == source["response_sha256"]
        sources[name] = json.loads(source_bytes)
    chembl = sources["chembl-targets.json.gz"]
    assert chembl["page_meta"]["total_count"] == 8
    assert chembl["page_meta"]["next"] is None
    targets = {item["target_chembl_id"]: item for item in chembl["targets"]}
    uniprot = sources["uniprot-reviewed.json.gz"]
    proteins = {item["primaryAccession"]: item for item in uniprot["results"]}
    assert len(targets) == len(proteins) == len(SEEDS) == 8
    assert SEED_CHEMBL_UNIPROT.keys() == SEEDS.keys()
    for symbol, (target, gene, family, name, ordinal) in SEEDS.items():
        row = rows[ordinal - 1]
        assert (
            row["Target id"],
            row["HGNC symbol"],
            row["Human Ensembl Gene"],
            row["Family id"],
            row["Family name"],
        ) == (target, symbol, gene, family, name)
        assert not row["Subunit id"] and not row["Subunit name"]
        assert [
            r["Target id"] for r in rows if gene in r["Human Ensembl Gene"].split("|")
        ] == [target]
        assert [r["Family id"] for r in rows if r["Target id"] == target] == [family]
        assert edges[target]["value"] == gene
        assert edges[target]["provenance"]["source_row"] == str(ordinal)
        assert memberships[target]["family_id"] == family
        assert memberships[target]["provenance"]["source_row"] == str(ordinal)
        assert definitions[family]["name"] == name
        chembl_id, accession = SEED_CHEMBL_UNIPROT[symbol]
        chembl_target = targets[chembl_id]
        assert (chembl_target["target_type"], chembl_target["tax_id"]) == (
            "SINGLE PROTEIN",
            9606,
        )
        assert [item["accession"] for item in chembl_target["target_components"]] == [
            accession
        ]
        assert row["Human SwissProt"] == accession
        protein = proteins[accession]
        assert protein["entryType"] == "UniProtKB reviewed (Swiss-Prot)"
        assert protein["organism"]["taxonId"] == 9606
        assert [item["geneName"]["value"] for item in protein["genes"]] == [symbol]
        ensembl_genes = {
            prop["value"].split(".", 1)[0]
            for ref in protein["uniProtKBCrossReferences"]
            if ref["database"] == "Ensembl"
            for prop in ref["properties"]
            if prop["key"] == "GeneId"
        }
        assert ensembl_genes == {gene}


def test_eight_source_bound_cases_execute_in_shadow_profile(tmp_path):
    base = json.loads((RELEASE / "snapshot.json").read_bytes())
    acquisition, coverage = base["acquisition"], base["coverage"]
    evidence = load_source_evidence(
        RELEASE / acquisition["path"],
        acquisition["sha256"],
        RELEASE / coverage["path"],
        coverage["sha256"],
    )
    policy = json.loads((REVIEW / "admission-policy.json").read_bytes())
    policy.update(
        status="APPROVED",
        reviewer="owner decision p.302: https://github.com/SatoryKono/"
        "BioactivityDataAcquisition/issues/13518#issuecomment-7345174774",
    )
    # The temporary assertion is an engineering control, not a review or
    # admission of target 34, which the base snapshot explicitly excludes.
    exclusions = json.loads((RELEASE / coverage["path"]).read_bytes())["scope"][
        "excluded_targets"
    ]
    excluded = next(item for item in exclusions if item["target_id"] == "34")
    assert excluded["source_records"] == [65]
    assert excluded["rationale"] == (
        "multivalued species gene identity needs explicit resolution"
    )
    reviewed = json.loads((REVIEW / "ex011-eight-seeds-reviewed.json").read_bytes())
    edge = reviewed["identity_edges"][0]
    reviewed["identity_edges"].append(
        {
            **edge,
            "target_id": "34",
            "value": "ENSG00000144891",
            "provenance": {
                **edge["provenance"],
                "source_row": "65",
                "decision_ref": "engineering-control-excluded-target-34",
            },
        }
    )
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=canonical_json_bytes(reviewed),
        admission_policy=canonical_json_bytes(policy),
        supplemental_csvs={
            name: (RELEASE / "sources/reviewed" / name).read_bytes()
            for name in ("_IUPHAR_family.csv", "_IUPHAR_target.csv")
        },
    )
    output = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, output)
    candidate = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    reference = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 2,
        "snapshot_id": candidate.base.snapshot.snapshot_id,
        "snapshot_manifest_sha256": candidate.base.snapshot_manifest_sha256,
        "candidate": {"path": "profile.json", "sha256": bundle.profile_sha256},
    }
    reference_bytes = canonical_json_bytes(reference)
    (output / "reference.json").write_bytes(reference_bytes)
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    profile_doc = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 3,
        "snapshot": {
            "path": "base-snapshot.json",
            "sha256": candidate.base.snapshot_manifest_sha256,
        },
        "reference_bundle": {
            "path": "reference.json",
            "sha256": sha256_bytes(reference_bytes),
        },
        "acceptance": None,
        **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
    }
    profile_bytes = canonical_json_bytes(profile_doc)
    (output / "v33-profile.json").write_bytes(profile_bytes)
    profile = load_profile(
        output / "v33-profile.json",
        sha256_bytes(profile_bytes),
        require_acceptance=False,
    )
    with pytest.raises(ValueError, match="requires executed"):
        load_profile(output / "v33-profile.json", sha256_bytes(profile_bytes))
    snapshot = profile.snapshot.snapshot
    shortlist = snapshot.reference_shortlist(
        Scope("ensembl", "gene_id", "9606", "target"),
        "ENSG00000144891",
        stable_id=True,
    )
    assert shortlist is not None and shortlist.candidates == ("34",)
    assert all(target.target_id != "34" for target in snapshot.catalog)
    provenance = RunProvenance(
        snapshot.snapshot_id,
        *EXTENDED_PROFILE_VERSIONS[:3],
        candidate.base.retrieved_at,
        candidate.base.retrieved_at,
        matching_policy_version=EXTENDED_PROFILE_VERSIONS[3],
    )
    rows = (
        *(
            RawTargetRow(symbol, {"ensembl_gene": gene, "organism": "9606"}, "protein")
            for symbol, (_, gene, _, _, _) in SEEDS.items()
        ),
        RawTargetRow(
            "wrong_taxon",
            {"ensembl_gene": SEEDS["HTR2A"][1], "organism": "10090"},
            "protein",
        ),
        RawTargetRow(
            "unknown_gene",
            {"ensembl_gene": "ENSG99999999999", "organism": "9606"},
            "protein",
        ),
        RawTargetRow(
            "excluded_target_34",
            {"ensembl_gene": "ENSG00000144891", "organism": "9606"},
            "protein",
        ),
        *(
            RawTargetRow(symbol, {"hgnc_name": symbol, "organism": "9606"}, "protein")
            for symbol in ("CALM1", "CALM2", "CALM3")
        ),
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="ex011-eight-source-bound-seeds",
        extended_reference=profile.extended_reference,
        require_extended_reference=True,
    )
    results = {row.result.input_row_id: row.result for row in batch.rows}
    for symbol, (target, _, family, name, _) in SEEDS.items():
        result = results[symbol]
        assert (result.match_status, result.matched_target_id) == ("matched", target)
        assert (result.iuphar_family_id, result.iuphar_family_name) == (family, name)
    for control in ("wrong_taxon", "unknown_gene", "excluded_target_34"):
        assert results[control].match_status == "source_unavailable"
        assert results[control].matched_target_id is None
    # The disputed CALM/2351 rows are not identity proof.  This is a bounded
    # negative control for 2351, not a claim that no CALM target exists.
    for control in ("CALM1", "CALM2", "CALM3"):
        assert results[control].matched_target_id != "2351"
