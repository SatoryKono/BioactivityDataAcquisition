"""TC-RF-207C #14684 cross-species donor, pair and recipient cohorts.

The tests read only tracked evidence and the committed Stream C registry.
They never require a local Delta snapshot, so CI reproduces the published
balances, the individual pair verdicts and the decision controls.
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path
from typing import Any

import pytest

from scripts.engineering.qa import report_target_class_orthology as ortho

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT / "reports/evidence/target-gold-v13"
REGISTRY = EVIDENCE / "rf006c-orthology-registry.json"
REGISTRY_CSV = EVIDENCE / "rf006c-orthology-registry.csv"
FAMILY_TABLE = (
    ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)

EXPECTED_LOCAL_DONORS = [
    "CHEMBL1075303",
    "CHEMBL1615382",
    "CHEMBL2052034",
    "CHEMBL2073691",
    "CHEMBL2073714",
    "CHEMBL2337",
    "CHEMBL3308921",
    "CHEMBL4556",
    "CHEMBL4605",
]
EXPECTED_LOCAL_RECIPIENTS = [
    "CHEMBL1293301",
    "CHEMBL3509595",
    "CHEMBL3638333",
    "CHEMBL5291533",
    "CHEMBL5465311",
]
EXPECTED_SHARED_14681 = [
    "CHEMBL2150833",
    "CHEMBL2365",
    "CHEMBL3097",
    "CHEMBL3288",
    "CHEMBL3666",
    "CHEMBL3916",
    "CHEMBL4020",
    "CHEMBL4745",
    "CHEMBL5169123",
    "CHEMBL5317",
    "CHEMBL5569",
    "CHEMBL5934",
]
EXPECTED_ARBITRATION = ["CHEMBL3988612", "CHEMBL5303550", "CHEMBL5647"]


def _rows(name: str) -> list[dict[str, str]]:
    with (EVIDENCE / name).open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _registry() -> dict[str, Any]:
    return dict(json.loads(REGISTRY.read_text(encoding="utf-8")))


def _pair_rows() -> list[dict[str, str]]:
    with REGISTRY_CSV.open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _review() -> dict[str, dict[str, str]]:
    return {row["target_id"]: row for row in _rows("rf003b-review.csv")}


def _base_pair() -> dict[str, str]:
    row = _pair_rows()[0]
    return dict(row)


def test_registry_reproduces_the_three_cohorts() -> None:
    balances = _registry()["balances"]
    assert balances["pairs"] == 380
    assert balances["donors"] == 251
    assert balances["recipients"] == 150
    assert balances["donor_sources"] == {"ec_rule": 1, "iuphar_normalized": 250}
    assert balances["donor_subclass"] == {"local": 9, "official": 241}
    assert balances["recipient_outcomes"] == {
        "HOLD": 133,
        "HYPOTHESIS_REJECTED": 2,
        "PROPOSAL_PENDING": 15,
    }
    assert balances["transfer_allowed"] == 0
    assert balances["coverage_delta"] == 0
    assert balances["new_concrete_subclass_recipients"] == 0


def test_donor_subclass_split_reproduces_241_9_1() -> None:
    donors = _registry()["ledgers"]["donors"]
    sources = [row["donor_l1_source"] for row in donors]
    assert sources.count("iuphar_normalized") == 250
    assert sources.count("ec_rule") == 1
    normalized = [
        row for row in donors if row["donor_l1_source"] == "iuphar_normalized"
    ]
    assert sum(1 for row in normalized if row["donor_l2_status"] == "official") == 241
    assert sum(1 for row in normalized if row["donor_l2_status"] == "local") == 9
    ec_rule = [row for row in donors if row["donor_l1_source"] == "ec_rule"]
    assert len(ec_rule) == 1
    assert ec_rule[0]["donor_id"] == "CHEMBL5303564"
    assert ec_rule[0]["donor_l2_status"] == "local"


def test_every_donor_keeps_one_invariant_identity() -> None:
    donors = _registry()["ledgers"]["donors"]
    assert len(donors) == 251
    assert [row["invariant_check"] for row in donors] == ["OK"] * 251


def test_nine_local_subclass_pairs_sit_on_five_recipients() -> None:
    payload = _registry()
    assert payload["local_subclass_donors"] == EXPECTED_LOCAL_DONORS
    assert payload["local_subclass_recipients"] == EXPECTED_LOCAL_RECIPIENTS
    pairs = [
        row
        for row in _pair_rows()
        if row["donor_l2_status"] == "local"
        and row["donor_l1_source"] == "iuphar_normalized"
    ]
    assert len(pairs) == 9
    assert sorted({row["target_id"] for row in pairs}) == EXPECTED_LOCAL_RECIPIENTS
    assert sorted({row["matched_id"] for row in pairs}) == EXPECTED_LOCAL_DONORS
    assert {row["matched_subclass"] for row in pairs} == {"SLC", "Transferase"}
    transferase = [row for row in pairs if row["matched_subclass"] == "Transferase"]
    assert len(transferase) == 1
    assert transferase[0]["matched_id"] == "CHEMBL1615382"


def test_official_label_alone_resolves_no_local_subclass() -> None:
    donors = _registry()["ledgers"]["donors"]
    local = [row for row in donors if row["donor_l2_status"] == "local"]
    assert len(local) == 10
    for row in local:
        assert row["donor_official_resolves_local_subclass"] == "NO"
        assert row["donor_official_label"] != row["donor_subclass"]
    donors_by_id = {row["donor_id"]: row for row in donors}
    assert donors_by_id["CHEMBL1615382"]["donor_official_label"].endswith("Enzyme")
    assert donors_by_id["CHEMBL2073691"]["donor_official_label"].endswith("Transporter")


def test_ec_rule_donor_keeps_an_unresolved_identity() -> None:
    donor = _registry()["ec_rule_donor"]
    assert donor["donor_id"] == "CHEMBL5303564"
    assert donor["donor_accession"] == "A0A287BRW8"
    assert donor["donor_taxon"] == "9823"
    assert donor["donor_entry_version"] == "47"
    assert donor["donor_status"] == "requires_review"
    assert donor["donor_official_label"] == ""
    assert donor["donor_official_resolves_local_subclass"] == "NO"
    assert donor["local_evidence_status"] == "LOCAL_WITHOUT_ADDRESSABLE_RULE"
    pairs = [row for row in _pair_rows() if row["matched_id"] == "CHEMBL5303564"]
    assert len(pairs) == 3
    for row in pairs:
        assert row["identity_state"] == "UNRESOLVED"
        assert row["pair_verdict"] == ortho.VERDICT_IDENTITY
        assert row["transfer_decision"] == "PROHIBITED"
        assert row["class_agreement"] == "MISMATCH"


def test_gnrhr_recipients_keep_their_recorded_status() -> None:
    recipients = {row["target_id"]: row for row in _registry()["ledgers"]["recipients"]}
    assert recipients["CHEMBL3988612"]["outcome"] == "HOLD"
    assert recipients["CHEMBL3988612"]["decision"] == "IDENTITY_HOLD"
    for target_id in ("CHEMBL5303550", "CHEMBL5647"):
        assert recipients[target_id]["outcome"] == "HYPOTHESIS_REJECTED"
        assert recipients[target_id]["decision"] == "REJECT_OWNER_TRANSFER"
    for target_id in EXPECTED_ARBITRATION:
        assert recipients[target_id]["arbitration_required"] == "YES"
        assert recipients[target_id]["class_disagreement"] == "YES"
        assert recipients[target_id]["new_concrete_subclass"] == "NO"


def test_twelve_recipients_wait_for_the_14681_parent_verdict() -> None:
    payload = _registry()
    assert payload["shared_with_14681"] == EXPECTED_SHARED_14681
    recipients = {row["target_id"]: row for row in payload["ledgers"]["recipients"]}
    for target_id in EXPECTED_SHARED_14681:
        assert recipients[target_id]["shared_with_14681"] == "YES"
        assert recipients[target_id]["outcome"] == "HOLD"
    shared = [
        row
        for row in payload["ledgers"]["recipients"]
        if row["shared_with_14681"] == "YES"
    ]
    assert len(shared) == 12


def test_arbitration_covers_the_three_class_disagreements() -> None:
    payload = _registry()
    assert payload["arbitration_recipients"] == EXPECTED_ARBITRATION
    pairs = [row for row in _pair_rows() if row["class_agreement"] == "MISMATCH"]
    assert sorted({row["target_id"] for row in pairs}) == [
        "CHEMBL1293301",
        *EXPECTED_ARBITRATION,
    ]
    recipients = {row["target_id"]: row for row in _registry()["ledgers"]["recipients"]}
    assert recipients["CHEMBL1293301"]["arbitration_required"] == "NO"


def test_proposals_and_rejections_keep_their_status() -> None:
    recipients = _registry()["ledgers"]["recipients"]
    pending = [row for row in recipients if row["outcome"] == "PROPOSAL_PENDING"]
    rejected = [row for row in recipients if row["outcome"] == "HYPOTHESIS_REJECTED"]
    assert len(pending) == 15
    assert len(rejected) == 2
    assert all(row["proposed_subclass"] for row in pending)
    assert all(row["new_concrete_subclass"] == "NO" for row in recipients)


def test_permuting_pair_rows_changes_no_verdict() -> None:
    families = ortho.load_family_table(FAMILY_TABLE)
    review = _review()
    pairs = _rows("rf003b-pairs.csv")
    reference = ortho.pair_ledger(pairs, review, families)
    shuffled = list(pairs)
    random.Random(20261220).shuffle(shuffled)
    permuted = ortho.pair_ledger(shuffled, review, families)
    assert permuted == reference


def test_repeating_a_donor_changes_no_verdict() -> None:
    families = ortho.load_family_table(FAMILY_TABLE)
    review = _review()
    pairs = _rows("rf003b-pairs.csv")
    reference = {
        (row["target_id"], row["matched_id"]): row["pair_verdict"]
        for row in ortho.pair_ledger(pairs, review, families)
    }
    repeated = ortho.pair_ledger([*pairs, dict(pairs[0])], review, families)
    verdicts = {
        (row["target_id"], row["matched_id"]): row["pair_verdict"] for row in repeated
    }
    for key, verdict in reference.items():
        assert verdicts[key] == verdict
    assert len(repeated) == len(pairs) + 1


def test_a_conflicting_paralogue_blocks_the_transfer() -> None:
    pair = _base_pair()
    pair["compara"] = "ortholog_many2many"
    pair["one2one"] = "False"
    pair["donor_l2_status"] = "official"
    pair["matched_status"] = "resolved"
    derived = ortho.classify_pair(
        pair,
        recipient_class=pair["matched_class"],
        recipient_family=pair["same_family"],
        alternative_donors=0,
    )
    assert derived["pair_verdict"] == ortho.VERDICT_PARALOGUE
    assert derived["transfer_decision"] == "PROHIBITED"


def test_a_broken_identity_blocks_the_transfer() -> None:
    pair = _base_pair()
    pair["matched_status"] = "requires_review"
    derived = ortho.classify_pair(
        pair,
        recipient_class=pair["matched_class"],
        recipient_family=pair["same_family"],
        alternative_donors=0,
    )
    assert derived["pair_verdict"] == ortho.VERDICT_IDENTITY
    assert derived["identity_state"] == "UNRESOLVED"
    assert derived["transfer_decision"] == "PROHIBITED"


def test_a_family_divergence_blocks_the_transfer() -> None:
    pair = _base_pair()
    pair["donor_l2_status"] = "official"
    pair["matched_status"] = "resolved"
    pair["compara"] = "ortholog_one2one"
    pair["one2one"] = "True"
    pair["donor_function_pmids"] = "1"
    pair["acceptor_function_pmids"] = "2"
    derived = ortho.classify_pair(
        pair,
        recipient_class=pair["matched_class"],
        recipient_family="Belongs to another family entirely",
        alternative_donors=0,
    )
    assert derived["chain_form_agreement"] == "FAMILY_DIVERGENT"
    assert derived["pair_verdict"] == ortho.VERDICT_FORM
    assert derived["transfer_decision"] == "PROHIBITED"


def test_a_confirmed_family_alone_does_not_increase_coverage() -> None:
    pair = _base_pair()
    pair["donor_l2_status"] = "official"
    pair["matched_status"] = "resolved"
    pair["compara"] = "ortholog_one2one"
    pair["one2one"] = "True"
    pair["donor_function_pmids"] = "1"
    pair["acceptor_function_pmids"] = ""
    pair["shared_pfam"] = "PF00001"
    derived = ortho.classify_pair(
        pair,
        recipient_class=pair["matched_class"],
        recipient_family=pair["same_family"],
        alternative_donors=0,
    )
    assert derived["pair_verdict"] == ortho.VERDICT_FUNCTION
    assert derived["transfer_decision"] == "PROHIBITED"
    recipients = _registry()["ledgers"]["recipients"]
    assert sum(int(row["coverage_delta"]) for row in recipients) == 0
    assert sum(1 for row in recipients if row["new_concrete_subclass"] != "NO") == 0


def test_a_name_only_match_is_excluded() -> None:
    pair = _base_pair()
    pair["name"] = "Uncharacterized protein"
    derived = ortho.classify_pair(
        pair,
        recipient_class=pair["matched_class"],
        recipient_family=pair["same_family"],
        alternative_donors=0,
    )
    assert derived["pair_verdict"] == ortho.VERDICT_NAME_ONLY
    assert derived["transfer_decision"] == "PROHIBITED"
    named = [
        row
        for row in _rows("rf003b-pairs.csv")
        if row["name"] == "Uncharacterized protein"
        or "Uncharacterized protein" in row["donor_function"]
    ]
    assert named == []


def test_the_committed_registry_matches_the_module_output() -> None:
    payload, rows = ortho.build_registry(EVIDENCE, FAMILY_TABLE)
    committed = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert payload == committed
    with REGISTRY_CSV.open(encoding="utf-8-sig", newline="") as stream:
        tracked = [dict(row) for row in csv.DictReader(stream)]
    assert rows == tracked


def test_the_registry_is_sorted_and_line_ending_stable() -> None:
    rows = _pair_rows()
    assert rows == sorted(rows, key=lambda row: (row["target_id"], row["matched_id"]))
    for path in (REGISTRY, REGISTRY_CSV):
        raw = path.read_bytes()
        assert b"\r\n" not in raw
        assert raw.endswith(b"\n")
        assert b":\\" not in raw
