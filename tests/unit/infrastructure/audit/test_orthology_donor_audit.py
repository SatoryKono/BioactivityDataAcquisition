"""RF-003b donor suitability checks for issue #14684."""

from __future__ import annotations

import csv
from pathlib import Path

from iuphar_target_class.orthology_donor_audit import (
    EC_RULE_DONOR,
    EC_RULE_RECIPIENTS,
    LOCAL_RECIPIENTS,
    LOCAL_SUBCLASS_DONORS,
    SHARED_14681,
    build_report,
    form_substitution_keeps_transfer_forbidden,
    pairs_after_local_withdrawal,
    read_csv,
    recipient_decisions,
    related_groups,
    withdraw_local_subclass,
)

EVIDENCE = Path(__file__).resolve().parents[4] / "reports/evidence/target-gold-v13"


def _pairs() -> list[dict[str, str]]:
    return read_csv(EVIDENCE / "rf003b-pairs.csv")


def test_balances_keep_every_candidate_and_forbid_transfer() -> None:
    report = build_report()
    balances = report["balances"]
    assert balances["pairs"] == balances["unique_pair_keys"] == 380
    assert balances["donors"] == 251
    assert balances["recipients"] == 150
    assert balances["donor_sources"] == {"ec_rule": 1, "iuphar_normalized": 250}
    assert balances["normalized_subclass"] == {"local": 9, "official": 241}
    assert balances["recipient_outcomes"] == {
        "HOLD": 133,
        "PROPOSAL_PENDING": 15,
        "HYPOTHESIS_REJECTED": 2,
    }
    assert balances["shared_with_14681"] == 12
    assert balances["transfer_allowed"] == 0
    assert balances["new_concrete_subclass_recipients"] == 0
    assert report["status"] == "BLOCKED"
    assert report["accuracy"]["status"] == "NOT_VERIFIABLE"
    recipients = {row["target_id"]: row for row in report["ledgers"]["recipients"]}
    pairs = _pairs()
    for target_id, row in recipients.items():
        expected = {
            f"{pair['target_id']}:{pair['matched_id']}"
            for pair in pairs
            if pair["target_id"] == target_id
        }
        assert set(row["candidate_pairs"].split("|")) == expected
        assert row["transfer"] == "NO"
        assert row["new_concrete_subclass"] == "0"
    assert {
        row["target_id"] for row in recipients.values() if row["rf006_change"] == "YES"
    } == set(SHARED_14681)


def test_local_subclass_withdrawal_does_not_authorize_parent_transfer() -> None:
    report = build_report()
    donors = {
        row["donor_id"]: row
        for row in report["ledgers"]["donors"]
        if row["donor_id"] in LOCAL_SUBCLASS_DONORS
    }
    assert set(donors) == set(LOCAL_SUBCLASS_DONORS)
    local_pairs = [
        row for row in _pairs() if row["matched_id"] in LOCAL_SUBCLASS_DONORS
    ]
    assert len(local_pairs) == 9
    assert {row["target_id"] for row in local_pairs} == set(LOCAL_RECIPIENTS)
    enzyme = withdraw_local_subclass(donors["CHEMBL1615382"])
    assert enzyme["remaining_parent"] == "Enzyme"
    assert enzyme["withdrawn_subclass"] == "Transferase"
    assert enzyme["transfer_after_withdrawal"] == "NO"
    assert enzyme["official_parent_authorizes_subclass"] == "NO"
    for donor_id, row in donors.items():
        if donor_id == "CHEMBL1615382":
            continue
        withdrawn = withdraw_local_subclass(row)
        assert withdrawn["remaining_parent"] == "Transporter"
        assert withdrawn["withdrawn_subclass"] == "SLC"
        assert withdrawn["official_parent_authorizes_subclass"] == "NO"
    disagreed = {
        donor_id
        for donor_id, row in donors.items()
        if row["official_subclass_agrees"] == "DISAGREE"
    }
    assert disagreed == {
        "CHEMBL1075303",
        "CHEMBL2052034",
        "CHEMBL2337",
        "CHEMBL4556",
    }
    withdrawn_pairs = pairs_after_local_withdrawal(_pairs())
    dependent = [
        row for row in withdrawn_pairs if row["matched_id"] in LOCAL_SUBCLASS_DONORS
    ]
    assert all(row["donor_l2_status"] == "withdrawn" for row in dependent)
    assert all(row["matched_class"] in {"Enzyme", "Transporter"} for row in dependent)
    untouched = [
        row for row in withdrawn_pairs if row["matched_id"] not in LOCAL_SUBCLASS_DONORS
    ]
    original = {
        (row["target_id"], row["matched_id"]): row["matched_subclass"]
        for row in _pairs()
        if row["matched_id"] not in LOCAL_SUBCLASS_DONORS
    }
    assert {
        (row["target_id"], row["matched_id"]): row["matched_subclass"]
        for row in untouched
    } == original


