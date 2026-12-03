"""Validate scoped EX-005 decisions, not biological or runtime admission."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "configs/reference/iuphar/extended-v1"
SOURCES = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
RAW = (
    ROOT
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)
TARGET = "_IUPHAR_target.csv"
FAMILY = "_IUPHAR_family.csv"
SPECIES = ("Human", "Rat", "Mouse")
EC_CLASSES = {
    "Enzyme.Oxidoreductase": "1",
    "Enzyme.Transferase": "2",
    "Enzyme.Hydrolase": "3",
    "Enzyme.Lyase": "4",
    "Enzyme.Isomerase": "5",
    "Enzyme.Ligase": "6",
}


def _json(name):
    return json.loads((BASE / name).read_bytes())


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pointer(obj, pointer):
    assert pointer.startswith("/")
    for part in pointer[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    return obj


def _tsv(name):
    return {
        row["Entry"]: row
        for row in csv.DictReader(
            io.StringIO((BASE / name).read_text()), delimiter="\t"
        )
    }


def _claim(entry, kind):
    matches = [item for item in entry["claims"] if item["kind"] == kind]
    assert len(matches) == 1, (entry["source_row"], kind, matches)
    return matches[0]


@pytest.fixture(scope="module")
def data():
    review = _json("observation-reviews.json")
    ledger = _json("ledger-source-evidence.json")
    source = {
        name: parse_supplemental_csv((SOURCES / name).read_bytes(), name)
        for name in (TARGET, FAMILY)
    }
    with RAW.open(newline="", encoding="utf-8-sig") as stream:
        assert "2026.3.1" in next(stream)
        raw = list(csv.DictReader(stream))
    return review, ledger, source, raw


def test_observation_reviews_are_not_runtime_reviewed_inputs():
    sources = {name: (SOURCES / name).read_bytes() for name in (TARGET, FAMILY)}
    with pytest.raises(ValueError):
        parse_extended_reviewed_inputs(
            (BASE / "observation-reviews.json").read_bytes(), sources=sources
        )


def test_calm_rejections_fail_closed_in_offline_candidate(data, tmp_path):
    """Exercise scoped exclusions without claiming an admitted profile or receipt."""
    review, _, source, _ = data
    sources = {name: (SOURCES / name).read_bytes() for name in (TARGET, FAMILY)}
    scope = {
        "namespace": "hgnc",
        "field": "name",
        "taxon": "9606",
        "entity": "target",
        "component": None,
    }
    observations = [
        item for item in review["observations"] if "calm_2351" in item["rules"]
    ]
    assert len(observations) == 18
    ledger = []
    for item in observations:
        record = source[TARGET].records[item["source_row"] - 1]
        assert item["source"] == TARGET and record.fields["target_id"] == "2351"
        assert item["record_sha256"] == record.sha256
        assert _claim(item, "calm_target_identity")["decision"] == "reject"
        ledger.append(
            {
                "scope": scope,
                "value": record.fields["HGNC_NAME"],
                "target_id": "2351",
                "decision": "rejected_with_proof",
                "reason": "Scoped CALM identity rejection, not biological absence.",
                "provenance": {
                    "source": TARGET,
                    "origin_group": "ex005-calm-offline-test",
                    "source_row": str(item["source_row"]),
                    "source_hash": source[TARGET].sha256,
                    # This test fixture does not add the evidence to the candidate closure.
                    "decision_ref": "offline-test-only",
                },
            }
        )
    reviewed = {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 3,
        "source_sha256": {name: _sha(raw) for name, raw in sources.items()},
        "limits": {"max_records": 100, "max_candidates": 5},
        "identity_edges": [],
        "memberships": [],
        "family_graph": [],
        "type_assertions": [],
        "coverage": [],
        "ledger": ledger,
        "family_definitions": [],
        "type_pairs": [],
    }
    acquisition = SOURCES.parent / "acquisition/acquisition.json"
    coverage = SOURCES.parent / "coverage/coverage.json"
    evidence = load_source_evidence(
        acquisition,
        _sha(acquisition.read_bytes()),
        coverage,
        _sha(coverage.read_bytes()),
    )
    bundle = compile_extended_snapshot_bundle(
        evidence,
        reviewed_inputs=canonical_json_bytes(reviewed),
        admission_policy=(BASE / "admission-policy.json").read_bytes(),
        supplemental_csvs=sources,
    )
    path = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, path)
    candidate = load_extended_candidate(path / "profile.json", bundle.profile_sha256)
    catalog = candidate.reference_catalog
    for symbol in ("CALM1", "CALM2", "CALM3"):
        result = catalog.search(Scope(**scope), symbol)
        assert result == catalog.search(Scope(**scope), symbol, indexed=False)
        assert (result.status, result.candidates, len(result.ledger)) == (
            "incompatible",
            (),
            6,
        )
    control = catalog.search(Scope(**scope), "CTSL")
    assert control.status == "unknown" and not control.coverage_complete

    snapshot = candidate.snapshot
    provenance = RunProvenance(
        snapshot.snapshot_id,
        "bioetl-iuphar-input-v1",
        "local-rules-2026.11.23",
        "3.1.0",
        "2026-12-03",
        "2026-12-03",
        EXTENDED_POLICY_VERSION,
    )
    rows = tuple(
        RawTargetRow(symbol, {"hgnc_name": symbol, "organism": "9606"}, "protein")
        for symbol in ("CALM1", "CALM2", "CALM3")
    )
    batch = classify_batch(
        rows, snapshot=snapshot, provenance=provenance, run_id="calm"
    )
    assert {row.result.match_status for row in batch.rows} == {"source_unavailable"}
    assert all(row.result.matched_target_id is None for row in batch.rows)
    with pytest.raises(ValueError, match="schema"):
        load_profile(
            path / "profile.json", bundle.profile_sha256, require_acceptance=False
        )


def test_selection_coverage_and_exact_source_binding(data):
    review, ledger, source, _ = data
    assert review["artifact"] == "ex005_bounded_observation_reviews"
    assert review["status"] == "SCOPED_SELF_REVIEW_NOT_RUNTIME_ADMISSION"
    assert ledger["artifact"] == "iuphar_ledger_source_evidence"

    selected = defaultdict(set)
    targets = source[TARGET].records
    families = source[FAMILY].records
    for record in targets:
        f = record.fields
        if f["target_id"] == "2351" and f["HGNC_NAME"] in {"CALM1", "CALM2", "CALM3"}:
            selected[TARGET, record.record_number].add("calm_2351")
    for record in families:
        f = record.fields
        if f["family_name"] == "Kinases":
            selected[FAMILY, record.record_number].add("kinases_homonym")
        if "-" in f["family_id"]:
            selected[FAMILY, record.record_number].add("hyphenated_family_id")
    for name, records in ((TARGET, targets), (FAMILY, families)):
        seen = set()
        for record in records:
            typ = record.fields["type"]
            if record.fields["type_index"] == "3-02" and typ and typ not in seen:
                seen.add(typ)
                selected[name, record.record_number].add("3_02_type_example")
    family_by_id = defaultdict(list)
    for record in families:
        family_by_id[record.fields["family_id"]].append(record)
    for record in targets:
        f = record.fields
        for parent in family_by_id[f["family_id"]]:
            p = parent.fields
            if f["family_id"] and f["type"] and p["type"] and f["type"] != p["type"]:
                selected[TARGET, record.record_number].add(
                    "target_family_type_mismatch"
                )
                selected[FAMILY, parent.record_number].add(
                    "target_family_type_mismatch"
                )
    assert "species" not in targets[0].fields and not targets[0].fields["subunit_id"]
    selected[TARGET, targets[0].record_number].add("species_component_gap_example")

    expected = ledger["entries"]
    actual = review["observations"]
    assert len(selected) == len(actual) == len(expected) == 158
    assert len({(x["source"], x["source_row"]) for x in actual}) == 158
    keys = ("source", "source_row", "source_sha256", "record_sha256", "rules")
    for observation, evidence in zip(actual, expected, strict=True):
        assert {key: observation[key] for key in keys} == {
            key: evidence[key] for key in keys
        }
        assert "decision" not in observation  # No whole-record adjudication.
        name, number = observation["source"], observation["source_row"]
        assert observation["rules"] == sorted(selected[name, number])
        assert observation["source_sha256"] == source[name].sha256
        assert observation["record_sha256"] == source[name].records[number - 1].sha256
        assert evidence["source_fields"] == dict(
            source[name].records[number - 1].fields
        )
        assert observation["claims"]
    assert ledger["source_sha256"] == {n: source[n].sha256 for n in (TARGET, FAMILY)}
    assert Counter(rule for rules in selected.values() for rule in rules) == {
        "calm_2351": 18,
        "target_family_type_mismatch": 127,
        "hyphenated_family_id": 7,
        "3_02_type_example": 4,
        "kinases_homonym": 2,
        "species_component_gap_example": 1,
    }


def test_input_hashes_and_all_evidence_pointers_bind_the_same_record(data):
    review, _, source, _ = data
    files = review["inputs_sha256"]
    expected = {
        "ledger-source-evidence.json",
        "self-review-calm.json",
        "self-review-hmgcr.json",
        "self-review-misc.json",
        "self-review-pathway-0104.json",
        "self-review-pathway-human-types.json",
        "self-review-pathway-rodent-types.json",
        "self-review-pathway-species-pairs.json",
        "ex012-uniprot-additional-2026-04.tsv",
        "self-review-evidence/uniprot-hmgcr-calm.tsv",
        "self-review-evidence/uniprot-human.tsv",
        "self-review-evidence/uniprot-rodent.tsv",
        "self-review-evidence/gtopdb-dev-2026-4-home.html.gz",
        "self-review-evidence/gtopdb-dev-2026-4-enzyme-tree.html.gz",
        "self-review-evidence/gtopdb-dev-2026-4-other-tree.html.gz",
        "self-review-evidence/gtopdb-target-2351.html.gz",
        "self-review-evidence/hgnc-1442.json",
        "self-review-evidence/hgnc-1445.json",
        "self-review-evidence/hgnc-1449.json",
    }
    assert set(files) == {
        (BASE / name).relative_to(ROOT).as_posix() for name in expected
    } | {RAW.relative_to(ROOT).as_posix()}
    for path, digest in files.items():
        assert _sha((ROOT / path).read_bytes()) == digest, path
    evidence = {
        name: _json(name)
        for name in expected
        if name.startswith("self-review-")
        and "/" not in name
        and name.endswith(".json")
    }
    for doc in evidence.values():
        assert doc["ledger_source_evidence_sha256"] == _sha(
            (BASE / "ledger-source-evidence.json").read_bytes()
        )
        if "raw_gtopdb_sha256" in doc:
            assert doc["raw_gtopdb_sha256"] == _sha(RAW.read_bytes())
        if "uniprot_evidence" in doc:
            protein_evidence = doc["uniprot_evidence"]
            assert protein_evidence["release"] == "2026_04"
            assert protein_evidence["sha256"] == _sha(
                (BASE / protein_evidence["path"]).read_bytes()
            )
    assert evidence["self-review-calm.json"]["source_sha256"] == source[TARGET].sha256
    for name in (TARGET, FAMILY):
        assert (
            evidence["self-review-misc.json"]["source_sha256"][name]
            == source[name].sha256
        )
    assert evidence["self-review-misc.json"]["source_sha256"][
        "GtoPdb_2026.3.1_targets_and_families.csv"
    ] == _sha(RAW.read_bytes())
    for observation in review["observations"]:
        number = observation["source_row"]
        record = source[observation["source"]].records[number - 1]
        for item in observation["claims"]:
            assert set(item) == {"kind", "assertion", "decision", "evidence"}
            assert item["assertion"] and item["decision"] in {
                "accept",
                "reject",
                "exclude",
            }
            link = item["evidence"]
            assert set(link) == {"file", "pointer"} and link["file"] in evidence
            doc = evidence[link["file"]]
            value = _pointer(doc, link["pointer"])
            parts = link["pointer"].split("/")
            if link["file"] == "self-review-calm.json":
                assert value["source_row"] == number
                assert value["record_sha256"] == record.sha256
                assert item["kind"] in {
                    "calm_target_identity",
                    "calm_accession_identity",
                    "target_accession",
                }
            elif link["file"] == "self-review-misc.json":
                entry = doc["entries"][int(parts[2])]
                assert entry["source"] == observation["source"]
                assert (
                    entry["source_row"] == number
                    and entry["record_sha256"] == record.sha256
                )
                assert (
                    item["decision"]
                    == {
                        "support": "accept",
                        "reject": "reject",
                        "not_admitted": "exclude",
                    }[value["decision"]]
                )
            elif link["file"] == "self-review-pathway-0104.json":
                if observation["source"] == FAMILY:
                    assert value["source_row"] == number == 101
                    assert item["kind"] == "family_type_inference"
                else:
                    assert value == number and parts[2] == record.fields["target_id"]
                    assert item["kind"] == "source_target_family"
            elif link["file"] in {
                "self-review-pathway-human-types.json",
                "self-review-pathway-rodent-types.json",
            }:
                assert item["kind"] == "accession_type"
                assert number in value["source_rows"]
                assert (value["target_id"], value["uniprot"], value["source_type"]) == (
                    record.fields["target_id"],
                    record.fields["swissprot"],
                    record.fields["type"],
                )
                assert (
                    item["decision"]
                    == {"supported": "accept", "not_admitted": "exclude"}[
                        value["decision"]
                    ]
                )
            elif link["file"] == "self-review-pathway-species-pairs.json":
                assert item["kind"] == "source_species_gene_accession_pair"
                assert value == number
                assert (
                    doc["entries"][int(parts[2])]["target_id"]
                    == record.fields["target_id"]
                )
                assert (
                    item["decision"]
                    == {"same_species_rows": "accept", "cross_species_rows": "reject"}[
                        parts[3]
                    ]
                )
            elif link["file"] == "self-review-hmgcr.json":
                assert value == number and record.fields["target_id"] == "639"
                kinds_and_decisions = {
                    "source_oxidoreductase_supported": ("accession_type", "accept"),
                    "source_transferase_not_admitted_for_hmgcr": (
                        "accession_type",
                        "exclude",
                    ),
                    "kng1_identity_rejected": ("kng1_target_identity", "reject"),
                    "species_specific_gene_protein_pair_supported": (
                        "source_species_gene_accession_pair",
                        "accept",
                    ),
                    "species_specific_gene_protein_pair_rejected": (
                        "source_species_gene_accession_pair",
                        "reject",
                    ),
                }
                assert (item["kind"], item["decision"]) == kinds_and_decisions[parts[2]]
            else:
                pytest.fail(f"Unverified evidence reference: {link}")


class _TableRows(HTMLParser):
    """Extract table-cell text from the pinned current GtoPdb target page."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def test_calm_current_source_responses_support_scoped_decisions():
    calm = _json("self-review-calm.json")
    entries = calm["hgnc_evidence"]["entries"]
    assert {entry["symbol"] for entry in entries} == {"CALM1", "CALM2", "CALM3"}
    for entry in entries:
        raw = (BASE / entry["path"]).read_bytes()
        assert _sha(raw) == entry["sha256"]
        response = json.loads(raw)["response"]
        assert response["numFound"] == len(response["docs"]) == 1
        gene = response["docs"][0]
        assert gene["status"] == "Approved"
        assert gene["symbol"] == entry["symbol"]
        assert entry["url"] == (
            "https://rest.genenames.org/fetch/hgnc_id/" + gene["hgnc_id"]
        )
        assert gene["uniprot_ids"] == [entry["uniprot"]]

    page = calm["target_page_evidence"]
    assert page["url"] == (
        "https://dev.guidetopharmacology.org/GRAC/ObjectDisplayForward?objectId=2351"
    )
    body = gzip.decompress((BASE / page["path"]).read_bytes())
    assert _sha(body) == page["sha256"]
    html = body.decode("utf-8")
    assert re.search(r"<b>Target id:</b>\s*&nbsp;2351\b", html)
    assert re.search(r"<b>Nomenclature:</b>\s*&nbsp;cathepsin L\b", html)
    table = _TableRows()
    table.feed(html)
    genes = {
        (row[0], row[4])
        for row in table.rows
        if len(row) >= 7 and row[0] in {"Human", "Mouse", "Rat"}
    }
    assert genes == {("Human", "CTSL"), ("Mouse", "Ctsl")}
    uniprot = [row[1] for row in table.rows if len(row) == 2 and row[0] == "UniProtKB"]
    assert len(uniprot) == 1
    assert "P07711 (Hs)" in uniprot[0] and "P06797 (Mm)" in uniprot[0]


