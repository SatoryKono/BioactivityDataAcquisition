"""Assign a parent class to the 22 subclass-only IDs from the #15051 ledger."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    LOCAL_OTHER_PROTEIN_LABELS,
)
from bioetl.domain.normalization.target_subclass_decision import (
    OFFICIAL_SUBCLASS_CLASSES,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "reports/evidence/15051/assignments.csv"
PACKAGE = ROOT / "reports/evidence/15061"
REPORT = json.loads((PACKAGE / "passport.json").read_bytes())
ENZYME_SUBCLASSES = frozenset(EC_ENZYME_SUBCLASS_LABELS)
ION_CHANNEL_SUBCLASS = "Ligand-gated ion channels"


def digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def key_hash(keys: list[str] | set[str]) -> str:
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(keys)).encode()
    ).hexdigest()


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def keyed(ledger: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    result = {row["target_id"]: row for row in ledger}
    assert len(ledger) == len(result) and all(result)
    return result


def classify(subclass: str) -> tuple[str, str]:
    if subclass in ENZYME_SUBCLASSES:
        return "Enzyme", f"enzyme_subclass|{subclass}|EC_ENZYME_SUBCLASS_LABELS"
    if subclass == ION_CHANNEL_SUBCLASS:
        assert OFFICIAL_SUBCLASS_CLASSES[subclass] == "Ion Channel"
        return (
            "Ion Channel",
            "ion_channel_subclass|Ligand-gated ion channels|OFFICIAL_SUBCLASS_CLASSES",
        )
    assert subclass in LOCAL_OTHER_PROTEIN_LABELS
    return (
        "Other Protein Target",
        f"other_protein_subclass|{subclass}|LOCAL_OTHER_PROTEIN_LABELS",
    )


def source_split() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    ledger = keyed(rows(SOURCE))
    selected = {
        key: row
        for key, row in ledger.items()
        if row["parent"] == "NULL" and row["subclass"]
    }
    neither = {
        key: row
        for key, row in ledger.items()
        if row["parent"] == "NULL" and not row["subclass"]
    }
    return selected, neither


def test_source_passport_and_output_hashes_are_pinned() -> None:
    source_passport = json.loads(
        (ROOT / "reports/evidence/15051/passport.json").read_bytes()
    )
    assert (
        digest(SOURCE.read_bytes())
        == source_passport["output_sha256"]["assignments.csv"]
    )
    assert digest(SOURCE.read_bytes()) == REPORT["source"]["sha256"]
    for name, sha in REPORT["output_sha256"].items():
        assert digest((PACKAGE / name).read_bytes()) == sha
    selected, neither = source_split()
    assert (
        len(selected)
        == REPORT["assigned"]
        == REPORT["source"]["subclass_only_before"]
        == 22
    )
    assert len(neither) == REPORT["neither"] == 21
    assert key_hash(set(selected)) == REPORT["assigned_ids_sha256"]
    assert key_hash(set(neither)) == REPORT["neither_ids_sha256"]
    assert REPORT["issue"] == 15061
    assert REPORT["parent_issue"] == 15051
    assert REPORT["scope"] == "subclass_to_class_only"
    assert REPORT["scientific_accuracy"] == "NOT_ASSESSED"
    assert REPORT["production_writes"] == 0
    assert REPORT["release_authorized"] is False
    assert REPORT["subclasses_unchanged"] is True


def test_twenty_two_ids_receive_canonical_class_without_subclass_change() -> None:
    selected, neither = source_split()
    ledger = keyed(rows(PACKAGE / "assignments.csv"))
    assert set(ledger) == set(selected)
    counts: Counter[str] = Counter()
    for key, source in selected.items():
        row = ledger[key]
        expected_class, expected_basis = classify(source["subclass"])
        assert row["subclass"] == source["subclass"]
        assert row["source_step"] == source["step"]
        assert row["source_basis"] == source["basis"]
        assert row["uniprot"] == source["uniprot"]
        assert (row["class"], row["basis"]) == (expected_class, expected_basis)
        counts[row["class"]] += 1
    assert dict(counts) == REPORT["class_counts"]
    assert counts == Counter(
        {"Enzyme": 14, "Ion Channel": 1, "Other Protein Target": 7}
    )
    source_rows = rows(SOURCE)
    residual_class_and_subclass = sum(
        1 for row in source_rows if row["parent"] != "NULL" and row["subclass"]
    )
    baseline = 5525
    before = baseline + residual_class_and_subclass
    after = before + len(selected)
    assert before == REPORT["source"]["class_and_subclass_before"] == 9099
    assert after == REPORT["class_and_subclass"] == 9121
    assert REPORT["subclass_only"] == 0
    assert REPORT["neither"] == len(neither) == 21
    assert REPORT["denominator"] == 9142
    assert after + REPORT["neither"] == REPORT["denominator"]
    assert all(
        row["parent"] == "NULL" and not row["subclass"] for row in neither.values()
    )


def test_changed_subclass_or_swapped_class_fails() -> None:
    selected, _ = source_split()
    ledger = rows(PACKAGE / "assignments.csv")
    ledger[0]["subclass"] = "Kinase"
    with pytest.raises(AssertionError):
        assert ledger[0]["subclass"] == selected[ledger[0]["target_id"]]["subclass"]
    ledger = rows(PACKAGE / "assignments.csv")
    ledger[0]["class"] = "Other Protein Target"
    with pytest.raises(AssertionError):
        expected_class, _ = classify(ledger[0]["subclass"])
        assert ledger[0]["class"] == expected_class
