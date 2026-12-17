"""RF-004b.1 — local vocabulary and review scope for Other Protein Target."""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_BY_ID,
    LOCAL_OTHER_PROTEIN_LABELS,
    OPT_LABELS_SHA256,
    canonical_other_protein_label,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_ROOT = Path(__file__).resolve().parents[2] / "reports/evidence/target-gold-v13"


def _csv(name: str, digest: str) -> list[dict[str, str]]:
    source = _ROOT / name
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    with source.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _keys_digest(keys: set[str]) -> str:
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(keys)).encode()
    ).hexdigest()


def test_canonical_labels_match_the_approved_vocabulary() -> None:
    rows = _csv("rf001b-vocabulary.csv", OPT_LABELS_SHA256)
    approved = [row for row in rows if row["recommendation"] == "PROPOSE"]
    assert len(rows) == 59
    assert len(approved) == 58
    assert len(LOCAL_OTHER_PROTEIN_LABELS) == 57
    assert LOCAL_OTHER_PROTEIN_LABELS == {
        row["proposed_local_label"] for row in approved
    }
    for row in approved:
        assert row["parent"] == "Other Protein Target"
        assert row["inclusion"] and row["exclusions"]
        assert (
            canonical_other_protein_label(row["input_label"])
            == row["proposed_local_label"]
        )


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "CCN",
        "Cyclins (CCN) binding",
        "cyclins",
        "Other protein targets",
        "949",
        "Other immune checkpoint proteins",
        "Cyclin-dependent kinases",
    ],
)
def test_alias_is_exact_and_never_assigns_an_official_family(value: str | None) -> None:
    assert canonical_other_protein_label(value) is None
    assert canonical_other_protein_label("Cyclins (CCN)") == "Cyclins"
    assert FAMILY_SUBCLASS_BY_ID["949"] == "Other Protein"
    assert LOCAL_OTHER_PROTEIN_LABELS.isdisjoint(FAMILY_SUBCLASS_BY_ID.values())


def _ledger(code: str) -> dict[str, dict[str, str]]:
    summary = json.loads((_ROOT / f"rf{code}-review.json").read_bytes())
    rows = _csv(f"rf{code}-review.csv", summary["ledger_sha256"])
    by_id = {row["target_id"]: row for row in rows}
    assert len(rows) == len(by_id)
    assert _keys_digest(set(by_id)) == summary["sorted_target_id_lf_sha256"]
    return by_id


def test_review_sets_do_not_grant_assignments() -> None:
    first = _ledger("001b")
    assert Counter(r["ai_review"] for r in first.values()) == {
        "LOCAL_PROPOSAL": 249,
        "MEMBERSHIP_ONLY": 108,
        "CHECK_PROJECTION": 6,
        "HOLD_CATALOG": 11,
        "HOLD_CONFLICT": 3,
        "HOLD_CATEGORY": 2,
        "HOLD_ROLE": 1,
    }
    prior = {key for key, row in first.items() if row["prior_user_proposal"]}
    assert prior == {
        "CHEMBL1250349",
        "CHEMBL2311237",
        "CHEMBL4630804",
        "CHEMBL4680035",
        "CHEMBL5045",
    }
    for key in prior:
        row = first[key]
        assert row["ai_review"] == "LOCAL_PROPOSAL"
        assert row["prior_user_proposal"] == row["proposed_local_label"]
        assert row["proposed_local_label"] in LOCAL_OTHER_PROTEIN_LABELS
        assert not row["human_verdict"]


def test_gold_v13_other_protein_partition_and_later_holds() -> None:
    seen = set(_ledger("001b"))
    proposals: set[str] = set()
    for suffix in "abcdefgh":
        rows = _ledger("002" + suffix)
        assert seen.isdisjoint(rows)
        seen.update(rows)
        for target, row in rows.items():
            assert not row["human_approval"]
            if label := row["proposed_local_subclass"]:
                assert label in LOCAL_OTHER_PROTEIN_LABELS
                proposals.add(target)
    assert len(seen) == 2648
    assert (
        _keys_digest(seen)
        == "4d59f4fba96101b75a97e7754c0fc0e35c65b9d7c7299f9622682cc3438f29db"
    )
    audit = json.loads((_ROOT / "rf002e-review.json").read_bytes())["audit"]
    holds = audit["prior_candidate_holds"]
    assert holds["status"] == "HOLD_SCOPE"
    excluded = set(holds["targets"])
    assert excluded == {"CHEMBL1926493", "CHEMBL2898", "CHEMBL3407"}
    assert excluded <= _ledger("002a").keys()
    assert len(proposals) == 255
    assert len(proposals - excluded) == 252
