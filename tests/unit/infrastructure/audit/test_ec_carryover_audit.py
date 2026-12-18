"""Replay the real screen and exercise count-preserving drift."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from bioetl.infrastructure.audit.ec_carryover_audit import (
    classify_token,
    replacement_decision,
    same_reaction_labels,
    top_groups,
    transition_table,
    unbound_source_replay,
    verify_ec_carryover,
)

pytestmark = pytest.mark.unit

_CONFLICT_INCOMPLETE = "CHEMBL4523236"
_CONFLICT_SPLIT = "CHEMBL6066487"
_ONE_SOURCE = "CHEMBL4879474"


def _ec(*levels: int) -> str:
    return ".".join(str(level) for level in levels)


def _read(file: str) -> list[dict[str, str]]:
    with Path(file).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture
def inputs() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    return (
        _read("configs/reference/iuphar/v37-subclasses-offline/enzymes.csv"),
        _read("reports/evidence/target-gold-v13/rf005c-remaining.csv"),
    )


def test_replay(inputs: tuple[list[dict[str, str]], list[dict[str, str]]]) -> None:
    result = verify_ec_carryover(*inputs)
    assert result["status"] == "BLOCKED" and result["ec"] == 58
    assert result["dual_source_single_group"] == 55
    assert result["one_source"] == [_ONE_SOURCE]
    assert result["gold_comparison"] == "BLOCKED"
    assert result["write_allowed"] is False
    assert result["cases"][_ONE_SOURCE]["valid_codes"]["uniprot"] == []
    assert result["cases"][_ONE_SOURCE]["original_tokens"]["component_ec"] == _ec(
        3, 6, 4, 12
    )
    assert result["cases"][_ONE_SOURCE]["original_tokens"]["reaction_ec"] == ""
    assert len(result["cases"][_CONFLICT_SPLIT]["history"]) == 2
    assert result["cases"][_CONFLICT_INCOMPLETE]["conditional_label"] is None
    assert "3.1.-.-" in result["cases"][_CONFLICT_INCOMPLETE]["input"]["component_ec"]
    assert result["dropped_source_probe"]["before"] == 2
    assert result["dropped_source_probe"]["after"] == 1
    assert result["dropped_source_probe"]["status_after"] == "single_group"
    assert result == verify_ec_carryover(reversed(inputs[0]), reversed(inputs[1]))
    for case in result["cases"].values():
        assert case["write_allowed"] is False
        assert case["final_subclass"] is None
        assert case["original_tokens"]["component_ec"] == case["input"]["component_ec"]
        assert case["original_tokens"]["reaction_ec"] == case["input"]["reaction_ec"]
        assert all(item["decision"] == "HOLD" for item in case["token_outcomes"])
        assert all(
            item["selected_successor"] is None for item in case["token_outcomes"]
        )


def test_transition_table_holds_branching_transfers() -> None:
    table = {row["original"]: row for row in transition_table()}
    assert set(table) == {_ec(3, 6, 4, 10), _ec(3, 6, 4, 12), _ec(3, 6, 4, 13)}
    single = table[_ec(3, 6, 4, 10)]
    assert single["direction_required"] is False
    assert [item["code"] for item in single["successors"]] == [_ec(5, 6, 1, 10)]
    dna = table[_ec(3, 6, 4, 12)]
    assert dna["direction_required"] is True
    assert [item["direction"] for item in dna["successors"]] == ["5'-3'", "3'-5'"]
    rna = table[_ec(3, 6, 4, 13)]
    assert [item["code"] for item in rna["successors"]] == [
        _ec(5, 6, 2, 5),
        _ec(5, 6, 2, 6),
        _ec(5, 6, 2, 7),
    ]
    assert rna["url_status"] == "not_found"
    assert all(row["decision"] == "HOLD" for row in table.values())
    assert all(row["selected_successor"] is None for row in table.values())


def test_token_classes_and_seven_top_groups() -> None:
    active = classify_token(_ec(1, 1, 1, 1))
    incomplete = classify_token("3.1.-.-")
    transferred = classify_token(_ec(3, 6, 4, 12))
    deleted = classify_token(_ec(3, 6, 4, 11))
    assert active["decision"] == "OBSERVED" and active["top_group"] == 1
    assert incomplete["incomplete"] is True and incomplete["decision"] == "HOLD"
    assert transferred["transferred"] is True
    assert transferred["selected_successor"] is None
    assert deleted["transferred"] is False
    assert top_groups([_ec(group, 1, 1, 1) for group in range(1, 8)]) == set(
        range(1, 8)
    )


def test_old_and_successor_are_not_multifunctional() -> None:
    outcome = same_reaction_labels(_ec(3, 6, 4, 10), _ec(5, 6, 1, 10))
    assert outcome["multifunctional"] is False
    assert outcome["label"] != "Multifunctional"


def test_unbound_and_non_catalytic_do_not_write(
    inputs: tuple[list[dict[str, str]], list[dict[str, str]]],
) -> None:
    row = next(item for item in inputs[0] if item["target_id"] == _ONE_SOURCE)
    unbound = unbound_source_replay(row)
    assert unbound["write_allowed"] is False
    refused = replacement_decision(catalytic=False, history_hit=True)
    assert refused["write_allowed"] is False
    assert refused["selected_successor"] is None
    assert refused["decision"] == "HOLD"


@pytest.mark.parametrize(
    "change", ["identity", "duplicate", "remaining", "token", "label", "source"]
)
def test_drift(
    inputs: tuple[list[dict[str, str]], list[dict[str, str]]], change: str
) -> None:
    screen, gaps = inputs
    row = next(item for item in screen if item["target_id"] == _ONE_SOURCE)
    if change == "duplicate":
        row["target_id"] = _CONFLICT_SPLIT
    if change == "identity":
        row["accession"] = ""
    if change == "remaining":
        gaps[0]["target_id"] = row["target_id"]
    if change == "token":
        row["component_ec"] = _ec(3, 6, 4, 13)
    if change == "label":
        row["label"] = "Transferase"
    if change == "source":
        row["reaction_ec"] = row["component_ec"]
    with pytest.raises(ValueError):
        verify_ec_carryover(screen, gaps)