def test_calm_claims_are_per_record_species_and_accession(data):
    review, _, source, raw = data
    protein = _tsv("self-review-evidence/uniprot-hmgcr-calm.tsv")
    calm = _json("self-review-calm.json")
    hgnc = {e["symbol"]: e for e in calm["hgnc_evidence"]["entries"]}
    raw_2351 = [r for r in raw if r["Target id"] == "2351"]
    assert len(raw_2351) == 1
    assert raw_2351[0]["HGNC symbol"] == "CTSL"
    assert {raw_2351[0][f"{s} SwissProt"] for s in ("Human", "Mouse")} == {
        "P07711",
        "P06797",
    }
    assert calm["uniprot_evidence"]["release"] == "2026_04"
    entries = [o for o in review["observations"] if "calm_2351" in o["rules"]]
    assert len(entries) == 18
    for entry in entries:
        assert len(entry["claims"]) == 3
        row = source[TARGET].records[entry["source_row"] - 1].fields
        species = {"P06797": "mouse", "P07711": "human"}[row["swissprot"]]
        evidence = hgnc[row["HGNC_NAME"]]
        assert evidence["url"].endswith("HGNC:" + row["HGNC_ID"])
        assert evidence["uniprot"] != row["swissprot"]
        assert protein[row["swissprot"]]["Gene Names (primary)"].casefold() == "ctsl"
        assert species.title() in protein[row["swissprot"]]["Organism"]
        assert row["target_id"] == "2351" and row["gene_name"] == "CTSL"
        prefix = f"Human {row['HGNC_NAME']} (HGNC:{row['HGNC_ID']})"
        target = _claim(entry, "calm_target_identity")
        accession = _claim(entry, "calm_accession_identity")
        association = _claim(entry, "target_accession")
        assert (target["assertion"], target["decision"]) == (
            f"{prefix} is the identity of target 2351.",
            "reject",
        )
        assert (accession["assertion"], accession["decision"]) == (
            f"{prefix} is the identity of {species} accession {row['swissprot']}.",
            "reject",
        )
        assert (association["assertion"], association["decision"]) == (
            f"Target 2351 is associated with {species} cathepsin L accession {row['swissprot']} in the cited current GtoPdb comparison.",
            "accept",
        )


