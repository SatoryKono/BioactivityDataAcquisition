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
