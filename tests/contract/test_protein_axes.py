"""Replay the three RF-214 evidence packets separately and check the logical join."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.enzyme_activity_profile import load_activity_profile
from iuphar_target_class.molecular_function import (
    FunctionEvidence,
    FunctionScope,
    Statement,
    read_function,
)
from iuphar_target_class.protein_activity import (
    ActivityScope,
    Assay,
    ec_labels,
    evaluate_activity,
)
from iuphar_target_class.protein_axes import FamilyMembership, integrate_axes
from iuphar_target_class.protein_family_axis import (
    FamilyScope,
    ProteinFamily,
    ProteinFamilyIndex,
)
from iuphar_target_class.taxonomy_audit import CATALOG_VERSION

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
R = ROOT / "reports/evidence"
OUTPUT = R / "14855"
FAMILY = R / "14852/family-memberships.json"
FUNCTION = R / "14853/review.json"
ACTIVITY = R / "14854/activity.csv"
SOURCE = ROOT / "configs/reference/iuphar/2026.3.1/targets.json"
type Record = dict[str, Any]


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _subjects() -> dict[str, dict[str, str]]:
    by_key = {}
    for path in sorted((R / "14830").glob("batch-*.csv")):
        for row in csv.DictReader(path.read_text(encoding="utf-8").splitlines()):
            if row["stage"] == "gold":
                assert row["target_id"] not in by_key
                by_key[row["target_id"]] = row
    assert len(by_key) == 9142
    return by_key


def _subject(row: Record) -> FunctionScope:
    return FunctionScope(
        row["target_id"],
        int(row["component_id"]),
        row["accession"],
        int(row["taxon"]),
        row["description_sha256"],
        row["accession"],
    )


def _family_packet() -> Record:
    data = _json(FAMILY)
    members = ProteinFamilyIndex.from_bytes(
        FAMILY.read_bytes(),
        expected_sha256="0cac411cbf382cb381b74929c20a268e6b4c40308d5cdb6659fb1de254093889",
        catalog=CATALOG_VERSION,
    )
    payloads = {(v["targetId"], v["taxonId"]): v for v in _json(SOURCE)}
    inputs = _subjects()
    result = {}
    for row in data["memberships"]:
        k = row["target_id"]
        subject = _subject(inputs[k])
        assert row["accession"] == subject.accession and row["component_id"] == str(
            subject.component_id
        )
        scope = FamilyScope(
            k,
            row["entity_id"],
            int(row["taxon"]),
            int(row["component_id"]),
            row["component_sha256"],
            row["subclass_evidence_sha256"],
            row["provider_target_id"],
            data["gold"]["profile"],
            tuple(tuple(p) for p in row["paths"]),
        )
        lookup = members.lookup(
            scope, payload=payloads[(scope.provider_target_id, row["taxon"])]
        )
        assert lookup is not None and str(subject.taxon) == row["taxon"]
        axes = integrate_axes(
            subject, form=row["form"], family=FamilyMembership(subject, lookup)
        )
        assert (
            not axes.reactions
            and not axes.functions
            and axes.catalytic_status == "unknown"
        )
        result[k] = {
            "family": axes.protein_family_ids,
            "subfamily": axes.protein_subfamily_ids,
            "source": lookup.source_record,
            "provider_sha256": lookup.provider_payload_sha256,
            "decision": "KEEP_MEMBERSHIP_ONLY",
        }
    assert len(result) == 38
    return result


def _functions_packet() -> Record:
    data = _json(FUNCTION)
    inputs = _subjects()
    result = {}
    # The reviewed Gold description hash is checked again against the archived form.
    forms = {
        "CHEMBL6066169": "Serine/arginine-rich splicing factor 3",
        "CHEMBL6066463": "Spliceosome associated factor 3, U4/U6 recycling protein",
    }
    for case in data["cases"]:
        subject = FunctionScope(**case["scope"])
        k = subject.target_id
        obs = read_function(
            (FUNCTION.parent / "quickgo.json").read_bytes(),
            expected_sha256=data["source"]["sha256"],
            binding=_subject(inputs[k]),
            component=subject,
            term=case["term"],
        )
        assert [asdict(s) for s in obs.statements] == case["statements"]
        assert obs.polarity == case["polarity"] and "missing_14654" in case["hold"]
        axes = integrate_axes(subject, form=forms[k], functions=[obs])
        assert axes.catalytic_status == "unknown" and not axes.protein_family_ids
        result[k] = {
            "term": obs.term,
            "form": forms[k],
            "polarity": obs.polarity,
            "references": axes.primary_references,
            "hold": case["hold"],
            "decision": "HOLD",
        }
    assert len(result) == 2
    return result


def _activity_packet() -> Record:
    profile = load_activity_profile(ROOT)
    subjects = _subjects()
    source = {
        p.name: list(csv.DictReader(p.read_text(encoding="utf-8").splitlines()))
        for p in (R / "14827").glob("batch-*.csv")
    }
    result = {}
    for row in csv.DictReader(ACTIVITY.read_text(encoding="utf-8").splitlines()):
        k = row["target_id"]
        binding = profile.bindings[k]
        case = source[binding.packet][binding.position - 1]
        assert case["target_id"] == k and _subject(row) == _subject(case) == _subject(
            subjects[k]
        )
        assert (
            row["reason"] == binding.reason
            and row["decision"] == binding.disposition == "HOLD"
        )
        assert case["gold_ec"] == row["gold_ec"]
        scope = ActivityScope(
            k, row["component_id"], row["accession"], row["taxon"], case["form"]
        )
        observed = ec_labels(row["raw"])
        for field in ("complete", "partial", "transferred"):
            assert "|".join(getattr(observed, field)) == row[field]
        evidence = [
            evaluate_activity(scope, ec=code, reaction="unknown", assays=[])
            for code in observed.complete
        ]
        axes = integrate_axes(_subject(row), form=case["form"], reactions=evidence)
        assert (
            axes.catalytic_status == row["status"] == "unknown"
            and not axes.primary_references
        )
        result[k] = {
            "decision": binding.disposition,
            "status": axes.catalytic_status,
            "reason": binding.reason,
            "review": [binding.packet, binding.position],
            "labels": asdict(observed),
            "operation": case["operation"],
            "subject_sha256": binding.gold_sha256,
        }
    assert len(result) == 138
    return result


def _passport() -> Record:
    inputs = [
        FAMILY,
        FUNCTION,
        FUNCTION.parent / "quickgo.json",
        ACTIVITY,
        ACTIVITY.parent / "manifest.json",
        R / "14827/manifest.json",
        R / "14828/profile.json",
        R / "14830/manifest.json",
        SOURCE,
    ]
    return {
        "version": "TC-RF-214/1",
        "base": "4628df0fe9877a7db29be2393e66e91f7ec829a4",
        "gold": _json(FAMILY)["gold"],
        "versions": {
            "family": _json(FAMILY)["version"],
            "catalog": CATALOG_VERSION,
            "function": _json(FUNCTION)["version"],
            "quickgo": _json(FUNCTION)["source"]["observed"],
            "activity": _json(ACTIVITY.parent / "manifest.json")["version"],
            "ec_history": _json(ACTIVITY.parent / "manifest.json")["history"],
            "review": _json(R / "14827/manifest.json")["protocol"],
            "profile": _json(R / "14828/profile.json")["version"],
            "component": _json(R / "14830/manifest.json")["protocol"],
        },
        "sha256": {
            p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in inputs
        },
        "classification_changes": 0,
        "admitted_functions": [],
        "admitted_reactions": [],
        "membership": _family_packet(),
        "function": _functions_packet(),
        "activity": _activity_packet(),
    }


def test_each_packet_replays_against_its_component_and_review() -> None:
    document = _passport()
    assert json.loads(json.dumps(document)) == _json(OUTPUT / "passport.json")
    a, b, c = (set(document[axis]) for axis in ("membership", "function", "activity"))
    assert not (a & b or a & c or b & c)
    assert all(len(group) <= 150 for group in (a, b, c))

    assert not (a | b) & load_activity_profile(ROOT).bindings.keys()


FORM = "fixture form"
SUBJECT = FunctionScope(
    "CHEMBL1", 1, "Q15020", 9606, sha256(FORM.encode()).hexdigest(), "Q15020"
)
SCOPE = ActivityScope("CHEMBL1", "1", "Q15020", "9606", FORM)
PMID = "PMID:12032085"
MEMBER = FamilyMembership(SUBJECT, ProteinFamily(("F",), ("S",), 7, "f" * 64))
TERM = FunctionEvidence(
    SUBJECT, "GO:0036002", "a" * 64, (Statement(PMID, "enables", "fixture-1"),)
)
ASSAY = Assay(SCOPE, "1.1.1.1", "reaction-A", PMID, "fixture-v1", "subunit", "active")


def test_two_reactions_and_one_shared_primary_keep_their_own_meaning() -> None:
    second = replace(ASSAY, ec="1.1.1.2", reaction="reaction-B")
    cases = [
        evaluate_activity(SCOPE, ec=a.ec, reaction=a.reaction, assays=[a])
        for a in (ASSAY, second)
    ]
    terms = [
        TERM,
        replace(
            TERM,
            term="GO:0030621",
            statements=(Statement(PMID, "NOT|enables", "fixture-2"),),
        ),
    ]
    x = integrate_axes(
        SUBJECT, form=FORM, family=MEMBER, functions=terms, reactions=cases
    )
    y = integrate_axes(
        SUBJECT,
        form=FORM,
        family=MEMBER,
        functions=reversed(terms * 2),
        reactions=reversed(cases * 2),
    )
    assert (
        x == y and x.membership == MEMBER.membership and x.primary_references == (PMID,)
    )
    assert [t.polarity for t in x.functions] == ["NOT|enables", "enables"]
    assert len(x.reactions) == 2 and x.catalytic_status == "active"


def test_negative_is_scoped_and_missing_is_not_inactive() -> None:
    negative = replace(ASSAY, outcome="inactive")
    query = (ASSAY.ec, ASSAY.reaction)
    for assays, status, overall in [
        ([], "unknown", "unknown"),
        ([negative], "inactive", "unknown"),
        ([negative, ASSAY], "conflict", "conflict"),
        ([replace(ASSAY, measured_object="complex")], "unknown", "unknown"),
    ]:
        evidence = evaluate_activity(
            SCOPE, ec=query[0], reaction=query[1], assays=assays
        )
        result = integrate_axes(
            SUBJECT,
            form=FORM,
            functions=[replace(TERM, statements=())],
            reactions=[evidence],
        )
        assert (
            result.reactions[0].status == status and result.catalytic_status == overall
        )
        assert result.functions[0].polarity == "unknown"
    excluded = evaluate_activity(
        SCOPE, ec=query[0], reaction=query[1], assays=[], applicable=False
    )
    assert (
        integrate_axes(
            SUBJECT, form=FORM, reactions=[excluded], excluded=frozenset({query})
        ).catalytic_status
        == "not_applicable"
    )
    with pytest.raises(ValueError, match="unsupported"):
        integrate_axes(SUBJECT, form=FORM, reactions=[excluded])


def test_refuse_cross_component_evidence_or_competing_results() -> None:
    obs = evaluate_activity(SCOPE, ec=ASSAY.ec, reaction=ASSAY.reaction, assays=[ASSAY])
    with pytest.raises(ValueError, match="foreign family"):
        integrate_axes(replace(SUBJECT, component_id=2), form=FORM, family=MEMBER)
    with pytest.raises(ValueError, match="foreign function"):
        integrate_axes(replace(SUBJECT, taxon=10116), form=FORM, functions=[TERM])
    with pytest.raises(ValueError, match="foreign activity"):
        integrate_axes(replace(SUBJECT, product="Q15020-2"), form=FORM, reactions=[obs])
    with pytest.raises(ValueError, match="description"):
        integrate_axes(SUBJECT, form="other", reactions=[obs])
    with pytest.raises(ValueError, match="unsupported"):
        integrate_axes(SUBJECT, form=FORM, reactions=[replace(obs, observations=())])
    with pytest.raises(ValueError, match="competing function"):
        integrate_axes(
            SUBJECT, form=FORM, functions=[TERM, replace(TERM, source_sha256="b" * 64)]
        )
    empty = evaluate_activity(SCOPE, ec=ASSAY.ec, reaction=ASSAY.reaction, assays=[])
    with pytest.raises(ValueError, match="competing activity"):
        integrate_axes(SUBJECT, form=FORM, reactions=[empty, obs])


@pytest.mark.parametrize("axis", ["membership", "function", "activity"])
def test_physical_gold_packet(axis: str) -> None:
    path = os.environ.get("BIOETL_RF214_GOLD")
    if not path:
        pytest.skip("set BIOETL_RF214_GOLD to the archived Delta table")
    from deltalake import DeltaTable

    doc = _json(OUTPUT / "passport.json")
    table = DeltaTable(path, version=13)
    assert table.metadata().id == doc["gold"]["delta_id"]
    part = Path(path) / _json(ACTIVITY.parent / "manifest.json")["gold"]["file"]
    assert sha256(part.read_bytes()).hexdigest() == doc["gold"]["part_sha256"]
    profile = load_activity_profile(ROOT)
    columns = [*profile.columns, "primary_component_id", "iuphar_match_status"]
    keys = set(doc[axis])
    rows = table.to_pyarrow_table(
        columns=columns, filters=[("target_id", "in", list(keys))]
    ).to_pylist()
    assert len(rows) == len(keys)
    bindings = _subjects()
    members = {m["target_id"]: m for m in _json(FAMILY)["memberships"]}
    for row in rows:
        k = row["target_id"]
        keys.remove(k)
        assert (
            row["_is_current"]
            and row["target_class_profile_sha256"] == doc["gold"]["profile"]
        )
        component = json.loads(row["target_components"])
        subject = _subject(bindings[k])
        assert subject.accession == component["accession"]
        assert (
            subject.component_id == row["primary_component_id"]
            and subject.taxon == row["taxonomy_id"]
        )
        assert (
            sha256(component["component_description"].encode()).hexdigest()
            == subject.description_sha256
        )
        if axis == "membership":
            scope = FamilyScope.from_row(row)
            assert scope and scope.component_sha256 == members[k]["component_sha256"]
            assert (
                scope.subclass_evidence_sha256 == members[k]["subclass_evidence_sha256"]
            )
            assert scope.paths == tuple(tuple(p) for p in members[k]["paths"])
        elif axis == "activity":
            original = {col: row[col] for col in profile.columns}
            projected, binding = profile.project(original)
            assert projected == original and binding.disposition == "HOLD"
        else:
            assert doc[axis][k]["form"] == component["component_description"]
    assert not keys
