"""Replay TC-RF-207 cohort joins and exclusions without approving any form."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from iuphar_target_class.ec_carryover_audit import verify_ec_carryover
from iuphar_target_class.enzyme_activity_audit import compare_publication_scope
from iuphar_target_class.enzyme_activity_cases import NAMED_CASES

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "reports/evidence"
GOLD = EVIDENCE / "target-gold-v13"
FOLDER = EVIDENCE / "14827"
MATRIX = ROOT / "configs/reference/iuphar/v37-subclasses-offline/enzymes.csv"
REGISTRY = GOLD / "rf005a-independent.csv"
META = json.loads((FOLDER / "manifest.json").read_bytes())
Row = dict[str, str]


def _rows(path: Path) -> list[Row]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def _index(rows: list[Row]) -> dict[str, Row]:
    indexed = {r["target_id"]: r for r in rows}
    if "" in indexed or len(indexed) != len(rows):
        raise ValueError("missing or duplicate target")
    return indexed


@pytest.fixture(scope="module")
def cases() -> dict[str, Row]:
    batches = [_rows(f) for f in sorted(FOLDER.glob("batch-*.csv"))]
    assert list(map(len, batches)) == [150] * 6 + [77]
    return _index([row for batch in batches for row in batch])


def _digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _bytes_at_review(path: Path) -> bytes:
    """Verify the updated check and reconstruct the exact predicate audited in #14827."""
    current = path.read_bytes().replace(b"\r\n", b"\n")
    if path != ROOT / "src/iuphar_target_class/enzyme_activity_audit.py":
        return current
    receipt = json.loads((EVIDENCE / "14854/manifest.json").read_bytes())
    assert _digest(current) == receipt["inputs"][path.relative_to(ROOT).as_posix()]
    start = current.index(
        b"    keys = (", current.index(b"def compare_publication_scope(")
    )
    end = current.index(b"def reject_foreign_accession", start)
    historical = "".join(receipt["original_14827"]["predicate"]).encode()
    return current[:start] + historical + current[end:]


def test_snapshot_and_no_write_boundary(cases: dict[str, Row]) -> None:
    assert META["write_allowed"] is False
    assert META["independent_review"] == "NOT_RUN"
    assert META["accepted_for_14661"] == []
    assert (
        META["gold"]
        == json.loads((EVIDENCE / "14830/manifest.json").read_bytes())["inputs"]["gold"]
    )
    assert (
        META["appendix_A"]
        == json.loads((EVIDENCE / "14794/input-manifest.json").read_bytes())[
            "appendix_A"
        ]
    )
    assert META["appendix_A"]["allow_qualification"] is False
    assert set(META["files_sha256_lf"]) == {p.name for p in FOLDER.glob("*.csv")}
    for folder, field in ((ROOT, "source_sha256_lf"), (FOLDER, "files_sha256_lf")):
        for name, expected in META[field].items():
            assert _digest(_bytes_at_review(folder / name)) == expected, name
    for field in ("scope", "affects"):
        assert Counter(r[field] for r in cases.values()) == META[field]
    assert (
        Counter(r["disposition"] for r in cases.values())
        == META["decisions"]
        == {"HOLD": 449, "PRESERVE": 528}
    )


def test_input_union_and_original_operations(cases: dict[str, Row]) -> None:
    appendix = sorted(
        (r for r in cases.values() if r["a_row"]), key=lambda r: int(r["a_row"])
    )
    assert [int(r["a_row"]) for r in appendix] == list(range(1, 255))
    original = "target_id\r\n" + "".join(r["target_id"] + "\r\n" for r in appendix)
    assert (
        _digest(original.encode("utf-8-sig"))
        == META["appendix_A"]["sha256"]["ids-all.csv"]
    )
    assert Counter(r["operation"] for r in appendix) == {
        "parent": 67,
        "subclass": 158,
        "activity_annotation": 11,
        "review_required": 18,
    }
    registry = _index(_rows(REGISTRY))
    ids = {r["target_id"] for r in appendix}
    assert len(registry) == 685 and len(ids & registry.keys()) == 32
    assert {k: r["registry"] for k, r in cases.items() if r["registry"]} == {
        k: r["verdict"] for k, r in registry.items()
    }
    assert (
        len(
            [
                x
                for x in registry.values()
                if x["gold_parent"] in {"Enzyme", "Transporter"}
            ]
        )
        == 91
    )
    transferred = {
        r["target_id"] for r in _rows(MATRIX) if r["disposition"] == "transferred_ec"
    }
    assert len(transferred) == 58 and transferred.isdisjoint(ids | registry.keys())
    assert set(cases) == ids | registry.keys() | transferred | {
        n["target_id"] for n in NAMED_CASES
    }
    assert not any(r["operation"] for r in cases.values() if not r["a_row"])


def _matches(row: Row, source: Row) -> bool:
    accession = (
        source.get("accession")
        or source.get("uniprot")
        or source.get("primary_accession")
    )
    return (
        row["target_id"] == source["target_id"]
        and row["accession"] == accession
        and row["taxon"] == (source.get("taxon") or source.get("taxonomy_id"))
        and row["component_id"] == source.get("component_id", row["component_id"])
        and row["description_sha256"] == _digest(row["form"].encode())
    )


