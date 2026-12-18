"""Replay the real screen and exercise count-preserving drift."""

import csv
from pathlib import Path
import pytest
from bioetl.infrastructure.audit.ec_carryover_audit import verify_ec_carryover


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
    assert result["one_source"] == ["CHEMBL4879474"]
    assert result["cases"]["CHEMBL4879474"]["valid_codes"]["uniprot"] == []
    assert len(result["cases"]["CHEMBL6066487"]["history"]) == 2
    assert result["cases"]["CHEMBL4523236"]["conditional_label"] is None
    assert result == verify_ec_carryover(reversed(inputs[0]), reversed(inputs[1]))


@pytest.mark.parametrize(
    "change", ["identity", "duplicate", "remaining", "token", "label", "source"]
)
def test_drift(
    inputs: tuple[list[dict[str, str]], list[dict[str, str]]], change: str
) -> None:
    screen, gaps = inputs
    row = next(r for r in screen if r["target_id"] == "CHEMBL4879474")
    if change == "duplicate":
        row["target_id"] = "CHEMBL6066487"
    if change == "identity":
        row["accession"] = ""
    if change == "remaining":
        gaps[0]["target_id"] = row["target_id"]
    if change == "token":
        row["component_ec"] = "3.6.4.13"
    if change == "label":
        row["label"] = "Transferase"
    if change == "source":
        row["reaction_ec"] = row["component_ec"]
    with pytest.raises(ValueError):
        verify_ec_carryover(screen, gaps)
