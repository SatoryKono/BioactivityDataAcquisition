"""Recheck RF-215 subject identity and role eligibility, without profile writes."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from iuphar_target_class.review_sources import read_review_source

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "reports/evidence/14830"
META = json.loads((FOLDER / "manifest.json").read_bytes())
Row = dict[str, str]
Subject = tuple[str, str, str, str, str]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _read(path: Path) -> list[Row]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def _subject(row: Row) -> Subject:
    return (
        row["target_id"],
        row["component_id"],
        row["accession"],
        row["taxon"],
        row["description_sha256"],
    )


def _group(rows: list[Row]) -> dict[str, list[Row]]:
    by_id = defaultdict(list)
    seen = set()
    for row in rows:
        key = _subject(row)
        if key in seen:
            raise ValueError("duplicate input")
        seen.add(key)
        by_id[row["target_id"]].append(row)
    return dict(by_id)


def _decision(group: list[Row]) -> str:
    """An EC observation, an official subgroup and a target name confer no role."""
    if len(group) > 1:
        return "MULTIPLE_COMPONENTS"
    row = group[0]
    if not row["component_id"]:
        return "NO_COMPONENT"
    if row["stage"] == "bronze":
        return "BRONZE_ONLY"
    flags = set(row["flags"].split("|"))
    for flag, reason in (
        ("species_group", "TAXON_GROUP"),
        ("hold_screen", "REVIEW_HOLD"),
        ("ec_unbound", "INCOMPLETE_BINDING"),
        ("subclass_unbound", "INCOMPLETE_BINDING"),
        ("subgroup", "SUBGROUP_ONLY"),
    ):
        if flag in flags:
            return reason
    return "NO_ROLE_REVIEW"


def _verify_group(group: list[Row]) -> None:
    assert {r["reason"] for r in group} == {_decision(group)}
    assert (
        len(
            {
                (r["record"], r["target_id"], r["taxon"], r["stage"], r["flags"])
                for r in group
            }
        )
        == 1
    )
    for row in group:
        assert row["target_id"].startswith("CHEMBL") and int(row["taxon"]) > 0
        if row["component_id"]:
            assert int(row["component_id"]) > 0 and row["accession"]
            assert len(bytes.fromhex(row["description_sha256"])) == 32
        else:
            assert not row["accession"] and not row["description_sha256"]


def _all_rows() -> list[Row]:
    bronze = _read(ROOT / META["inputs"]["bronze"]["manifest"])
    assert len(bronze) == len(META["packets"]) == 12
    rows = []
    for record, packet in zip(bronze, META["packets"], strict=True):
        assert record["batch_id"] == packet["source_batch"]
        path = FOLDER / packet["file"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == packet["sha256"]
        batch = _read(path)
        assert len(batch) == packet["rows"]
        assert len({r["target_id"] for r in batch}) == packet["targets"]
        assert {int(r["record"]) for r in batch} == set(range(1, packet["targets"] + 1))
        rows.extend(batch)
    return rows


def test_source_sets_and_withheld_decisions() -> None:
    for file, sha in META["source_sha256"].items():
        assert hashlib.sha256(read_review_source(ROOT, file, sha)).hexdigest() == sha
    assert META["decision"] == "WITHHOLD_ROLE" and not META["production_admitted"]
    assert META["unaccounted_ids"] == []
    rows = _all_rows()
    groups = _group(rows)
    assert len(rows) == 11057 and len(groups) == 11055
    for group in groups.values():
        _verify_group(group)
    assert Counter(_decision(g) for g in groups.values()) == META["dispositions"]
    flags = Counter(f for g in groups.values() for f in g[0]["flags"].split("|") if f)
    assert flags == META["flags"]
    assert flags["subgroup"] == 848
    assert Counter(
        g[0]["reason"] for g in groups.values() if "species_group" in g[0]["flags"]
    ) == {"BRONZE_ONLY": 4, "MULTIPLE_COMPONENTS": 1, "TAXON_GROUP": 19}
    order = ("bronze", "silver", "gold")
    for index, stage in enumerate(order):
        ids = sorted(key for key, g in groups.items() if g[0]["stage"] in order[index:])
        entry = META["inputs"][stage]
        assert len(ids) == entry["rows"]
        assert _hash("".join(k + "\n" for k in ids)) == entry["sorted_ids_lf"]


def test_component_examples_match_complete_records_in_either_order() -> None:
    rows = _all_rows()
    for groups in (_group(rows), _group(rows[::-1])):
        for key, example in META["examples"].items():
            group = groups[key]
            expected = {
                (key, str(cid), acc, str(example["taxon"]), _hash(desc))
                for cid, acc, desc in example["components"]
            }
            assert {_subject(r) for r in group if r["component_id"]} == expected
            assert _decision(group) == example["result"]
        assert {r["component_id"] for r in groups["CHEMBL3390824"]} == {
            "9735",
            "9736",
            "9737",
        }
        assert groups["CHEMBL5725163"][0]["reason"] == "REVIEW_HOLD"


def test_ambiguous_components_cannot_be_flattened_or_repeated() -> None:
    group = _group(_all_rows())["CHEMBL3390824"]
    with pytest.raises(AssertionError):
        _verify_group(group[:1])
    with pytest.raises(ValueError, match="duplicate input"):
        _group([*group, group[1]])
    with pytest.raises(AssertionError):
        _verify_group([{**r, "reason": "APPROVED"} for r in group])


def test_role_control_is_keyed_by_subject_and_version() -> None:
    """Synthetic controls. The component description alone is not an approved form."""
    groups = _group(_all_rows())
    row = groups["CHEMBL4101"][0]
    component = ("component", *_subject(row), "synthetic-isoform-A", "test-v1")
    repeated_accession = ("component", row["target_id"], "second", *component[3:])
    complex_key = ("complex", row["target_id"], "synthetic-complex", "test-v1")
    controls = [
        (component, "catalytic", "source-1"),
        (component, "regulatory", "source-2"),
        (repeated_accession, "auxiliary", "source-3"),
        (complex_key, "binding", "source-4"),
    ]

    def aggregate(
        observations: list[tuple[tuple[str, ...], str, str]],
    ) -> dict[tuple[tuple[str, ...], str], set[str]]:
        result = defaultdict(set)
        for subject, role, source in observations:
            result[subject, role].add(source)
        return dict(result)

    bindings = aggregate(controls)
    assert len(bindings) == 4
    assert bindings == aggregate([*controls[::-1], controls[0]])
    changed = aggregate([*controls, (component, "catalytic", "source-5")])
    assert changed == {**bindings, (component, "catalytic"): {"source-1", "source-5"}}
    for index, new in enumerate(
        (
            "complex",
            "other-target",
            "other-component",
            "other-accession",
            "other-taxon",
            "different-description",
            "fragment",
            "test-v2",
        )
    ):
        key = (*component[:index], new, *component[index + 1 :])
        assert (key, "catalytic") not in bindings
    assert (complex_key, "catalytic") not in bindings
    assert (repeated_accession, "binding") not in bindings
