"""Independent checks for unadmitted species and alternative IUPHAR identities."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[5]
_REFERENCE = _ROOT / "configs/reference/iuphar/2026.3.1"
_FIXTURE = (
    _ROOT / "tests/fixtures/iuphar/target-classification-rf003/identity-check.json"
)


@pytest.fixture(scope="module")
def entries():
    data = json.loads(_FIXTURE.read_bytes())
    assert (
        sha256(data["tsv"].encode()).hexdigest()
        == data["sha256"]
        == ("524dea8580b44c536bc25cd1f36c9af514d6c0e07c947c00f9bc5218c0f7b23e")
    )
    assert data["release"] == "2026_04"
    rows = list(csv.DictReader(data["tsv"].splitlines(), delimiter="\t"))
    result = {r["Entry"]: r for r in rows}
    assert len(result) == len(rows) == 22
    return result


@pytest.fixture(scope="module")
def chembl():
    raw = _FIXTURE.read_bytes()
    assert (
        sha256(raw).hexdigest()
        == "f8d3f7b253d2fbbded9f63ae2139ad46d602b122ee0f1cf4fae1e2eaadeeb06b"
    )
    silver = json.loads(raw)["chembl_silver"]
    assert silver["table_id"] == "d264cd57-3d67-4b21-b5cb-7edaaa49ae55"
    assert silver["version"] == 22
    assert len(silver["targets"]) == 14
    return silver["targets"]


@pytest.fixture(scope="module")
def official():
    raw = _REFERENCE / "sources/acquisition/raw/targets_and_families.csv"
    with raw.open(encoding="utf-8-sig", newline="") as stream:
        next(stream)
        rows = list(csv.DictReader(stream))
    records = defaultdict(list)
    for index, row in enumerate(rows, 1):
        records[row["Target id"]].append(index)
    audit = json.loads((_REFERENCE / "projection-audit.json").read_bytes())
    included = audit["included_source_records"]
    excluded = {
        item["target_id"]: item["source_records"] for item in audit["excluded_targets"]
    }
    assert len(records) == 3304 and len(rows) == 3390
    assert not included.keys() & excluded.keys() and records == included | excluded
    return {row["Target id"]: row for row in rows}, excluded


@pytest.mark.parametrize(
    "target,object_id,accession",
    [
        ("CHEMBL227", "34", "P30556"),
        ("CHEMBL263", "34", "P29089"),
        ("CHEMBL329", "34", "P25095"),
        ("CHEMBL5741", "34", "P29754"),
        ("CHEMBL1649053", "2997", "P15813"),
        ("CHEMBL4523182", "2997", "P11609"),
    ],
)
def test_check_genes_by_accession_without_zipping_species_arrays(
    target, object_id, accession, entries, official, chembl
):
    rows, excluded = official
    assert object_id in excluded, target
    identity = entries[accession]
    species = {"9606": "Human", "10116": "Rat", "10090": "Mouse"}[
        identity["Organism (ID)"]
    ]
    assert chembl[target]["accession"] == accession
    assert chembl[target]["taxon"] == identity["Organism (ID)"]
    assert identity["Reviewed"] == "reviewed"
    assert accession in rows[object_id][species + " SwissProt"].split("|")
    assert identity["GeneID"].rstrip(";") in rows[object_id][
        species + " Entrez Gene"
    ].split("|")


@pytest.mark.parametrize(
    "target,provider,taxon,accession",
    [
        ("CHEMBL6067356", "3321", "9606", "Q8NE86"),
        ("CHEMBL3875", "754", "10116", "A6IZR3"),
        ("CHEMBL4523351", "1678", "10116", "Q6TY19"),
        ("CHEMBL3988600", "1678", "10116", "G3V673"),
        ("CHEMBL3108631", "1264", "10090", "E9Q4Z2"),
        ("CHEMBL2073675", "1040", "10090", "Q8VCA0"),
        ("CHEMBL3580492", "3127", "9606", "P35613"),
        ("CHEMBL5139", "2879", "9606", "B1AH88"),
    ],
)
def test_alternative_gene_evidence_is_not_a_direct_raw_accession(
    target, provider, taxon, accession, entries, official, chembl
):
    rows, excluded = official
    assert provider not in excluded, target
    identity = entries[accession]
    assert chembl[target]["accession"] == accession
    assert chembl[target]["taxon"] == identity["Organism (ID)"] == taxon
    species, symbol = {
        "9606": ("Human", "HGNC"),
        "10116": ("Rat", "RGD"),
        "10090": ("Mouse", "MGI"),
    }[taxon]
    row = rows[provider]
    assert identity["Gene Names (primary)"] == row[symbol + " symbol"]
    assert accession not in row[species + " SwissProt"].split("|")
    if row[species + " Entrez Gene"]:
        assert row[species + " Entrez Gene"] == identity["GeneID"].rstrip(";")
    if provider == "2879":
        assert row["Human SwissProt"] == "P30536" and not identity["GeneID"]


def test_p39_and_jun_remain_distinct_proteins(entries, official):
    rows, _ = official
    assert entries["P05412"]["Gene Names (primary)"] == "JUN"
    assert rows["3345"]["Human SwissProt"] == "Q13319"
    assert entries["Q13319"]["Gene Names (primary)"] == "CDK5R2"
    assert entries["Q13319"]["GeneID"] != entries["P05412"]["GeneID"]
