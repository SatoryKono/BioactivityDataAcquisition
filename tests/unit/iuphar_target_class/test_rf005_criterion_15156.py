"""Reproduce the owner-approved RF-005 cohort definition from frozen evidence."""

import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence/15156/replacement-criterion-v1"
PROPOSAL = EVIDENCE / "proposal-manifest.json"
PUBLICATION = EVIDENCE / "publication-manifest.json"

pytestmark = pytest.mark.unit


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ids_digest(rows: list[dict[str, str]]) -> str:
    ids = sorted(row["target_id"] for row in rows)
    assert len(ids) == len(set(ids))
    return hashlib.sha256("".join(f"{key}\n" for key in ids).encode()).hexdigest()


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def _verify_population(
    rows: list[dict[str, str]], receipt: dict[str, str | int]
) -> None:
    """Recreate the exact published CSV bytes and its ordered key digest."""
    assert len(rows) == receipt["rows"]
    assert _ids_digest(rows) == receipt["ids_sha256_lf"]
    result = io.StringIO(newline="")
    writer = csv.DictWriter(result, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: row["target_id"]))
    output = EVIDENCE / str(receipt["file"])
    assert result.getvalue().encode() == output.read_bytes()
    assert _digest(output) == receipt["file_sha256"]


def test_rf005_criterion_frozen_source_population() -> None:
    publication = json.loads(PUBLICATION.read_bytes())
    proposal = json.loads(PROPOSAL.read_bytes())
    assert publication["approved_proposal_sha256"] == _digest(PROPOSAL)
    assert publication["owner_approved_replacement"] is True
    for source, sha in proposal["source_files"].items():
        mapped = publication["source_copies"].get(source, source)
        assert _digest(ROOT / mapped) == sha
    assert proposal["historical_rf005_505"]["status"] == (
        "ORIGINAL_FULL_ID_MANIFEST_UNAVAILABLE"
    )
    assert not publication["runtime_qualification_established"]


def test_rf005_gold_and_silver_cohort_membership() -> None:
    proposal = json.loads(PROPOSAL.read_bytes())
    populations = proposal["populations"]
    passport = json.loads((ROOT / "reports/evidence/15101/passport.json").read_bytes())
    regression = _rows(ROOT / "reports/evidence/15101/regression.csv")
    silver_only = _rows(EVIDENCE / "source-copies/silver-only-1572.csv")
    gold_missing = [row for row in regression if not row["class_before"]]
    gold_filled = [
        row for row in gold_missing if row["class_after"] and row["subclass_after"]
    ]
    gold_remaining = [row for row in gold_missing if not row["class_after"]]
    silver_missing = [row for row in silver_only if not row["target_working_subclass"]]
    silver_both_missing = [row for row in silver_missing if not row["effective_class"]]
    no_components = [
        row
        for row in silver_missing
        if not row["component_id"] and not row["component_accessions"]
    ]

    _verify_population(gold_missing, populations["gold_missing_before_15101"])
    _verify_population(gold_filled, populations["gold_parent_and_array_added_22"])
    _verify_population(gold_remaining, populations["gold_remaining_21"])
    _verify_population(silver_missing, populations["silver_only_scalar_missing_431"])
    _verify_population(silver_both_missing, populations["silver_only_missing_both_401"])
    _verify_population(no_components, populations["silver_only_no_component_2"])

    assert _ids_digest(regression) == passport["source_gold"]["sorted_ids_lf"]
    assert (
        _ids_digest(regression + silver_only)
        == passport["source_silver"]["sorted_ids_lf"]
    )
    assert len(silver_only) == populations["silver_only_1572"]["rows"]
    assert _ids_digest(silver_only) == populations["silver_only_1572"]["ids_sha256_lf"]
    assert {row["target_id"] for row in gold_remaining} == set(
        passport["remaining_ids"]
    )
    assert {row["target_id"] for row in no_components} == {
        "CHEMBL5500294",
        "CHEMBL5500295",
    }
    for layer, rows in (("gold", gold_remaining), ("silver", silver_only)):
        early_readback = _rows(
            EVIDENCE / f"source-copies/rf005-physical-{layer}-{len(rows)}.csv"
        )
        assert _ids_digest(early_readback) == _ids_digest(rows)
