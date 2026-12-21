"""RF-112 checks the writer boundary before either workflow can start."""

from __future__ import annotations

import csv
import json
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.storage import target_rf113_admission_rehearsal as admission
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_qualification_destinations,
)
from scripts.ops import rf100_cache_readiness as readiness
from scripts.ops.target_classification_migration import _qualification_layout
from tests.unit.iuphar_target_class.test_l2d_candidate import bundle as bundle

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
EV = ROOT / "reports/evidence"
DATA = EV / "14807"
CONFIGS = ROOT / "configs"
POLICY = CONFIGS / "reference/iuphar/operational-admission.json"


def _read(path):
    return json.loads(path.read_bytes())


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _keys(keys):
    return sha256("".join(k + "\n" for k in sorted(keys)).encode()).hexdigest()


RUN = _read(DATA / "run.json")
PLAN = _read(EV / "14806/input-manifest.json")
INVENTORY = _read(DATA / "inventory.json")


def _verify_targets(rows):
    indexed = {r["target_id"]: r for r in rows}
    assert len(indexed) == len(rows) == 11055
    assert {r["decision"] for r in rows} == {"NO_RECEIPT"}
    for code, group in PLAN["historical_routes"].items():
        ids = {k for k, r in indexed.items() if r["history"] == code}
        assert ids == set(group["target_ids"]) and _keys(ids) == group["sha256"]
    assert {k for k, r in indexed.items() if r["registry"] == "1"} == {
        r["target_id"] for r in _rows(EV / "14804/decisions.csv")
    }
    assert {k: r["control"] for k, r in indexed.items() if r["control"]} == {
        r["target_id"]: r["cohort"] for r in PLAN["cases"]
    }
    assert sum(int(r["identity_hold"]) for r in rows) == 213


def test_source_hashes_and_scope():
    assert set(RUN["sha256"]) == {
        "requests.json",
        "targets.csv",
        "readbacks.csv",
        "inventory.json",
        "batches.csv",
        "probes.json",
    }
    assert len(RUN["inputs"]) == 8
    for folder, pins in ((EV, RUN["inputs"]), (DATA, RUN["sha256"])):
        assert all(_digest(folder / name) == digest for name, digest in pins.items())
    assert RUN["decision"] == "BLOCKED" and RUN["qualification"] == "NOT_RUN"
    assert RUN["production_authorized"] is False
    assert (
        RUN["workflow_invocations"]
        == RUN["composite_invocations"]
        == RUN["readbacks_completed"]
        == 0
    )
    assert RUN["delta_versions"] == []
    assert _read(EV / "14805/passport.json")["new_receipt"] is None
    verdict = _read(EV / "14798/reconciliation-14799/recount.json")["qualification"]
    assert verdict["receipt"] is None and verdict["decision"] == "NO-GO"
    _verify_targets(_rows(DATA / "targets.csv"))


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "foreign"),
        ("decision", "ACCEPTED"),
        ("history", "unknown"),
        ("control", "wrong"),
    ],
)
def test_reject_replaced_row(field, value):
    rows = _rows(DATA / "targets.csv")
    rows[0][field] = value
    with pytest.raises(AssertionError):
        _verify_targets(rows)


def test_inventory_and_equal_count_swaps():
    result = readiness.evaluate_inventory_payload(deepcopy(INVENTORY))
    assert result["statuses"] == {
        "chembl": "READY",
        "target": "READY",
        "composite": "READY",
    }
    batches = _rows(DATA / "batches.csv")
    assert len({r["relative_path"] for r in batches}) == len(batches) == 197
    assert _digest(DATA / "batches.csv") == INVENTORY["composite_batches_sha256"]
    requests = _read(DATA / "requests.json")
    assert set(requests) == set(readiness.DEPENDENCY_CHAIN)
    for item in INVENTORY["dependency_coverage"]:
        name = item["pipeline"]
        groups = requests[name]
        keys = groups["found"] + groups["confirmed_absent"]
        assert len(set(keys)) == len(keys) == item["expected_keys"]
        assert len(groups["confirmed_absent"]) == item["confirmed_absent"]
        assert _keys(keys) == item["request_sha256"]
        assert (
            RUN["provenance"][f"dependencies/{name}.csv"]
            == item["per_key_manifest_sha256"]
        )
        changed = set(keys) - {keys[0]} | {"unknown"}
        check = readiness.diff_key_sets(set(keys), changed)
        assert check["only_expected_count"] == check["only_observed_count"] == 1


