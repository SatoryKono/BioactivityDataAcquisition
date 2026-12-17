"""RF-005a negative and regression examples for Gold subclass losses.

CHEMBL2364674 / CHEMBL2364679 lose concrete subclasses versus the operational
profile because ChEMBL records a genus-level organism with species_group_flag
and UniProt binds a narrower taxon. Do not restore the subclass by transfer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class.primary_component import project_primary_component

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
LOSSES = (
    ROOT / "reports" / "evidence" / "target-gold-v13" / "rf005a-subclass-losses.csv"
)
QUAL = ROOT / "reports" / "evidence" / "target-gold-v13" / "qualification.json"


def _row(
    *,
    target_id: str,
    accession: str,
    component_id: int,
    taxon: int,
    organism: str,
    species_group_flag: bool,
) -> dict[str, object]:
    return {
        "target_id": target_id,
        "target_type": "SINGLE PROTEIN",
        "pref_name": "fixture",
        "taxonomy_id": taxon,
        "organism": organism,
        "species_group_flag": species_group_flag,
        "primary_component_id": float(component_id),
        "component_accessions": json.dumps([accession]),
        "target_components": json.dumps(
            [
                {
                    "component_id": component_id,
                    "accession": accession,
                    "component_type": "PROTEIN",
                    "relationship": "SINGLE PROTEIN",
                    "component_description": "fixture",
                }
            ]
        ),
    }


@pytest.mark.parametrize(
    ("target_id", "accession", "component_id", "taxon", "organism"),
    [
        ("CHEMBL2364674", "Q4WLT4", 7860, 5052, "Aspergillus"),
        ("CHEMBL2364679", "Q4JEY0", 7863, 5550, "Trichophyton"),
    ],
)
def test_genus_species_group_blocks_primary_component(
    target_id: str,
    accession: str,
    component_id: int,
    taxon: int,
    organism: str,
) -> None:
    data = _row(
        target_id=target_id,
        accession=accession,
        component_id=component_id,
        taxon=taxon,
        organism=organism,
        species_group_flag=True,
    )
    result = project_primary_component(
        data, taxon=str(taxon), include_annotations=False
    )
    assert result.features is None
    assert result.reason == "target_taxon_not_specific"


@pytest.mark.parametrize(
    ("target_id", "accession", "component_id", "taxon", "organism"),
    [
        ("CHEMBL2364674", "Q4WLT4", 7860, 5052, "Aspergillus"),
        ("CHEMBL2364679", "Q4JEY0", 7863, 5550, "Trichophyton"),
    ],
)
def test_same_ids_without_species_group_bind_identity(
    target_id: str,
    accession: str,
    component_id: int,
    taxon: int,
    organism: str,
) -> None:
    """Negative control: without the group flag the accession may bind.

    This does not authorize subclass transfer; it isolates the flag as the
    reason recorded in qualification.json.
    """
    data = _row(
        target_id=target_id,
        accession=accession,
        component_id=component_id,
        taxon=taxon,
        organism=organism,
        species_group_flag=False,
    )
    result = project_primary_component(
        data, taxon=str(taxon), include_annotations=False
    )
    assert result.reason is None
    assert result.features is not None
    assert result.features.accession == accession
    assert result.features.component_id == str(component_id)


def test_rf005a_loss_ledger_matches_qualification_reasons() -> None:
    qualification = json.loads(QUAL.read_text(encoding="utf-8"))
    expected = qualification["comparison_with_operational_profile"][
        "gold_subclass_losses"
    ]
    assert set(expected) == {"CHEMBL2364674", "CHEMBL2364679"}
    assert all(reason == "target_taxon_not_specific" for reason in expected.values())

    import csv

    with LOSSES.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["target_id"] for row in rows} == set(expected)
    for row in rows:
        assert row["species_group_flag"] == "True"
        assert row["qualification_reason"] == "target_taxon_not_specific"
        assert row["verdict"] == "LOSS_CONFIRMED_DO_NOT_TRANSFER"
        assert row["human_approval"] == ""
        assert row["uniprot_taxon"] != row["gold_taxon"]


EVIDENCE = QUAL.parent
EXTENSION = EVIDENCE / "rf005a-independent.json"


def _ledger(name: str) -> dict[str, dict[str, str]]:
    import csv
    import hashlib

    audit = json.loads(EXTENSION.read_bytes())
    path = EVIDENCE / f"rf005a-{name}.csv"
    data = path.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == audit["files"][path.name]
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    by_id = {row["target_id"]: row for row in rows}
    assert len(by_id) == len(rows)
    return by_id


def test_original_v11_is_distinct_from_v11_qualification_copy() -> None:
    from collections import Counter
    import hashlib

    audit = json.loads(EXTENSION.read_bytes())
    tables = audit["snapshots"]
    original = tables["original"]
    isolated = tables["isolated"]
    assert original["version"] == isolated["version"] == 11
    assert original["delta_id"] == tables["research"]["delta_id"]
    assert isolated["delta_id"] != original["delta_id"]
    assert isolated["profile_sha256"] != original["profile_sha256"]
    assert original["missing"] == 728
    assert isolated["missing"] == tables["research"]["missing"] == 43
    rows = _ledger("independent")
    key_bytes = "".join(key + "\n" for key in sorted(rows)).encode()
    assert hashlib.sha256(key_bytes).hexdigest() == (
        "2f8b6da5beaece8e121cd3849793141fc6fefc9278c37de11650c8366097387e"
    )
    assert len(rows) == 685
    assert Counter(r["step"] for r in rows.values()) == {"v12": 644, "v13": 41}
    assert Counter(r["gold_decision"] for r in rows.values()) == {
        "resolved": 613,
        "requires_review": 72,
    }
    assert Counter(r["verdict"] for r in rows.values()) == audit["verdicts"]
    assert audit["production_decision"] == "NO-GO"
    assert audit["applied_to_gold"] == 0


def test_independent_review_never_grants_approval() -> None:
    rows = _ledger("independent")
    for row in rows.values():
        assert row["reviewer"] == "AI review"
        assert not row["extension_human_approval"]
        assert all(
            row[key].strip()
            for key in (
                "identity",
                "accession",
                "taxonomy_id",
                "source",
                "version",
                "function",
                "counterargument",
                "verdict",
            )
        )
        if row["verdict"] == "SUPPORTED":
            assert row["suggested_parent"] == row["gold_parent"]
    assert rows["CHEMBL4105913"]["verdict"] == "HOLD"


def test_rf005a_comparisons_preserve_distinct_populations() -> None:
    extension = _ledger("independent")
    operational = _ledger("operational")
    proposals = _ledger("user22")
    fills = {i for i, r in operational.items() if r["class_delta"] == "FILL"}
    changes = {i for i, r in operational.items() if r["class_delta"] == "RF006_CHANGE"}
    assert len(fills) == 690
    assert extension.keys() < fills
    assert len(changes) == 31
    assert not changes.intersection(extension)
    assert all(i in operational[i]["ref"] for i in changes)
    assert {i for i, r in operational.items() if r["concrete_delta"] == "LOSS"} == {
        "CHEMBL2364674",
        "CHEMBL2364679",
    }
    assert len(proposals) == 22
    conflicts = {i for i, r in proposals.items() if r["class_delta"] == "CONFLICT"}
    assert len(conflicts) == 9
    assert conflicts.intersection(extension) == {"CHEMBL3708161"}
    assert all(r["subclass_match"] == "0" for r in proposals.values())
    joint = {i for i, r in extension.items() if r["in_l2c"] == "1"}
    assert len(joint) == 6
    assert proposals.keys() & extension.keys() == joint | {"CHEMBL3708161"}