def test_sources_and_form_identity(cases: dict[str, Row]) -> None:
    physical = _index(
        [
            r
            for p in (EVIDENCE / "14830").glob("batch-*.csv")
            for r in _rows(p)
            if r["target_id"] in cases
        ]
    )
    paths = {r["source"] for r in cases.values()}
    by_name = {
        name: _index(_rows(MATRIX if name == MATRIX.name else GOLD / name))
        for name in paths
    }
    for key, row in cases.items():
        gold = physical[key]
        assert gold["stage"] == "gold" and _matches(row, gold)
        assert row["description_sha256"] == gold["description_sha256"]
        assert _matches(row, by_name[row["source"]][key])
        if row["registry"]:
            record = by_name[REGISTRY.name][key]
            assert _matches(row, record) and record["gold_parent"] == row["gold_class"]
            assert all(
                record[f] for f in ("source", "version", "function", "counterargument")
            )
        assert row["reason"]
        if row["scope"] == "screen":
            assert (
                row["disposition"] == "PRESERVE"
                and row["reason"] == "no_activity_operation"
            )
            assert row["affects"] == "none" and row["gold_ec"] == "unassigned"
            assert row["gold_class"] not in {"Enzyme", "Transporter"}
            assert not re.search(META["description_screen"], row["form"], re.I)
        else:
            assert row["disposition"] == "HOLD" and row["affects"] != "none"
            if row["operation"] in {"parent", "subclass"}:
                assert row["affects"] == row["operation"]


def test_controls_do_not_extend_the_appendix(cases: dict[str, Row]) -> None:
    assert len(NAMED_CASES) == 33
    assert (
        sum(not c["component_id"] for c in NAMED_CASES) == META["bound_from_gold"] == 14
    )
    for n in NAMED_CASES:
        row = cases[n["target_id"]]
        assert row["component_id"] and (
            not n["component_id"] or n["component_id"] == row["component_id"]
        )
        assert row["accession"] == n["accession"] and row["taxon"] == n["taxon"]
        assert row["scope"] == n["group"] and row["role"] == n["role"]
        assert row["source"] == n["source"].split(";")[0]
        assert row["disposition"] == n["decision"] == "HOLD"
        if row["scope"] == "matrix_control":
            assert not row["a_row"] and not row["registry"]


def test_ec_split_does_not_promote_absent_observations(cases: dict[str, Row]) -> None:
    obs = _rows(FOLDER / "observations.csv")
    assert Counter((x["target_id"], x["provider"]) for x in obs) == Counter(
        (k, p) for k in cases for p in ("chembl", "uniprot")
    )
    assert sum(r["availability"] == "present" for r in obs) == 137
    assert sum(bool(r["partial"]) for r in obs) == 17
    for x in obs:
        bound = x["provider"] == "chembl"
        assert x["component_bound"] == x["scope_ok"] == str(int(bound))
        assert x["reaction_scope"] == "unspecified"
        if not bound or cases[x["target_id"]]["gold_ec"] == "unassigned":
            assert x["availability"] == "absent" and x["raw"] == (
                "unknown" if bound else ""
            )
        else:
            assert x["availability"] == "present" and x["raw"] not in ("", "unknown")
        assert x["partial"] == "|".join(c for c in x["raw"].split("|") if "-" in c)


def test_transfers_match_history_and_never_choose_successors(
    cases: dict[str, Row],
) -> None:
    replay = verify_ec_carryover(_rows(MATRIX), _rows(GOLD / "rf005c-remaining.csv"))
    assert META["history"] == replay["history_version"]
    assert {k for k, v in cases.items() if v["scope"] == "transfer"} == replay[
        "cases"
    ].keys()
    expected = []
    for key, case in replay["cases"].items():
        for item in case["history"]:
            assert item["selected_successor"] is None
            expected.append(
                {
                    "target_id": key,
                    "original": item["original"],
                    "source": item["url"],
                    "candidates": "|".join(r["code"] for r in item["successors"]),
                    "conditional_sources": str(case["reporting_sources"]),
                    "conditional_status": case["conditional"]["status"],
                    "decision": "HOLD",
                }
            )
    assert len(expected) == 61
    assert _rows(FOLDER / "history.csv") == sorted(
        expected, key=lambda r: r["target_id"]
    )


@pytest.mark.parametrize(
    "field", ["accession", "component_id", "taxon", "target_id", "form"]
)
def test_partner_or_alternative_form_rejected(
    cases: dict[str, Row], field: str
) -> None:
    alpha = cases["CHEMBL5725113"]
    beta = cases["CHEMBL6067175"]
    new = beta[field] if field != "taxon" else cases["CHEMBL3708161"][field]
    assert _matches(alpha, alpha)
    assert not _matches({**alpha, field: new}, alpha)
    with pytest.raises(ValueError, match="duplicate"):
        _index([alpha, alpha])


def test_bound_complex_is_not_a_subunit_assay(cases: dict[str, Row]) -> None:
    row = cases["CHEMBL4105969"]
    assert row["reason"] == "complex_only"
    identity = {
        key: row[key] for key in ("target_id", "accession", "component_id", "taxon")
    }
    source = {
        "target_id": row["target_id"],
        "accession": row["accession"],
        "primary_component_id": row["component_id"],
        "taxonomy_id": row["taxon"],
        "provider": "chembl",
        "component_bound": True,
        "reaction_scope": "complex",
    }
    identity["component_form"] = row["form"]
    result = compare_publication_scope(source, identity, identity)
    assert result["scope_ok"] and not result["proves_subunit_catalysis"]
    probe = {**source, "reaction_scope": "subunit"}
    assert compare_publication_scope(probe, identity, identity)[
        "proves_subunit_catalysis"
    ]
    other = {**identity, "accession": cases["CHEMBL3708161"]["accession"]}
    assert not compare_publication_scope(probe, identity, other)[
        "proves_subunit_catalysis"
    ]
    assert not compare_publication_scope(
        {**probe, "accession": other["accession"]}, identity, identity
    )["scope_ok"]
