"""RF-105 inventory stays fail-closed without owner input or admission."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_owner import (
    normalize_owner_row,
)
from iuphar_target_class.rf105_gpcr_inventory import (
    ALIAS,
    BATCH44_SHA,
    CANONICAL,
    CHEMBL4892,
    measure_unassigned_receptor_substitutions,
    research_batch44,
    verify_rf105_inventory,
)

pytestmark = pytest.mark.unit
EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence/target-gold-v13"


def test_research_batch_44_is_unique_receptor_canonical_gpcr() -> None:
    rows = research_batch44()
    assert len(rows) == 44
    assert len({row["target_id"] for row in rows}) == 44
    assert {row["parent"] for row in rows} == {"Receptor"}
    assert {row["source_label"] for row in rows} == {CANONICAL}
    assert {row["canonical_label"] for row in rows} == {CANONICAL}
    assert {row["write_allowed"] for row in rows} == {"0"}
    assert {row["verdict"] for row in rows} == {"HOLD"}
    assert {row["review_conflict"] for row in rows} == {"0"}
    assert CHEMBL4892 not in {row["target_id"] for row in rows}
    assert BATCH44_SHA == (
        "abb94bced21d92177f4ce7c8fd8d62e50adfa49cf8a2f146ee7d3cb022c8396f"
    )


def test_inventory_blocked_without_owner_csv() -> None:
    report = verify_rf105_inventory()
    assert report["status"] == "BLOCKED"
    assert report["new_assignments"] == 0
    assert report["write_allowed"] is False
    assert report["owner_batch_42"]["status"] == "EXTERNAL_INPUT_REQUIRED"
    assert report["approved_86"]["count"] == 0
    paths = report["read_paths"]
    assert paths["gold_copies_86"] == "NOT_VERIFIABLE"
    assert paths["criterion_86_of_86_rejected"] is False
    assert paths["substitutions"]['["G protein-coupled receptors"]']["ordinary"] is True
    assert (
        paths["substitutions"]['["G protein-coupled receptors"]']["accepted"] is False
    )
    assert paths["substitutions"]['["Nuclear receptor"]']["ordinary"] is False
    case = report["chembl4892"]
    assert case["decision"] == "REVIEW_DISAGREEMENT"
    assert case["verdict"] == "HOLD"
    assert case["independent_rereview"] == "NOT_RUN"
    assert case["gtopdb_bovine_in_2026_3_1"] is False
    assert len(case["claims"]) == 2
    assert report == verify_rf105_inventory()


def test_committed_inventory_matches_live_rebuild() -> None:
    report = verify_rf105_inventory()
    committed = json.loads((EVIDENCE / "rf105-gpcr-inventory.json").read_text())
    assert committed == json.loads(json.dumps(report, sort_keys=True))
    with (EVIDENCE / "rf105-gpcr-batch44.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    assert [row["target_id"] for row in rows] == sorted(report["cases_44"])
    assert rows == [report["cases_44"][key] for key in sorted(report["cases_44"])]


def test_wrong_owner_bytes_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "owner.csv"
    path.write_bytes(b"target_id\nCHEMBL1\n")
    with pytest.raises(ValueError, match="SHA"):
        verify_rf105_inventory(owner_csv=path)


def test_gpcr_alias_normalizes_only_at_registry_input() -> None:
    decision = normalize_owner_row(
        {
            "target_id": "CHEMBL1",
            "entity_id": "chembl:CHEMBL1",
            "parent": "Receptor",
            "proposed_only": ALIAS,
            "approval_batch": "GPCR_42",
            "approved_subclass": CANONICAL,
            "approval_date": "2026-12-18",
            "user_approval": "USER_APPROVED",
            "production_admitted": "0",
            "uniprot_accession": "P12345",
            "component_id": "1",
            "taxon": "9606",
            "in_l2c": "0",
            "review_conflict": "0",
            "review_decision": "FORM_HOLD",
        }
    )
    assert decision.proposed_label == ALIAS
    assert decision.canonical_label == CANONICAL
    assert decision.production_admitted is False


def test_synthetic_probe_does_not_admit_nuclear_or_accepted_gpcr() -> None:
    measured = measure_unassigned_receptor_substitutions()
    assert measured["original_effective_subclasses"] == "[]"
    assert measured["substitutions"]['["Hydrolase"]']["accepted"] is False
    assert measured["substitutions"]['["GPCR"]']["accepted"] is False
    assert measured["selector_default_nuclear_unconfirmed"] is True