@pytest.mark.parametrize(
    "name,stage,change",
    [
        ("mixed_date", "composite", lambda v: v.update(mixed_cache_dates=True)),
        ("missing_target_batch", "chembl", lambda v: v["bronze_batches"].pop()),
        ("missing_gold", "chembl", lambda v: v["gold_target_ids"].pop()),
        (
            "same_count_gold_swap",
            "chembl",
            lambda v: v["gold_target_ids"].__setitem__(0, "CHEMBL000000000000"),
        ),
        ("short_seed", "composite", lambda v: v.update(composite_seed_rows=1000)),
        (
            "profile_swap",
            "chembl",
            lambda v: v["gold_delta"].update(profile_sha256="0" * 64),
        ),
        (
            "missing_agreement",
            "chembl",
            lambda v: v.update(owner_agreements_matched=978),
        ),
        ("missing_dependency", "composite", lambda v: v["dependency_coverage"].pop()),
        (
            "gap",
            "composite",
            lambda v: v["dependency_coverage"][2].update(unexplained_gap_count=1),
        ),
        (
            "mapping_missing_one",
            "composite",
            lambda v: v["dependency_coverage"][3].update(stored_responses=10713),
        ),
        (
            "protein_error",
            "composite",
            lambda v: v["dependency_coverage"][4].update(outcome="error"),
        ),
    ],
)
def test_negative_inventory(name, stage, change):
    candidate = deepcopy(INVENTORY)
    change(candidate)
    result = readiness.evaluate_inventory_payload(candidate)[stage]
    assert result["status"] == "BLOCKED"
    assert {"probe": name, "blockers": result["blockers"]} in _read(
        DATA / "probes.json"
    )


def test_no_readback_counted():
    cases = {
        (r["case_id"], r["target_id"])
        for r in _rows(EV / "14796/verdicts.csv")
        if r["rf112"] == "NOT_RUN"
    }
    rows = _rows(DATA / "readbacks.csv")
    assert len(cases) == 193 and len(rows) == 772
    assert Counter(r["status"] for r in rows) == {"NOT_RUN_RF112": 772}
    assert all(
        r["allowed"] == "False" and r["reason"] == "NO_RF008_OR_WRITER_ADMISSION"
        for r in rows
    )
    for a in PLAN["plans"]:
        assert {
            (r["scenario"], r["target_id"])
            for r in rows
            if r["attempt"] == a["attempt_id"]
        } == cases


def test_actual_admission_checks(bundle, tmp_path):
    proof = RUN["admission"]
    control = CONFIGS / "reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"
    candidate = bundle / "l2d.json"
    assert proof["plans"] == PLAN["plans"]
    assert (
        proof["candidate"]
        == _digest(candidate)
        == _read(EV / "14804/rf008-input.json")["profile_sha256"]
    )
    assert proof["control_profile"] == _digest(control) != proof["candidate"]
    assert _digest(POLICY) == proof["policy"]
    configs = {"config_root": CONFIGS, "admission_path": POLICY}
    with pytest.raises(ValueError, match="unadmitted profile"):
        admission.evaluate_dual_write_admission(
            **configs, profile_path=candidate, profile_sha256=proof["candidate"]
        )
    verified = admission.load_profile(
        control, proof["control_profile"], require_acceptance=True
    )
    pending = admission.load_profile(
        candidate, proof["candidate"], require_acceptance=False
    )
    assert pending.acceptance_sha256 is None
    assert verified.acceptance_sha256 == proof["control_acceptance"]
    for planned in PLAN["plans"]:
        key = planned["attempt_id"]
        folder = tmp_path / "reports/local" / key
        folder.mkdir(parents=True)
        _, locations = _qualification_layout(folder)
        actual = []
        for pipeline in ("chembl_target", "composite_target"):
            joint = pipeline == "composite_target"
            kwargs = dict(
                pipeline=pipeline,
                **configs,
                composite=("composite/target", "composite/target") if joint else None,
                composite_contract="1.7.0" if joint else None,
            )
            with isolated_target_qualification_destinations(
                workspace=tmp_path,
                rehearsal_root=folder,
                standalone=locations["chembl"],
                composite=locations["composite"] if joint else None,
                table_contract="3.7.0",
            ):
                positive = admission._probe(profile=verified, **kwargs)
                negative = admission._probe(profile=pending, **kwargs)
            assert positive.admitted and not negative.admitted
            assert (
                negative.error
                == "Target qualification requires a verified IUPHAR profile receipt"
            )
            actual.append({"control": asdict(positive), "candidate": asdict(negative)})
        assert not any(folder.iterdir())
        assert proof["isolated_qualification"][key] == {
            "attempt_empty": True,
            "checks": actual,
            "execution": "NOT_RUN",
            "planned_process": planned["process"],
            "writer_invoked": False,
        }
    assert _digest(POLICY) == proof["policy"]
