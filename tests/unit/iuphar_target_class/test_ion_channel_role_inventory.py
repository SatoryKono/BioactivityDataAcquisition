"""TC-RF-208 stays BLOCKED without the signed 83-ID cohort."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class.ion_channel_role_inventory import (
    CONTROLS,
    FRAGMENT,
    FRAGMENT_SHA,
    REMAINING_ION_SHA,
    auxiliary_transfers_pore,
    build_inventory,
    digest_ids,
    family_implies_class_change,
    fasta_sequence,
    fragment_span,
    overlaps_predicted_tm,
    remaining_ion_ids,
    sequence_sha256,
    vgic_implies_mandatory_voltage,
)

pytestmark = pytest.mark.unit
EVIDENCE = (
    Path(__file__).resolve().parents[3]
    / "reports/evidence/target-gold-v13/tc-rf-208-inventory.json"
)


def test_remaining_93_is_not_the_signed_83() -> None:
    remaining = remaining_ion_ids()
    assert len(remaining) == 93
    assert digest_ids(remaining) == REMAINING_ION_SHA
    assert set(CONTROLS) <= remaining
    inventory = build_inventory()
    assert inventory["status"] == "BLOCKED"
    assert inventory["registry_rows"] == []
    assert inventory["expected_registry_size"] == 83
    assert inventory["remaining_ion_channel"]["is_not_the_83"] is True
    assert inventory["handoff_allowed"] is False


def test_substituted_cohort_and_stub_pass_are_rejected() -> None:
    remaining = remaining_ion_ids()
    with pytest.raises(ValueError, match="substituted"):
        build_inventory(appendix_ids=remaining)
    with pytest.raises(ValueError, match="substituted"):
        build_inventory(appendix_ids=set(list(remaining)[:83]))
    with pytest.raises(ValueError, match="invented"):
        build_inventory(hydrolase_false_admits=0)
    with pytest.raises(ValueError, match="self-asserted"):
        build_inventory(independent_review="PASS")


def test_family_role_and_voltage_stay_separate() -> None:
    assert family_implies_class_change("Voltage-gated ion channels") is False
    assert vgic_implies_mandatory_voltage("VGIC") is False
    assert auxiliary_transfers_pore("auxiliary_subunit") is False
    assert auxiliary_transfers_pore("heteromer_component") is False
    assert auxiliary_transfers_pore("pore_forming") is True


def test_ryr_controls_keep_separate_keys_and_undetermined_fragment() -> None:
    inventory = build_inventory()
    ryr1 = inventory["ryr_controls"]["CHEMBL3288"]
    ryr2 = inventory["ryr_controls"]["CHEMBL4020"]
    assert ryr1["accession"] == "P11716" and ryr1["taxon"] == "9986"
    assert ryr1["component_id"] == 5787 and ryr1["length"] == 5037
    assert ryr1["source"] == "PMID:27662087" and ryr1["source_object"] == "RyR1"
    assert ryr2["accession"] == "Q8WN72" and ryr2["taxon"] == "9615"
    assert ryr2["component_id"] == 2339 and ryr2["length"] == 172
    assert ryr2["conductivity"] == "UNDETERMINED"
    assert ryr1["paralog"] != ryr2["paralog"]
    assert inventory["ryr_controls"]["expands_original_83"] is False
    assert sequence_sha256(FRAGMENT) == FRAGMENT_SHA
    dog = fasta_sequence("A0A8I3MT21")
    assert fragment_span(dog, fasta_sequence("Q8WN72")) == (3100, 3271)
    assert len(fasta_sequence("P11716")) == 5037
    assert ryr2["fragment_start"] == 3100 and ryr2["fragment_end"] == 3271
    assert overlaps_predicted_tm(3100, 3271) is False


def test_fragment_mapping_rejects_a_non_unique_span() -> None:
    with pytest.raises(ValueError, match="not unique"):
        fragment_span(FRAGMENT + FRAGMENT, FRAGMENT)


def test_committed_inventory_matches_builder() -> None:
    committed = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    assert committed == build_inventory()
    assert committed["hydrolase_substitutions"]["status"] == "NOT_RUN"
    assert committed["independent_review"] == "NOT_RUN"
