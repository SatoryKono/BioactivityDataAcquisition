"""Validate the RF-116 technical replay without granting a release."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
INPUTS = json.loads((EVIDENCE / "14794/input-manifest.json").read_bytes())
RUN = json.loads((EVIDENCE / "14795/run.json").read_bytes())
SHA = re.compile("[a-f0-9]{64}")
GROUPS = {
    "LABEL_BYPASS": 90,
    "RECONSTRUCTED_103": 103,
    "LABEL_DENIED": 883,
    "REDUCED_FIELDS": 6,
}


def _rows(path: str) -> list[dict[str, str]]:
    with (EVIDENCE / path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _indexed(rows):
    result = {r["target_id"]: r for r in rows}
    assert all(result) and len(result) == len(rows)
    return result


def test_non_admission_and_versions():
    assert RUN["decision"] == "NO-GO"
    assert (
        RUN["qualified"]
        is RUN["release_authorized"]
        is RUN["independent_reference"]
        is False
    )
    assert RUN["production_writes"] == 0
    assert RUN["versions"] == INPUTS["versions"]
    assert RUN["physical"] == {
        "paths": INPUTS["paths"][4:],
        "checks": 772,
        "completed": 0,
        "reason": "NOT_RUN_RF112",
    }
    assert RUN["panel"] == {
        "originals": 1082,
        "unbound_compact_rejected": 6,
        "substitutions": 193,
        "synthetic_only": 103,
        "other_negative": 883,
        "additional_mutations": 2152,
    }
    files = {
        f"reports/evidence/14795/{name}.csv"
        for name in ("copies", "originals", "panel", "rf110")
    }
    hashes = RUN["sha256"]
    assert files <= hashes.keys()
    for file, digest in hashes.items():
        assert SHA.fullmatch(digest)
        # Validator source hashes identify the historical run. They can change later.
        if file.startswith("reports/evidence/"):
            data = (ROOT / file).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(data).hexdigest() == digest, file


def _check_mass(originals, copies):
    gold = _indexed(originals)
    assert len(gold) == 9142
    key_bytes = "".join(k + "\n" for k in sorted(gold)).encode()
    assert (
        hashlib.sha256(key_bytes).hexdigest()
        == INPUTS["versions"]["gold"]["sorted_target_id_lf_sha256"]
    )
    assert all(
        r["result"] == "111" and SHA.fullmatch(r["projection"]) for r in gold.values()
    )
    expected = {
        k: g for g, data in INPUTS["mass_test"]["groups"].items() for k in data["ids"]
    }
    changed = _indexed(copies)
    assert len(expected) == 3894 and expected.keys() == changed.keys() <= gold.keys()
    assert Counter(expected.values()) == {
        "Other Protein Target": 2040,
        "Receptor": 1429,
        "Ion Channel": 425,
    }
    for k, r in changed.items():
        assert r["working"] == expected[k]
        assert r["before"] == (
            "101" if expected[k] == "Other Protein Target" else "000"
        )
        assert r["after"] == "000" and r["reason"] == "unsupported_Hydrolase"
        assert SHA.fullmatch(r["copy"]) and gold[k]["projection"] != r["copy"]
    assert sum(x["historical"] != x["working"] for x in copies) == 23


def test_mass_controls_protect_the_full_key_set_and_every_copy():
    gold = _rows("14795/originals.csv")
    copies = _rows("14795/copies.csv")
    _check_mass(gold, copies)
    first = copies[0]
    for patch in (
        {"after": "001"},
        {"target_id": copies[1]["target_id"]},
        {"copy": _indexed(gold)[first["target_id"]]["projection"]},
    ):
        with pytest.raises(AssertionError):
            _check_mass(gold, [{**first, **patch}, *copies[1:]])
    with pytest.raises(AssertionError):
        _check_mass(gold[1:], copies)


def _check_panel(rows):
    panel = _indexed(rows)
    sources = _indexed(
        [r for r in _rows("14801/scenarios.csv") if r["group"] in GROUPS]
    )
    required = {r["target_id"]: r["scenario_id"] for r in INPUTS["cases"]}
    other = set(INPUTS["legacy_negative_controls"]["ids"])
    controls = set(INPUTS["original_only"]["ids"])
    assert len(required) == 193 and len(other) == 883 and len(controls) == 6
    assert panel.keys() == sources.keys() == required.keys() | other | controls
    assert Counter(r["group"] for r in rows) == GROUPS
    for key, r in panel.items():
        assert all(r[k] == sources[key][k] for k in ("case_id", "group", "mutation"))
        assert SHA.fullmatch(r["control"])
        assert r["rf112"] == ("NOT_RUN" if key in required else "")
        if key in required:
            assert required[key] == r["case_id"]
        if key in controls:
            assert (
                r["control_result"] == "1110" and r["outcome"] == "COMPACT_REQUIRES_PIN"
            )
            assert not any(
                r[k] or r[k + "_result"] for k in ("probe", "mixed", "unknown")
            )
            continue
        assert r["control_result"] == "1111"
        assert (
            r["outcome"]
            == {
                "remove_support": "MISSING_SUPPORT",
                "unbound_label_only": "UNBOUND_LABEL",
            }[r["mutation"]]
        )
        digests = {r[x] for x in ("control", "probe", "mixed", "unknown")}
        assert len(digests) == 4 and all(SHA.fullmatch(d) for d in digests)
        assert all(r[k + "_result"] == "0000" for k in ("probe", "mixed", "unknown"))
    assert sum(r["mutation"] == "remove_support" for r in rows) == 25


def test_l2c_rejects_incomplete_or_misrepresented_evidence():
    rows = _rows("14795/panel.csv")
    _check_panel(rows)
    for malformed in (
        [x for x in rows if x["group"] != "RECONSTRUCTED_103"],
        [{**r, "rf112": "REJECTED"} if r["rf112"] else r for r in rows],
        [{**r, "control_result": "1111"} for r in rows],
        [{**r, "probe_result": "1000"} if r["probe"] else r for r in rows],
    ):
        with pytest.raises(AssertionError):
            _check_panel(malformed)


def test_rf110_evidence_changes_are_explicit():
    archive = _indexed(
        [r for r in _rows("14801/scenarios.csv") if r["group"] in GROUPS]
    )
    comparison = _indexed(_rows("14795/rf110.csv"))
    assert comparison.keys() == archive.keys()
    for k, r in comparison.items():
        assert r["rf110"] == archive[k]["original"]
        assert SHA.fullmatch(r["row"])
        assert {r["ec"], r["subclass"]} <= {"0", "1"}
        assert r["refs"] == "1" and r["row"] != r["rf110"]
        assert SHA.fullmatch(r["aligned"])
        assert (r["aligned"] != r["rf110"]) == (r["ec"] == "1" or r["subclass"] == "1")
    assert sum(r["ec"] == "1" for r in comparison.values()) == 249
    assert sum(r["subclass"] == "1" for r in comparison.values()) == 233
