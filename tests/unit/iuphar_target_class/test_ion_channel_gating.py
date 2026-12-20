"""Pinned IUPHAR snapshot inventory for RF-216 gating applicability."""

from __future__ import annotations

import pytest

from iuphar_target_class.ion_channel_gating import (
    FAMILY_CSV_SHA256,
    TARGET_CSV_SHA256,
    build_inventory,
    check_inventory,
)

pytestmark = pytest.mark.unit


def test_inventory_hashes_and_required_families() -> None:
    inventory = check_inventory()
    assert inventory["family_csv_sha256"] == FAMILY_CSV_SHA256
    assert inventory["target_csv_sha256"] == TARGET_CSV_SHA256
    keys = [row["key"] for row in inventory["applicability"]]
    assert keys == ["K2P", "Kir", "CNG", "TRP", "BK", "RyR", "IP3R"]
    by_key = {row["key"]: row for row in inventory["applicability"]}
    assert by_key["K2P"]["official_family_type"] == (
        "Ion Channel.Voltage-gated ion channel"
    )
    assert by_key["IP3R"]["official_family_type"] == (
        "Ion Channel.Ligand-gated ion channel"
    )
    assert by_key["RyR"]["snapshot"]["genes"] == ["RYR1", "RYR2", "RYR3"]
    assert by_key["BK"]["snapshot"]["genes"]
    assert "KCNMA1" in by_key["BK"]["snapshot"]["genes"]
    assert all(row["assignment_status"] == "HOLD" for row in inventory["applicability"])
    assert all(
        row["mechanism_from_family_or_label"] is False
        for row in inventory["applicability"]
    )


def test_nax_is_absent_and_not_replaced_by_nalcn() -> None:
    inventory = build_inventory()
    nax = inventory["nax"]
    assert nax["gene_name"] == "SCN7A"
    assert nax["scn7a_rows"] == 0
    assert nax["not_substituted_by"] == "NALCN"
    assert nax["nalcn_snapshot"]["genes"] == ["NALCN"]
    assert nax["nalcn_official_type"] == "Ion Channel.Other ion channel"


def test_schema_axis_stays_excluded_and_completion_blocked() -> None:
    inventory = check_inventory()
    assert inventory["axis_present"] is False
    assert inventory["schema_inclusion"]["included"] is False
    assert inventory["schema_inclusion"]["decision"] == "exclude"
    assert inventory["handoff"]["required"] is False
    assert inventory["completion"] == "BLOCKED"
    assert {item["issue"] for item in inventory["blocked_dependencies"]} == {
        14655,
        14658,
        14659,
        14660,
    }
    assert inventory["vgic_negative_control"]["assertions"] == []
    assert inventory["historical_read_when_excluded"]["status"] == "historical"
    assert inventory["local_controls"]["joint_assertion_count"] == 1
    assert inventory["local_controls"]["independent_assertion_count"] == 2
