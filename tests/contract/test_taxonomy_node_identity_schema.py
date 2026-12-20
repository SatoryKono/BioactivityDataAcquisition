"""RF-213 identity syntax stays separate from node assignment and graph changes."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

ROOT = Path(__file__).resolve().parents[2]
PACKET = ROOT / "reports/evidence/14849"
SCHEMA = json.loads((PACKET / "node-id.schema.json").read_bytes())
CASES = json.loads((PACKET / "cases.json").read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)


def test_schema_is_versioned_and_pinned() -> None:
    Draft202012Validator.check_schema(SCHEMA)
    passport = json.loads((PACKET / "passport.json").read_bytes())
    assert passport["schema"] == SCHEMA["$id"] == "urn:bioetl:taxonomy:node-id:1"
    assert passport["release"] == "2026.3.1"
    assert len(CASES) == passport["cases"] == 36
    assert len({json.dumps(row["id"]) for row in CASES}) == len(CASES)
    assert sum(row["valid"] for row in CASES) == passport["accepted"] == 15
    assert passport["rejected"] == len(CASES) - passport["accepted"]
    assert passport["unresolved"] == []
    assert passport["issue"] == 14849
    assert set(passport["sha256"]) == {
        "src/iuphar_target_class/gtopdb_2026_3_1.py",
        "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv",
        "reports/quality/taxonomy_family_audit.csv",
        "reports/evidence/14849/node-id.schema.json",
        "reports/evidence/14849/cases.json",
    }
    for path, expected in passport["sha256"].items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("case", CASES, ids=[f"id-{n}" for n in range(len(CASES))])
def test_schema_verdict(case: dict[str, object]) -> None:
    assert case["reason"]
    assert VALIDATOR.is_valid(case["id"]) is case["valid"]


def test_release_namespaces_are_disjoint() -> None:
    official = {str(family_id) for family_id, _, _ in FAMILY_ROWS}
    with (ROOT / "reports/quality/taxonomy_family_audit.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        auxiliary = {
            row["family_id"]
            for row in csv.DictReader(stream)
            if row["status"] == "AUX_ONLY"
        }
    with (
        ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
    ).open(encoding="utf-8-sig", newline="") as stream:
        composite = {
            row["family_id"]
            for row in csv.DictReader(stream)
            if "-" in row["family_id"]
        }
    assert not official.intersection(auxiliary)
    assert len(auxiliary) == 4 and len(composite) == 7
    assert {"863", "1132", "1134"} <= official
    assert set(SCHEMA["oneOf"][1]["enum"]) == {
        f"iuphar.family.aux:{key}" for key in auxiliary
    }
    assert set(SCHEMA["oneOf"][2]["enum"]) == {
        f"iuphar.family.composite:{key}" for key in composite
    }
    for key in auxiliary | composite:
        assert not VALIDATOR.is_valid(f"gtopdb.family:{key}")


@pytest.mark.parametrize("suffix", [" ", "\r", "\n", ".1", ":label", "/name"])
def test_trailing_label_or_version_is_never_part_of_the_key(suffix: str) -> None:
    for case in CASES:
        if case["valid"]:
            assert not VALIDATOR.is_valid(case["id"] + suffix)