def test_ec_rule_case_keeps_three_recipients_blocked() -> None:
    report = build_report()
    case = report["ec_rule_case"]
    assert case["component_id"] == "20475"
    assert case["accession"] == "A0A287BRW8"
    assert case["taxon"] == "9823"
    assert case["enzymes_row"]["ec"] == "6.2.1.45"
    assert case["enzymes_row"]["hold"] == "identity_or_record_hold"
    assert case["uniprot_gene"] == "UBA6"
    assert case["chembl_target_pref_name"] == "Gonadotropin-releasing hormone receptor"
    assert case["experimental_construct"] == "BLOCKED"
    pairs = [
        row for row in report["ledgers"]["pairs"] if row["matched_id"] == EC_RULE_DONOR
    ]
    assert {row["target_id"] for row in pairs} == set(EC_RULE_RECIPIENTS)
    assert all(row["transfer"] == "NO" for row in pairs)
    assert all("EC_RULE_IDENTITY_CONFLICT" in row["hold_reasons"] for row in pairs)
    assert all("PARENT_MISMATCH" in row["hold_reasons"] for row in pairs)
    recipients = {row["target_id"]: row for row in report["ledgers"]["recipients"]}
    for target_id in EC_RULE_RECIPIENTS:
        assert recipients[target_id]["arbitration_required"] == "YES"
        assert recipients[target_id]["transfer"] == "NO"


def test_permutation_repeat_and_form_substitution_keep_decisions() -> None:
    pairs = _pairs()
    forward = recipient_decisions(pairs)
    backward = recipient_decisions(list(reversed(pairs)))
    assert forward == backward
    repeated = recipient_decisions(pairs + pairs[:1])
    assert repeated == forward
    sample = pairs[0]
    assert form_substitution_keeps_transfer_forbidden(
        sample, new_accession="SUBSTITUTED"
    )
    groups = related_groups(pairs)
    by_donor: dict[str, set[str]] = {}
    for row in pairs:
        by_donor.setdefault(row["matched_id"], set()).add(groups[row["target_id"]])
    assert all(len(splits) == 1 for splits in by_donor.values())
    assert set(groups.values()) == {"development", "verification"}


def test_published_ledgers_match_the_rebuilt_report() -> None:
    report = build_report()
    donors = list(csv.DictReader((EVIDENCE / "rf006c-donor-ledger.csv").open()))
    pairs = list(csv.DictReader((EVIDENCE / "rf006c-pair-ledger.csv").open()))
    recipients = list(csv.DictReader((EVIDENCE / "rf006c-recipient-ledger.csv").open()))
    assert [row["donor_id"] for row in donors] == [
        row["donor_id"] for row in report["ledgers"]["donors"]
    ]
    assert len(pairs) == 380
    assert len(recipients) == 150
    assert all(row["transfer"] == "NO" for row in pairs)
    assert report["orthology_snapshots"]["missing"] == 472
    assert report["orthology_snapshots"]["status"] == "BLOCKED"
    reread = report["source_reread"]
    assert reread["ncbi_frozen_true_confirmed"] == 284
    assert reread["compara_frozen_confirmed"] == 67
    assert reread["recipient_deleted_ids"] == [
        "CHEMBL1921663",
        "CHEMBL3091260",
        "CHEMBL3091261",
        "CHEMBL3988604",
        "CHEMBL3988609",
        "CHEMBL3988612",
        "CHEMBL3988626",
        "CHEMBL4105966",
        "CHEMBL5465182",
        "CHEMBL5471",
    ]
    assert reread["recipient_taxon_mismatch_ids"] == ["CHEMBL2304408"]
    assert reread["function_confirmation_for_transfer"] == "NOT_ESTABLISHED"
    deleted = [
        row
        for row in report["ledgers"]["pairs"]
        if row["target_id"] in set(reread["recipient_deleted_ids"])
    ]
    assert deleted
    assert all("RECIPIENT_ACCESSION_DELETED" in row["hold_reasons"] for row in deleted)
    assert all(row["transfer"] == "NO" for row in deleted)