def test_pathway_membership_type_and_gene_protein_pair_are_separate(data):
    review, _, source, raw = data
    raw_family = {r["Target id"]: r for r in raw if r["Family id"] == "104"}
    assert len(raw_family) == 15
    listed = source[FAMILY].records[100].fields["target_id"].split("|")
    proteins = _tsv("self-review-evidence/uniprot-human.tsv") | _tsv(
        "self-review-evidence/uniprot-rodent.tsv"
    )
    hmgcr_proteins = _tsv("self-review-evidence/uniprot-hmgcr-calm.tsv")
    entries = [
        o
        for o in review["observations"]
        if o["source"] == TARGET and "target_family_type_mismatch" in o["rules"]
    ]
    assert len(entries) == 126
    seen = Counter()
    for entry in entries:
        row = source[TARGET].records[entry["source_row"] - 1].fields
        assert len(entry["claims"]) == (4 if row["HGNC_NAME"] == "KNG1" else 3)
        tid, acc = row["target_id"], row["swissprot"]
        official = raw_family[tid]
        assert row["family_id"] == "0104" and tid in listed
        assert official["Type"] == "enzyme"  # Do not infer the local subclass from it.
        gene_species = [
            s
            for s in SPECIES
            if (official[f"{s} Ensembl Gene"], official[f"{s} Entrez Gene"])
            == (row["ensembl_gene"], row["entrez_gene"])
        ]
        protein_species = [s for s in SPECIES if official[f"{s} SwissProt"] == acc]
        assert len(gene_species) == len(protein_species) == 1
        g, p = gene_species[0].lower(), protein_species[0].lower()

        membership = _claim(entry, "source_target_family")
        assert (membership["decision"], membership["assertion"]) == (
            "accept",
            f"Target {tid} is in family 104 in the pinned acquisition and family 0104 in the reviewed source.",
        )
        species_pair = _claim(entry, "source_species_gene_accession_pair")
        assert species_pair["decision"] == ("accept" if g == p else "reject")
        assert species_pair["assertion"] == (
            f"For target {tid}, gene identifiers {row['ensembl_gene']} and {row['entrez_gene']} "
            f"and accession {acc} are from the same species in the pinned source (gene: {g}; accession: {p})."
        )
        if tid == "639":
            protein = hmgcr_proteins[acc]
            ec = re.findall(r"EC ([0-9.]+)", protein["Protein names"])
            assert protein["Gene Names (primary)"].casefold() == "hmgcr"
        else:
            protein = proteins[acc]
            ec = protein["EC number"].split("; ")
            if p != "human":
                assert p.title() in protein["Organism"]
        assert ec
        agrees = any(value.split(".")[0] == EC_CLASSES[row["type"]] for value in ec)
        typ = _claim(entry, "accession_type")
        assert typ["decision"] == ("accept" if agrees else "exclude")
        assert typ["assertion"] == (
            f"{p.capitalize()} accession {acc} is classified as {row['type']} "
            "(comparison with current UniProt 2026_04 EC data)."
        )
        if row["HGNC_NAME"] == "KNG1":
            assert (tid, row["HGNC_ID"]) == ("639", "6383")
            assert hmgcr_proteins["P01042"]["Gene Names (primary)"] == "KNG1"
            kng1 = _claim(entry, "kng1_target_identity")
            assert kng1["decision"] == "reject"
            assert (
                kng1["assertion"]
                == "Human KNG1 (HGNC:6383) is the identity of target 639."
            )
            seen["kng1"] += 1
        seen["pair_" + species_pair["decision"]] += 1
        seen["type_" + typ["decision"]] += 1
    assert seen == {
        "pair_accept": 42,
        "pair_reject": 84,
        "type_accept": 81,
        "type_exclude": 45,
        "kng1": 9,
    }
    family_entry = next(
        o
        for o in review["observations"]
        if o["source"] == FAMILY and o["source_row"] == 101
    )
    assert len(family_entry["claims"]) == 1
    family_type = _claim(family_entry, "family_type_inference")
    assert (family_type["decision"], family_type["assertion"]) == (
        "reject",
        "The family 0104 source type Enzyme.Isomerase can be propagated to every member.",
    )
    assert source[FAMILY].records[100].fields["type"] == "Enzyme.Isomerase"
    assert {
        ec.split(".")[0]
        for accession in ("P24752", "P53602", "P48449")
        for ec in proteins[accession]["EC number"].split("; ")
    } == {"2", "4", "5"}


