"""Recheck RF-103 eligibility without submitting a prediction or opening RF-115 answers."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_scope import L2C_PROFILE
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_hashes import (
    canonical_sha256,
    sorted_keys_sha256,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_registry import (
    L2C,
    bind_gold,
    load_reviewed_subclass_registry,
)
from bioetl.infrastructure.audit.parent_review import FLAGS_SHA, verify_parent_matrix
from tests.unit.infrastructure.adapters.iuphar import test_v37_l2a, test_v37_l2b

pytestmark = pytest.mark.unit
bundle = test_v37_l2b.bundle
_ROOT = Path(__file__).resolve().parents[3]
_REF = _ROOT / "configs/reference/iuphar"
_GOLD = _ROOT / "reports/evidence/target-gold-v13"
_OUT = _ROOT / "reports/evidence/14812"
_IDENTITY = {
    "target_id": "CHEMBL999999999",
    "primary_component_id": 999999999,
    "taxonomy_id": 999999,
    "component_accessions": '["Q99999"]',
    "target_class_profile_sha256": "0" * 64,
    "pref_name": "Wrong protein",
    "component_descriptions": '["Wrong form"]',
}
_ALIAS = "chembl.target.taxonomy_id"
_EXTRA = {
    _ALIAS: 999999,
    "taxonomy_id_absent": None,
    "target_id_absent": None,
    "primary_component_id_absent": None,
    "effective_subclasses": '["Wrong label"]',
}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _index(path: Path, count: int) -> dict[str, dict[str, str]]:
    rows = _rows(path)
    result = {r["target_id"]: r for r in rows}
    assert len(result) == len(rows) == count
    return result


def _check_form(row: dict[str, str], local: dict[str, str] | None) -> str:
    if local is None:
        return "OUTSIDE_RF107"
    assert local["verdict"] == "ACCEPT_LOCAL"
    assert local["label"] == row["approved_label"]
    assert all(
        row[key] == local[key]
        for key in ("parent", "accession", "taxon", "component_id")
    )
    raw = json.dumps([local["form"]], ensure_ascii=False).encode()
    return "MATCHED" if sha256(raw).hexdigest() == row["form_sha256"] else "MISMATCHED"


def _reason(row: dict[str, str]) -> str:
    if row["rf102_parent"] == "HOLD":
        return "RF102_PARENT_HOLD"
    if row["rf107_form"] == "MISMATCHED":
        return "RF107_FORM_MISMATCH"
    if row["rf102_flags"]:
        return "RF102_FLAGS"
    if row["scope"] == "L2C_REPLAY":
        return "NO_L2D_REAUTHORIZATION"
    return "RF115_NOT_FROZEN"


def test_all_reviewed_keys_are_accounted_for_without_a_handoff() -> None:
    summary = json.loads((_OUT / "summary.json").read_bytes())
    for directory, section in ((_ROOT, "inputs"), (_OUT, "results")):
        for name, digest in summary[section].items():
            assert sha256((directory / name).read_bytes()).hexdigest() == digest
    inputs = json.loads((_GOLD / "rf115-inputs.json").read_bytes())
    assert inputs["freeze"] == "BLOCKED"
    assert inputs["handoff_to_14617"] is summary["rf115_handoff"] is False
    assert summary["l2d_profile"] == "NOT_RUN"
    assert summary["credited_gain"] == summary["writes"] == 0
    registry = json.loads((_REF / "reviewed-subclasses/v1/manifest.json").read_bytes())
    facts = _index(_OUT.parent / "14782/decisions-979.csv", 979)
    parents = _index(_GOLD / "rf005a-independent.csv", 685)
    local = _index(_REF / "rf107-transporter-ion-channel-decisions.csv", 25)
    decisions = _index(_OUT / "eligibility.csv", 979)
    assert local.keys() <= decisions.keys() == facts.keys()
    assert sorted_keys_sha256(list(decisions)) == registry["sorted_keys_sha256"]
    assert registry["version"] == summary["registry_version"] == "1.0.0"
    flags: list[str] = []
    for key, r in sorted(decisions.items()):
        assert r["decision_id"] == f"RF101:1.0.0:{key}"
        assert r["gold_v13_binding"] == "MATCHED"
        assert r["scope"] == ("L2C_REPLAY" if key in L2C else "NEW_GAP")
        assert (facts[key]["in_l2c"] == "1") == (key in L2C)
        assert r["rf102_parent"] == parents.get(key, {}).get("verdict", "OUTSIDE_685")
        assert r["rf107_form"] == _check_form(facts[key], local.get(key))
        assert r["rf102_review"] == (
            "HOLD" if r["rf102_flags"] else "PENDING_INDEPENDENT_REVIEW"
        )
        flags.extend(f"{key}\t{flag}\n" for flag in r["rf102_flags"].split("|") if flag)
        assert r["reason"] == _reason(r)
        assert r["l2d_admission"] == "DENIED" and r["credited_gain"] == "0"
    assert sha256("".join(flags).encode()).hexdigest() == FLAGS_SHA
    counts = summary["counts"]
    assert counts["rf102_flags"] == len(flags) == 792
    assert (
        counts["rf102_flagged"]
        == sum(bool(r["rf102_flags"]) for r in decisions.values())
        == 479
    )
    assert counts["checked"] == counts["denied"] == len(decisions)
    assert counts["historical"] == len(L2C) and counts["new_gaps"] == len(
        decisions
    ) - len(L2C)
    assert counts["unexamined"] == 0
    assert counts["primary_reasons"] == Counter(r["reason"] for r in decisions.values())
    assert [key for key, r in decisions.items() if r["rf107_form"] == "MISMATCHED"] == [
        "CHEMBL6067237"
    ]
    if sources := os.environ.get("RF103_SOURCES"):
        _check_local(Path(sources), decisions, facts)


def _check_local(
    root: Path,
    decisions: dict[str, dict[str, str]],
    facts: dict[str, dict[str, str]],
) -> None:
    """Optional physical replay with the public audit files and Delta v13."""
    from deltalake import DeltaTable

    summary = json.loads((_OUT / "summary.json").read_bytes())
    runs = root / "reports/audit-runs"
    owner = (
        runs
        / "l2-14538/outputs/rf005c-e5216daa/approval-20261218-ec/rf005c-user-approved-979.csv"
    )
    pack = runs / "l2-14615-14636-20261218T1051Z/iuphar-classification-extension"
    flags = pack / "revision-02/review-flags-v2.csv"
    cases = flags.parent / "regression-cases-v2.csv"
    probes = pack / "identity-probes.csv"
    for path in (owner, flags, cases, probes):
        assert (
            sha256(path.read_bytes()).hexdigest() == summary["local_sources"][path.name]
        )
    mutations = {(key, column) for key in L2C for column in _IDENTITY}
    assert mutations == {
        (r["target_id"], r["mutation_or_input"])
        for r in _rows(cases)
        if r["issue"] == "14617"
    }
    assert mutations == {
        (r["target_id"], r["changed"])
        for r in _rows(probes)
        if r["plain"] == r["bound"] == "False"
    }
    matrix = verify_parent_matrix(owner, flags, evidence=_GOLD)["cases"]
    registry = load_reviewed_subclass_registry(
        _REF / "reviewed-subclasses/v1", source=owner
    )
    assert registry.status == "IMPORTED_PENDING_REVIEW"
    table = DeltaTable(
        str(
            root
            / "reports/local/gold13-0025-a58d6f14/a2/full/data/output/gold/chembl/target"
        ),
        version=13,
    )
    delta = summary["delta"]
    assert table.metadata().id == delta["id"] and table.version() == delta["version"]
    assert [
        sha256(Path(p).read_bytes()).hexdigest() for p in table.file_uris()
    ] == delta["active_files_sha256"]
    fields = "target_id entity_id target_type taxonomy_id primary_component_id component_accessions component_descriptions effective_class effective_subclasses target_class_profile_sha256 target_components pref_name decision_status _is_current"
    records = table.to_pyarrow_table(columns=fields.split()).to_pylist()
    rows = {r["target_id"]: r for r in records if r["_is_current"]}
    assert len(rows) == len(records) == 9142
    assert sorted_keys_sha256(list(rows)) == delta["sorted_ids_sha256"]
    bound = [bind_gold(d, rows[d.target_id]) for d in registry.decisions]
    assert canonical_sha256(bound) == summary["bound_sha256"]
    raw = _index(owner, 979)
    for d in bound:
        key = d.target_id
        r = rows[key]
        assert r["target_class_profile_sha256"] == summary["gold_profile_sha256"]
        assert r["pref_name"] == raw[key]["name"]
        assert r["decision_status"] == raw[key]["decision_status_gold_v13"]
        assert d.previous_subclasses == tuple(json.loads(facts[key]["previous_labels"]))
        assert d.canonical_label == facts[key]["approved_label"]
        assert d.packet == facts[key]["batch"]
        assert r["entity_id"] == facts[key]["entity_id"]
        for name in ("parent", "component_id", "taxon", "accession"):
            assert getattr(d, name) == facts[key][name]
        assert json.loads(r["component_descriptions"]) == [d.form]
        assert (
            sha256(r["component_descriptions"].encode()).hexdigest()
            == facts[key]["form_sha256"]
        )
        assert canonical_sha256([d]) == decisions[key]["bound_decision_sha256"]
        assert matrix[key]["write_allowed"] is d.production_admitted is False
        assert matrix[key]["review_state"] == decisions[key]["rf102_review"]


@pytest.fixture(scope="module")
def historical(bundle: Path) -> IupharTargetClassificationAdapter:
    profile = load_profile(bundle / "l2c.json", L2C_PROFILE, require_acceptance=False)
    return IupharTargetClassificationAdapter(profile, table_contract="3.7.0")


@pytest.mark.parametrize("target", sorted(L2C))
def test_l2c_original_and_changed_copies(
    historical: IupharTargetClassificationAdapter, target: str
) -> None:
    source = (
        test_v37_l2a._input()
        if target == "CHEMBL4105913"
        else test_v37_l2b._input(target)[0]
    )

    def replay() -> dict[str, str | None]:
        return dict(
            historical.classify_record(
                source.copy(),
                input_row_id=target,
                run_id="rf103",
                run_started_at="2026-12-20T00:00:00Z",
            ).projection
        )

    original = {**source, **replay()}
    accepted = replay()
    controls = json.loads((_OUT / "summary.json").read_bytes())["l2c_replay"]
    assert original["effective_subclasses"] == controls["positive"][target]
    assert valid_effective_subclasses(original)
    assert valid_effective_subclasses(original, accepted=accepted)
    probes = [
        row for row in _rows(_OUT / "l2c-probes.csv") if row["target_id"] == target
    ]
    changes = {**_IDENTITY, **_EXTRA}
    assert len(probes) == len(changes) == 12
    assert {r["changed"] for r in probes} == changes.keys()
    for case in probes:
        field = case["changed"]
        copy = original.copy()
        if field.endswith("_absent"):
            del copy[field.removesuffix("_absent")]
        else:
            copy[field] = changes[field]
        assert copy != original
        assert case["bound"] == "False"
        assert not valid_effective_subclasses(copy, accepted=accepted), field
        # A future stricter reader may also reject the qualified alias.
        assert case["plain"] == str(field == _ALIAS)
        assert not valid_effective_subclasses(copy) or field == _ALIAS, field
