"""TC-RF-207 controls stay HOLD and do not write classification."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from iuphar_target_class.enzyme_activity_audit import (
    compare_publication_scope,
    encode_transport_roles,
    expand_ec_sources,
    publication_scope_example,
    reject_complex_without_subunit,
    reject_foreign_accession,
    reject_incomplete_ec,
    verify_enzyme_activity,
)
from iuphar_target_class.enzyme_activity_cases import (
    CHAPERONE_ACCESSIONS,
    MATRIX_CONTROLS,
)

pytestmark = pytest.mark.unit


def _read(path: str) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture
def inputs() -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    return (
        _read("configs/reference/iuphar/v37-subclasses-offline/enzymes.csv"),
        _read("reports/evidence/target-gold-v13/rf005a-independent.csv"),
        _read("reports/evidence/target-gold-v13/rf005c-remaining.csv"),
    )


def test_protocol_stays_blocked_and_read_only(
    inputs: tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]],
) -> None:
    enzymes, registry, remaining = inputs
    report = verify_enzyme_activity(enzymes, registry, remaining=remaining)
    assert report == verify_enzyme_activity(
        reversed(enzymes), reversed(registry), remaining=reversed(remaining)
    )
    assert report["status"] == "BLOCKED"
    assert report["write_allowed"] is False
    assert report["independent_review"] == "NOT_RUN"
    assert report["appendix_selection"] == "BLOCKED"
    assert report["gold_comparison"] == "BLOCKED"
    assert report["list_67_158"] == "BLOCKED"
    assert report["controls_expand_lists"] is False
    assert report["enzyme_rows"] == 2057
    assert report["registry_rows"] == 685
    assert report["registry_activity_rows"] == 91
    assert len(report["transferred_ec"]) == 58
    assert report["overlap"]["matrix_in_registry"] == []
    assert report["overlap"]["enzymes_in_registry"] == []
    assert set(MATRIX_CONTROLS) <= {
        case["target_id"] for case in report["matrix_controls"]
    }
    assert all(case["decision"] == "HOLD" for case in report["cases"])
    assert all(item["accepted_for_14661"] is False for item in report["handoff_14661"])
    assert all(
        item["protocol_version"] == report["protocol_version"]
        for item in report["handoff_14661"]
    )
    farsb = next(
        case
        for case in report["matrix_controls"]
        if case["target_id"] == "CHEMBL4105969"
    )
    assert farsb["accession"] == "Q9NSD9"
    assert farsb["component_id"] == "17821"
    assert farsb["affects"] == "role_annotation"
    assert "Ligase" in farsb["counterargument"]
    park7 = next(case for case in report["matrix_controls"] if case["gene"] == "PARK7")
    ym1 = next(
        case
        for case in report["matrix_controls"]
        if case["target_id"] == "CHEMBL1795141"
    )
    assert park7["reaction"] != park7["substrate"]
    assert ym1["taxon"] == "10090"
    assert all(item["nomenclature_ref"] for item in report["transferred_ec"])
    assert all(item["function_decision"] == "HOLD" for item in report["transferred_ec"])


def test_chaperone_accessions_are_distinct() -> None:
    assert set(CHAPERONE_ACCESSIONS) == {"P14625", "P08238", "P07900"}
    assert CHAPERONE_ACCESSIONS["P14625"]["gene"] == "HSP90B1"
    assert CHAPERONE_ACCESSIONS["P08238"]["gene"] == "HSP90AB1"
    assert CHAPERONE_ACCESSIONS["P07900"]["gene"] == "HSP90AA1"
    rejected = reject_foreign_accession("P14625", "P08238")
    assert rejected["matched"] is False
    assert rejected["proves_catalysis"] is False


def test_negative_controls_do_not_prove_catalysis() -> None:
    complex_only = reject_complex_without_subunit(
        component_bound=False, reaction_scope="complex"
    )
    incomplete = reject_incomplete_ec("3.1.2.-|3.5.1.-|3.5.1.124")
    assert complex_only["proves_subunit_catalysis"] is False
    assert incomplete["incomplete"] is True
    assert incomplete["confirms_subclass"] is False
    scoped = publication_scope_example()
    assert scoped["scope_ok"] is True
    assert scoped["complex_only"] is True
    assert scoped["proves_subunit_catalysis"] is False


def test_foreign_scope_and_unbound_source_fail() -> None:
    evidence = {
        "target_id": "CHEMBL4105969",
        "taxon": "9606",
        "accession": "Q9NSD9",
        "component_id": "17821",
        "sources": [
            {
                "provider": "uniprot",
                "accession": "P08238",
                "target_id": "CHEMBL4105969",
                "taxonomy_id": "9606",
                "primary_component_id": "17821",
                "component_bound": True,
                "raw": "6.1.1.20",
                "reaction_scope": "subunit",
            }
        ],
    }
    observed = expand_ec_sources(evidence)[0]
    assert observed["scope_ok"] is False
    compared = compare_publication_scope(
        evidence["sources"][0],
        evidence,
        {
            "accession": "Q9NSD9",
            "taxon": "9606",
            "component_id": "17821",
            "target_id": "CHEMBL4105969",
        },
    )
    assert compared["proves_subunit_catalysis"] is False


def test_transporter_roles_are_separated() -> None:
    roles = encode_transport_roles()
    assert roles["RFT1"]["role"] == "direct_transfer"
    assert roles["RFT1"]["substrate"] == "M5GN2-PP-Dol"
    assert roles["TMED10"]["membrane"]
    assert roles["SEC61B"]["role"] == "partner_localization"
    assert roles["TMEM14C"]["role"] == "indirect_phenotype"
    assert roles["RFT1"]["decision"] == "HOLD"


def test_identity_drift_is_rejected(
    inputs: tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]],
) -> None:
    enzymes, registry, remaining = inputs
    row = next(item for item in enzymes if item["target_id"] == "CHEMBL4105969")
    row["accession"] = "P08238"
    with pytest.raises(ValueError, match="matrix identity drift"):
        verify_enzyme_activity(enzymes, registry, remaining=remaining)