class _FamilyTree(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parents = defaultdict(set)

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            node = dict(attrs).get("id")
            parent = next((item for item in reversed(self.stack) if item), None)
            self.stack.append(node)
            if node:
                self.parents[node].add(parent)

    def handle_endtag(self, tag):
        if tag == "li" and self.stack:
            self.stack.pop()


def test_local_family_exclusions_are_not_proven_historical_rejections(data):
    review, _, source, _ = data
    misc = _json("self-review-misc.json")
    pages = misc["family_tree_evidence"]["pages"]
    decoded = {}
    for name, page in pages.items():
        body = gzip.decompress((BASE / page["path"]).read_bytes())
        assert _sha(body) == page["sha256"]  # Source stores decompressed hashes.
        decoded[name] = body.decode()
    assert "Current Release Version 2026.4" in decoded["home"]
    trees = {}
    for name in ("enzyme_tree", "other_tree"):
        tree = _FamilyTree()
        tree.feed(decoded[name])
        trees[name] = tree
    assert "node690" in trees["enzyme_tree"].parents["node241"]
    assert "node690" in trees["enzyme_tree"].parents["node698"]
    assert "node864" in trees["other_tree"].parents

    not_admitted = {
        (entry["source"], entry["source_row"], i)
        for entry in misc["entries"]
        for i, assertion in enumerate(entry["assertions"])
        if assertion["decision"] == "not_admitted"
    }
    assert {row for _, row, _ in not_admitted} == {
        229,
        518,
        519,
        520,
        521,
        522,
        523,
        529,
        645,
    }
    observed = set()
    exclusion_count = 0
    for entry in review["observations"]:
        for claim in entry["claims"]:
            if claim["kind"] not in {"native_family_identity", "native_family_edge"}:
                continue
            assert claim["decision"] == "exclude"
            assert "2026.3.1" in claim["assertion"]
            link = claim["evidence"]
            parts = link["pointer"].split("/")
            assert link["file"] == "self-review-misc.json"
            observed.add((entry["source"], entry["source_row"], int(parts[4])))
            exclusion_count += 1
    assert observed == not_admitted
    assert exclusion_count == 16  # Seven identity+edge pairs plus two parent edges.
    for number in (518, 519, 520, 521, 522, 523, 645):
        fields = source[FAMILY].records[number - 1].fields
        identifier, parent = fields["family_id"], fields["parent_family_id"]
        entry = next(
            o
            for o in review["observations"]
            if o["source"] == FAMILY and o["source_row"] == number
        )
        assert _claim(entry, "native_family_identity")["assertion"] == (
            f"{identifier} is a native GtoPdb family in the 2026.3.1 hierarchy."
        )
        assert _claim(entry, "native_family_edge")["assertion"] == (
            f"{identifier} is a native GtoPdb child of {parent} in the 2026.3.1 hierarchy."
        )
        for tree in trees.values():
            assert f"node{identifier}" not in tree.parents
            assert f"node{identifier.lstrip('0')}" not in tree.parents
    for number, expected in {
        229: "The local parent edge 0241 to 0690-4 is an authoritative GtoPdb edge in the 2026.3.1 hierarchy.",
        529: "Parent 0690-2 is an authoritative native GtoPdb edge for family 0698 in the 2026.3.1 hierarchy.",
    }.items():
        entry = next(
            o
            for o in review["observations"]
            if o["source"] == FAMILY and o["source_row"] == number
        )
        assert _claim(entry, "native_family_edge")["assertion"] == expected
    assert "not a finding" in misc["decision_key"]["not_admitted"]
    assert "does not prove" in review["decision_definitions"]["exclude"]


def test_misc_evidence_has_all_assertions_and_preserves_counterexamples(data):
    review, _, source, raw = data
    misc = _json("self-review-misc.json")
    expected = {
        (entry["source"], entry["source_row"], i)
        for entry in misc["entries"]
        for i, _ in enumerate(entry["assertions"])
    }
    found = set()
    for observation in review["observations"]:
        for claim in observation["claims"]:
            if claim["evidence"]["file"] == "self-review-misc.json":
                index = int(claim["evidence"]["pointer"].split("/")[4])
                found.add((observation["source"], observation["source_row"], index))
    assert found == expected
    target = source[TARGET].records
    family = source[FAMILY].records
    assert [
        (target[n - 1].fields["type_index"], target[n - 1].fields["type"])
        for n in (1, 85)
    ] == [("3-02", "Enzyme.Hydrolase"), ("3-02", "Enzyme.Transferase")]
    assert [
        (family[n - 1].fields["type_index"], family[n - 1].fields["type"])
        for n in (128, 229)
    ] == [("3-02", "Enzyme.Transferase"), ("3-02", "Enzyme.Hydrolase")]
    first = next(
        o
        for o in review["observations"]
        if o["source"] == TARGET and o["source_row"] == 1
    )
    assert len(first["claims"]) == 6
    assert _claim(first, "type_index_inference")["decision"] == "reject"
    assert (
        _claim(first, "type_index_inference")["assertion"]
        == "type_index 3-02 uniquely means hydrolase in these source rows."
    )
    absence = [c for c in first["claims"] if c["kind"] == "absence_inference"]
    assert {c["assertion"] for c in absence} == {
        "An empty subunit_id establishes that no species exist for target 1238.",
        "An empty subunit_id establishes that target 1238 has no components.",
    }
    assert all(c["decision"] == "reject" for c in absence)
    nt5c = next(r for r in raw if r["Target id"] == "1238")
    assert (nt5c["HGNC symbol"], nt5c["Human SwissProt"], nt5c["Mouse SwissProt"]) == (
        "NT5C",
        "Q8TCD5",
        "Q9JM14",
    )
    acss2 = next(r for r in raw if r["Target id"] == "3128")
    assert (acss2["HGNC symbol"], acss2["Human SwissProt"]) == ("ACSS2", "Q9NR19")
    acss2_review = next(
        o
        for o in review["observations"]
        if o["source"] == TARGET and o["source_row"] == 85
    )
    assert len(acss2_review["claims"]) == 3
    acss2_type = _claim(acss2_review, "accession_type")
    assert (acss2_type["decision"], acss2_type["assertion"]) == (
        "reject",
        "The pinned UniProt 2026_04 EC extract classifies human ACSS2 "
        "(Q9NR19) as transferase.",
    )
    kinase = [r for r in raw if r["Family id"] == "1054"]
    assert {r["Target id"] for r in kinase} == {"3105", "3013", "3073", "2972"}
    assert all(
        "Plasmodium" in r["Family name"] and r["Type"] == "other_protein"
        for r in kinase
    )
    assert "current" in review["limitations"][3].lower()
    assert "not proven copies" in review["limitations"][3].lower()
