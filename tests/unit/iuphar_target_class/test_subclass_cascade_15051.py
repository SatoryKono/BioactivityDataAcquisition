"""Check coverage accounting for the heuristic ledger, never biological accuracy."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.unit.iuphar_target_class import _subclass_cascade_15051 as job

pytestmark = pytest.mark.unit
DATA = job.PACKAGE
REPORT = job.read(DATA / "passport.json")
GAP = {r["target_id"]: r for r in job.rows(job.GAP)}
RULES = job.read(job.RULES)


def keyed(rows):
    result = {r["target_id"]: r for r in rows}
    assert len(rows) == len(result) and all(result)
    return result


def test_files_and_denominator_are_pinned():
    for root, field in ((DATA, "output_sha256"), (job.ROOT, "repo_sha256")):
        for name, sha in REPORT[field].items():
            assert job.digest((root / name).read_bytes().replace(b"\r\n", b"\n")) == sha
    assert (
        job.key_hash(GAP)
        == REPORT["gap_ids_sha256"]
        == job.read(job.ROOT / "14900/classification.json")["remainder"]["ids_sha256"]
    )
    assert REPORT["gold"] == job.read(job.GOLD)["inputs"]["gold"]
    assert REPORT["scope"] == "heuristic_cascade_only"
    assert REPORT["scientific_accuracy"] == "NOT_ASSESSED"
    assert not REPORT["rf112_qualification"] and not REPORT["release_authorized"]
    assert REPORT["production_writes"] == 0


def validate(ledger, regression):
    by_id = keyed(ledger)
    full = keyed(regression)
    assert by_id.keys() == GAP.keys() and len(by_id) == 3617
    assert job.key_hash(full) == REPORT["gold"]["sorted_ids_lf"]
    baseline = full.keys() - by_id.keys()
    assert job.key_hash(baseline) == REPORT["baseline_ids_sha256"]
    assert len(baseline) == 5525
    for k in baseline:
        r = full[k]
        assert r["before"] == r["after"] and r["before"] and r["status"] == "PRESERVED"
    for k, row in by_id.items():
        assert GAP[k]["parent"] == row["parent"]
        hits = row["matched_steps"]
        assert hits == "".join(sorted(set(hits))) and set(hits) <= set("123456")
        if hits:
            assert row["step"] == hits[0]
        elif row["parent"] == "NULL":
            assert row["step"] == "0" and row["basis"] == "NO_PARENT_MODE"
        else:
            mode = REPORT["donor_modes"][row["parent"]]
            assert (row["step"], row["subclass"], row["basis"]) == (
                "7",
                mode["label"],
                mode["pool"],
            )
        if row["step"] in {"1", "5"}:
            donor = row["basis"].split("|")[0]
            assert donor in baseline and full[donor]["before"] == row["subclass"]
        if row["step"] == "0":
            assert not row["subclass"] and full[k]["status"] == "UNASSIGNED"
            assert full[k]["before"] == full[k]["after"]
        else:
            assert row["subclass"] and row["basis"] and full[k]["status"] == "ADDED"
            assert row["subclass"] == full[k]["after"] != full[k]["before"]
    return baseline


def test_first_matching_step_and_row_regression():
    ledger = job.rows(DATA / "assignments.csv")
    baseline = validate(ledger, job.rows(DATA / "regression.csv"))
    counts = Counter(r["step"] for r in ledger)
    assert {str(i): counts[str(i)] for i in range(1, 8)} == REPORT["step_counts"]
    assert (
        Counter(c for r in ledger for c in r["matched_steps"])
        == REPORT["hits_before_priority"]
    )
    added = {r["target_id"] for r in ledger if r["subclass"]}
    assert len(added) == REPORT["added"] >= 3000
    assert job.key_hash(added) == REPORT["added_ids_sha256"]
    assert len(added) + counts["0"] == REPORT["residual"] == 3617
    assert counts["0"] == REPORT["unassigned"]
    assert len(baseline) == REPORT["baseline"]
    assert len(added) - counts["7"] == REPORT["step_1_to_6"]
    total = len(baseline | added)
    assert (
        total == REPORT["coverage_numerator"]
        and total - 8228 == REPORT["delta_to_8228"]
    )
    assert total - counts["7"] == REPORT["before_fallback"]
    assert REPORT["denominator"] == 9142
    assert round(100 * total / 9142, 4) == REPORT["coverage_percent"]
    direct = Counter(
        r["subclass"]
        for r in ledger
        if r["parent"] == "Other Protein Target" and r["matched_steps"]
    )
    mode = REPORT["donor_modes"]["Other Protein Target"]
    assert direct.most_common(1) == [(mode["label"], mode["votes"])]
    assert sum(direct.values()) == mode["n"]


def test_duplicate_wrong_priority_and_changed_donor_fail():
    ledger = job.rows(DATA / "assignments.csv")
    full = job.rows(DATA / "regression.csv")
    with pytest.raises(AssertionError):
        validate([ledger[0], *ledger[:-1]], full)
    first = next(row for row in ledger if len(row["matched_steps"]) > 1)
    step = first["step"]
    first["step"] = first["matched_steps"][1]
    with pytest.raises(AssertionError):
        validate(ledger, full)
    first["step"] = step
    next(row for row in full if row["status"] == "PRESERVED")["after"] = ""
    with pytest.raises(AssertionError):
        validate(ledger, full)


def test_priority_no_feedback_no_parent_and_iea():
    data = {
        "a": {
            "effective_class": "Enzyme",
            "effective_subclasses": '["Hydrolase"]',
            "taxonomy_id": 9606,
            "pref_name": "Donor",
        },
        "b": {
            "effective_class": "Other Protein Target",
            "pref_name": "DONOR",
            "target_ec_numbers": "2.7.1.1",
        },
        "c": {
            "effective_class": "Other Protein Target",
            "pref_name": "Donor fragment",
            "target_ec_numbers": "unknown",
        },
        "d": {"effective_class": None, "target_ec_numbers": "unknown"},
        "e": {"effective_class": None, "target_ec_numbers": "unknown"},
    }
    for row in data.values():
        row.setdefault("pref_name", None)
        row.update(component_descriptions=None, target_component_synonyms=None)
    entry = {
        "uniProtKBCrossReferences": [
            {
                "database": "GO",
                "id": "GO:0004930",
                "properties": [
                    {"key": "GoTerm", "value": "F:GPCR activity"},
                    {"key": "GoEvidenceType", "value": "IEA:test"},
                ],
            }
        ]
    }
    result, modal, _ = job.cascade(
        data,
        {"b", "c", "d", "e"},
        {"e": entry},
        lambda term: {term},
        RULES,
        job.read(job.EC)["rules"]["groups"],
    )
    assert [(r[2], r[3]) for r in result] == [
        ("Hydrolase", 1),
        ("Hydrolase", 7),
        ("", 0),
        ("G protein-coupled receptors", 3),
    ]
    assert result[0][-1] == "12"
    assert modal["Other Protein Target"]["n"] == 1
    assert None not in modal
