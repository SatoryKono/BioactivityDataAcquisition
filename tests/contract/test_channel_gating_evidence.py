"""Verify TC-RF-216 observations and disabled-axis compatibility without network I/O."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV37,
    TargetSchemaV37,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2] / "reports/evidence"
Row = dict[str, Any]


def _load(name: str) -> Row:
    return json.loads((ROOT / name).read_bytes())


def _canonical(item: object) -> str:
    return json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(event: Row) -> str:
    return hashlib.sha256(_canonical(event).encode("utf-8")).hexdigest()


def _index(rows: list[Row], key: str) -> dict[str, Row]:
    result = {r[key]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError(f"duplicate {key}")
    return result


def _read_observations(mapping: Row, subjects: list[Row]) -> dict[str, list[Row]]:
    """Resolve each graph reference back to its observation on the same component."""
    if mapping["axis_enabled"] is not False or mapping["profile_writes"] != 0:
        raise ValueError("profile write")
    if mapping["graph_version"] != "TC-RF-216-local-gating-v1":
        raise ValueError("graph version")
    nodes = _index(mapping["nodes"], "stable_id")
    cases = _index(subjects, "decision_id")
    decisions = _index(mapping["decisions"], "decision_id")
    if cases.keys() != decisions.keys():
        raise ValueError("cohort mismatch")

    result: dict[str, list[Row]] = {}
    for key, row in decisions.items():
        case = cases[key]
        identity = {
            k: v for k, v in case.items() if k not in {"observations", "finding"}
        }
        if identity != {k: v for k, v in row.items() if k not in {"links", "result"}}:
            raise ValueError("subject or scope")
        events = {
            _digest(e): e for e in case["observations"] if e["scope"] == "RESPONSE"
        }
        links = _index(row["links"], "evidence_sha256")
        if events.keys() != links.keys():
            raise ValueError("evidence mismatch")
        if links and (
            row["role"].startswith("AUX") or row["role"] == "FRAGMENT_UNKNOWN"
        ):
            raise ValueError("transfer")
        if row["result"] != ("EXPERIMENT_ONLY" if links else case["finding"]):
            raise ValueError("unsupported decision")
        for digest, link in links.items():
            event = events[digest]
            node = nodes[link["stable_id"]]
            if node["axis"] != "gating" or event["stimuli"] != [node["code"]]:
                raise ValueError("wrong stimulus")
            if event["key"] != key or any(
                link[k] != event[k]
                for k in (
                    "system",
                    "assembly",
                    "logic",
                    "limitation",
                    "readout",
                    "pmid",
                )
            ):
                raise ValueError("observation mismatch")
        result[row["accession"]] = [events[digest] for digest in sorted(links)]
    return result


def test_versions_and_input_integrity() -> None:
    passport = _load("14858/passport.json")
    inventory = _load("14856/inventory.json")
    mapping = _load("14857/mapping.json")
    assert passport["decisions"] == "14857/mapping.json#/decisions"
    assert (
        passport["parent_admitted"] is False and passport["qualification"] == "NOT_RUN"
    )
    assert passport["results"] == {
        "subjects": 83,
        "systems": 7,
        "responses": 8,
        "context_only": 6,
        "no_measurement": 70,
        "both_paths": 4,
        "auxiliary_or_candidate": 18,
        "fragment_unknown": 9,
        "additional_specific_subclasses": 0,
    }
    for doc in (passport, mapping, inventory):
        assert doc["axis_enabled"] is False and doc["profile_writes"] == 0
        assert doc["independent_review"] == "NOT_RUN"
        assert doc["unexamined"] == []
        for name, expected in doc["source_sha256_lf"].items():
            raw = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(raw).hexdigest() == expected, name
    assert passport["graph_version"] == mapping["graph_version"]
    assert (
        passport["inventory_version"]
        == inventory["version"]
        == mapping["inventory_version"]
    )
    assert passport["family_graph"] == mapping["family_graph"] == "2026.3.1"


def test_readback_preserves_form_and_every_independent_response() -> None:
    mapping = _load("14857/mapping.json")
    subjects = _load("14856/inventory.json")["subjects"]
    first = _read_observations(mapping, subjects)
    for key in ("decisions", "nodes"):
        mapping[key].reverse()
    for row in mapping["decisions"]:
        row["links"].reverse()
    for case in subjects:
        case["observations"].reverse()
    second = _read_observations(json.loads(_canonical(mapping)), subjects[::-1])
    assert first == second and len(first) == 83
    observed = {
        (accession, event["stimuli"][0], event["pmid"])
        for accession, events in first.items()
        for event in events
    }
    assert observed == {
        ("Q9R0W5", "bile_acids", "22735174"),
        ("O70212", "5-HT3_agonist", "9463477"),
        ("Q8CFW1", "intracellular_calcium", "19475416"),
        ("Q00194", "cGMP", "9675183"),
        ("P22770", "acetylcholine", "1702646"),
        ("P22770", "nicotine", "1702646"),
        ("P54131", "nicotinic_agonists", "7620615"),
        ("O94886", "patch_suction", "38189136"),
    }
    assert Counter(map(len, first.values())) == {0: 76, 1: 6, 2: 1}
    assert first["Q00194"][0]["assembly"] == "CNGA1_homomer"
    assert all(e["assembly"] == "alpha7_homomer" for e in first["P22770"])
    assert Counter(r["result"] for r in mapping["decisions"]) == {
        "CONTEXT_ONLY": 6,
        "NO_APPLICABLE_MEASUREMENT": 70,
        "EXPERIMENT_ONLY": 7,
    }


def test_no_inference_from_family_priming_or_partner() -> None:
    subjects = _load("14856/inventory.json")["subjects"]
    cases = _index(subjects, "accession")
    observed = _read_observations(_load("14857/mapping.json"), subjects)
    # K2P, Kir, TRP, BK partner, RyR, IP3R, NaX and a fragment.
    for accession in (
        "Q920B6",
        "A0A3L7HHE1",
        "Q6R5A3",
        "Q86W47",
        "P11716",
        "Q8WN95",
        "Q01118",
        "Q8WN72",
    ):
        assert not observed[accession] and cases[accession]["limit"]
    assert cases["Q01118"]["observations"][0]["scope"] == "NEGATIVE"
    assert {e["scope"] for e in cases["P11716"]["observations"]} == {
        "STRUCTURAL",
        "NO_DILATION",
    }
    assert {e["scope"] for e in cases["Q6R5A3"]["observations"]} == {"INDIRECT"}
    excluded = [
        s
        for s in subjects
        if s["role"].startswith("AUX") or s["role"] == "FRAGMENT_UNKNOWN"
    ]
    assert len(excluded) == 27 and all(not observed[s["accession"]] for s in excluded)


def test_optional_lookup_keeps_historical_families_and_subclass_coverage() -> None:
    with (ROOT / "14836/families.csv").open(encoding="utf-8", newline="") as stream:
        history = list(csv.DictReader(stream))
    for model in (TargetSchemaV37, ChEMBLTargetGoldSchemaV37):
        fields = model.to_schema().columns
        assert "effective_subclasses" in fields
        assert "gating_mechanism" not in fields
    mapping = _load("14857/mapping.json")
    cases = _load("14856/inventory.json")["subjects"]
    events = _read_observations(mapping, cases)
    rows = _index(history, "decision_id")
    assert rows.keys() == _index(cases, "decision_id").keys()
    assert Counter(r["original_subclass"] for r in history) == {
        "VGIC": 54,
        "LGIC": 17,
        "OtherIC": 12,
    }
    both = [r for r in history if r["official_verdict"] == "PRESERVE_BOTH"]
    assert len(both) == 4
    for row in both:
        assert not events[row["accession"]]
        assert [p["root_to_leaf"] for p in json.loads(row["iuphar_family_paths"])] == [
            ["690", "698", "678", "450", "471"],
            ["689", "696", "78"],
        ]
    for decision in mapping["decisions"]:
        original = rows[decision["decision_id"]]
        assert original["accession"] == decision["accession"]
        assert (
            not {"effective_subclasses", "iuphar_family_paths", "gating_mechanism"}
            & decision.keys()
        )
        assert "gating_mechanism" not in original
    assert _index(history, "accession")["Q00194"]["original_subclass"] == "VGIC"
    assert sum(bool(json.loads(r["effective_subclasses"])) for r in history) == 0


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("pmid", "0"),
        ("assembly", "native_complex"),
        ("logic", "coapplied"),
        ("system", "different species"),
        ("limitation", ""),
        ("readout", "selectivity"),
        ("evidence_sha256", ""),
        ("stable_id", "wrong-stimulus"),
    ],
)
def test_changed_observation_fails(field: str, replacement: str) -> None:
    mapping = _load("14857/mapping.json")
    row = _index(mapping["decisions"], "accession")["P22770"]
    if field == "stable_id":
        replacement = row["links"][1]["stable_id"]
    row["links"][0][field] = replacement
    with pytest.raises(
        ValueError, match=r"observation mismatch|evidence mismatch|wrong stimulus"
    ):
        _read_observations(mapping, _load("14856/inventory.json")["subjects"])


@pytest.mark.parametrize(
    "problem", ["transfer", "loss", "duplicate", "enabled", "stale", "unapproved"]
)
def test_reject_other_subject_dropped_evidence_and_profile_changes(
    problem: str,
) -> None:
    mapping = _load("14857/mapping.json")
    rows = _index(mapping["decisions"], "accession")
    agonists = rows["P22770"]["links"]
    if problem == "transfer":
        rows["Q9NS61"]["links"] = agonists
    elif problem == "loss":
        agonists.pop()
    elif problem == "duplicate":
        agonists.append(agonists[0])
    elif problem == "enabled":
        mapping["axis_enabled"] = True
    elif problem == "stale":
        mapping["graph_version"] = "unverified"
    else:
        rows["Q01118"]["result"] = "EXPERIMENT_ONLY"
    with pytest.raises(
        ValueError, match=r"evidence|duplicate|profile|version|unsupported"
    ):
        _read_observations(mapping, _load("14856/inventory.json")["subjects"])


def _read_controls(statements: list[Row]) -> tuple[str, ...]:
    """Read a set of statements without flattening the stimuli within each one."""
    result = []
    for row in statements:
        terms = sorted(row["stimuli"])
        if (
            not row["source"]
            or not row["conditions"]
            or not row["form"]
            or len(terms) != len(set(terms))
            or not all(terms)
        ):
            raise ValueError("missing context or duplicate stimulus")
        if (row["relation"], len(terms)) not in {("ALL_SIMULTANEOUS", 2), ("ALONE", 1)}:
            raise ValueError("invalid grouping")
        result.append(_canonical({**row, "stimuli": terms}))
    if len(result) != len(set(result)):
        raise ValueError("duplicate statement")
    return tuple(sorted(result))


def test_joint_and_independent_are_distinct_after_permutation() -> None:
    controls = _load("14858/passport.json")["synthetic_controls"]
    joint, separate = controls["joint"], controls["independent"]
    assert len(joint) == 1 and len(separate) == 2
    assert {r["form"] for r in joint + separate} == {"synthetic-form-1"}
    assert set(joint[0]["stimuli"]) == {r["stimuli"][0] for r in separate} == {"A", "B"}
    assert len({r["source"] for r in joint + separate}) == 3
    assert _read_controls(joint) != _read_controls(separate)
    for sample in (joint, separate, controls["opposite"]):
        reordered = [{**r, "stimuli": r["stimuli"][::-1]} for r in sample[::-1]]
        assert _read_controls(json.loads(_canonical(reordered))) == _read_controls(
            sample
        )
    opposite = controls["opposite"]
    assert {r["stimuli"][0] for r in opposite} == {
        "hyperpolarization",
        "depolarization",
    }
    assert len(_read_controls(opposite)) == 2
    for field in ("source", "conditions"):
        with pytest.raises(ValueError, match="missing context"):
            _read_controls([{**joint[0], field: ""}])
    with pytest.raises(ValueError, match="invalid grouping"):
        _read_controls([{**joint[0], "relation": "ALONE"}])
    with pytest.raises(ValueError, match="duplicate statement"):
        _read_controls(separate + separate)


def test_rf208_withholding_takes_precedence_over_experiment_links() -> None:
    with (ROOT / "14839/channels.csv").open(encoding="utf-8", newline="") as stream:
        registry = _index(list(csv.DictReader(stream)), "decision_id")
    mapped = _index(_load("14857/mapping.json")["decisions"], "decision_id")
    assert mapped.keys() == registry.keys()
    assert Counter(r["rf216"] for r in registry.values()) == {
        "CONTEXT_ONLY": 11,
        "WITHHOLD": 72,
    }
    context = {}
    withheld = {}
    for key, subject in registry.items():
        decision = mapped[key]
        assert subject["profile_write"] == "0" and subject["class_change"] == "HOLD"
        assert decision["taxon"] == subject["taxonomy_id"]
        for field in (
            "component_id",
            "target_id",
            "accession",
            "role",
            "sequence_sha256",
        ):
            assert decision[field] == subject[field]
        if not decision["links"]:
            continue
        pmids = [item["pmid"] for item in decision["links"]]
        if subject["rf216"] == "WITHHOLD":
            assert set(pmids) <= set(subject["role_pmids"].split("|"))
            withheld[subject["accession"]] = pmids
        else:
            assert set(pmids) <= set(subject["activation_pmids"].split("|"))
            context[subject["accession"]] = pmids

    assert withheld == {"P54131": ["7620615"]}
    assert len(context) == 6 and sum(map(len, context.values())) == 7
    assert "Q01118" not in context
    assert _load("14858/passport.json")["rf208"] == {
        "context_subjects": sorted(context),
        "withheld_with_response": withheld,
        "context_observations": 7,
        "transfers": 0,
    }
