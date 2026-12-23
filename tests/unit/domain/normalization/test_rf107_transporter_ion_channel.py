"""RF-107: exact-component transporter and ion-channel subclass reviews."""

from __future__ import annotations

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_subclass_decision import (
    projects_effective_subclass,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    ION_CHANNEL_REVIEWS,
    TRANSPORTER_REVIEWS,
)

pytestmark = [pytest.mark.unit, pytest.mark.no_api]


def _evidence(target_id: str, accession: str, component_id: str, taxon: str) -> str:
    return serialize_json_canonical(
        {
            "source": None,
            "release": None,
            "provider_target_id": None,
            "target_id": target_id,
            "taxon": taxon,
            "entity": "SINGLE PROTEIN",
            "scope": "target",
            "component_id": component_id,
            "accession": accession,
            "snapshot_id": None,
            "profile_sha256": None,
            "rule_version": "target-subclass-1.0.0",
            "reason": "source_unavailable",
        }
    )


def test_rf107_packet_sizes_and_optional_subgroup() -> None:
    slc = {
        tid: review
        for tid, review in TRANSPORTER_REVIEWS.items()
        if review.label == "SLC" and tid not in {"CHEMBL3313", "CHEMBL4271"}
    }
    assert len(slc) == 20
    assert TRANSPORTER_REVIEWS["CHEMBL2683"].label == "V-type ATPases"
    assert len(ION_CHANNEL_REVIEWS) == 4
    assert all(review.subgroup is None for review in slc.values())
    assert TRANSPORTER_REVIEWS["CHEMBL2683"].subgroup is None
    assert all(review.subgroup is None for review in ION_CHANNEL_REVIEWS.values())
    # Preferred name alone is not family evidence for these two NET/DAT rows.
    assert TRANSPORTER_REVIEWS["CHEMBL6184"].form == "Transporter"
    assert TRANSPORTER_REVIEWS["CHEMBL6197"].form == "Transporter"


@pytest.mark.parametrize(
    ("target_id", "parent", "label"),
    [
        ("CHEMBL6067237", "Transporter", "SLC"),
        ("CHEMBL2683", "Transporter", "V-type ATPases"),
        ("CHEMBL2830", "Ion Channel", "Voltage-gated ion channels"),
        ("CHEMBL3085616", "Ion Channel", "Voltage-gated ion channels"),
    ],
)
def test_rf107_positive_projection(target_id: str, parent: str, label: str) -> None:
    review = (
        TRANSPORTER_REVIEWS[target_id]
        if parent == "Transporter"
        else ION_CHANNEL_REVIEWS[target_id]
    )
    row = {
        "target_id": target_id,
        "effective_class": parent,
        "component_accessions": serialize_json_canonical([review.accession]),
        "primary_component_id": int(review.component_id),
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _evidence(
            target_id, review.accession, review.component_id, review.taxon
        ),
    }
    assert projects_effective_subclass(row) is True
    projected = project_effective_subclass(row)
    assert projected["effective_subclasses"] == serialize_json_canonical([label])
    assert "target_subgroup" not in projected
    sealed = {**row, **projected}
    assert valid_effective_subclasses(sealed)


@pytest.mark.parametrize("target_id", sorted(ION_CHANNEL_REVIEWS))
def test_reviewed_channel_projection_agrees_across_exact_target_aliases(target_id):
    review = ION_CHANNEL_REVIEWS[target_id]
    row = {
        "target_id": target_id,
        "effective_class": "Ion Channel",
        "component_accessions": serialize_json_canonical([review.accession]),
        "primary_component_id": int(review.component_id),
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _evidence(
            target_id, review.accession, review.component_id, review.taxon
        ),
    }
    expected = project_effective_subclass(row)
    assert expected["effective_subclasses"] == '["Voltage-gated ion channels"]'
    qualified = {
        f"chembl.target.{key}"
        if key in {"target_id", "component_accessions", "primary_component_id"}
        else key: value
        for key, value in row.items()
    }
    assert project_effective_subclass(qualified) == expected
    assert project_effective_subclass({**qualified, "target_id": target_id}) == expected
    assert valid_effective_subclasses({**qualified, **expected})

    conflicting = {**qualified, "target_id": "CHEMBL1075200"}
    assert not projects_effective_subclass(conflicting)
    assert not valid_effective_subclasses({**conflicting, **expected})
    unknown = {**qualified, "chembl.target.target_id": "CHEMBL1075200"}
    assert not projects_effective_subclass(unknown)
    assert not valid_effective_subclasses({**unknown, **expected})


def test_rf107_outside_controls_reject_cross_component_transfer() -> None:
    # Four transporter outside controls: wrong taxon, accession, auxiliary SEC61B,
    # and a non-reviewed transporter id.
    transporter_cases = (
        ("CHEMBL6184", "Q63380", "4763", "9606"),
        ("CHEMBL6184", "P61619", "4763", "10116"),
        ("CHEMBL6184", "P60468", "24032", "10116"),
        ("CHEMBL5725113", "P61619", "23260", "9606"),
    )
    for target_id, accession, component_id, taxon in transporter_cases:
        row = {
            "target_id": target_id,
            "effective_class": "Transporter",
            "component_accessions": serialize_json_canonical([accession]),
            "primary_component_id": int(component_id),
            "target_subclass_status": "unassigned",
            "target_subclass_evidence": _evidence(
                target_id, accession, component_id, taxon
            ),
        }
        projected = project_effective_subclass(row)
        assert projected["effective_subclasses"] == (
            '["Unresolved transporter subclass"]'
        )

    # Two channel outside controls: auxiliary KCNE1 identity and swapped pore id.
    channel_cases = (
        ("CHEMBL4169", "Q28705", "9999", "9986"),
        ("CHEMBL2830", "P07293", "5025", "9986"),
    )
    for target_id, accession, component_id, taxon in channel_cases:
        row = {
            "target_id": target_id,
            "effective_class": "Ion Channel",
            "component_accessions": serialize_json_canonical([accession]),
            "primary_component_id": int(component_id),
            "target_subclass_status": "unassigned",
            "target_subclass_evidence": _evidence(
                target_id, accession, component_id, taxon
            ),
        }
        if target_id not in ION_CHANNEL_REVIEWS:
            assert projects_effective_subclass(row) is False
            continue
        projected = project_effective_subclass(row)
        assert projected["effective_subclasses"] == (
            '["Unresolved ion channel subclass"]'
        )


def test_rf107_non_reviewed_ion_channel_stays_outside_projection() -> None:
    row = {
        "target_id": "CHEMBL1075200",
        "effective_class": "Ion Channel",
        "component_accessions": '["Q28705"]',
        "primary_component_id": 1,
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _evidence("CHEMBL1075200", "Q28705", "1", "9986"),
    }
    assert projects_effective_subclass(row) is False
    assert "effective_subclasses" not in project_effective_subclass(row)
