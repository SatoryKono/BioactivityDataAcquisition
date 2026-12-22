"""Audit historical step-7 cohort with the guarded standalone candidate resolver.

Run with the frozen #15101 output directory, the reviewed owner JSONL and a new
CSV path. The replay deliberately resets the scalar to exercise fallback; it
does not qualify the full candidate adapter or Composite runtime.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

from deltalake import DeltaTable

from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CandidatePolicy,
)
from iuphar_target_class.cascade_catalog import Catalog
from iuphar_target_class.cascade_fallback import Resolver

_ROOT = Path("configs/reference/iuphar/candidate-v4")
_EVIDENCE = Path("reports/evidence")
_OWNER_SHA256 = "f2ac082aecc470344e11dec4d7bc8966b8b998ef2fbadf73ad02a362f7aeb76e"  # pragma: allowlist secret


def _sha(raw):
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def _source(output, policy):
    passport = (_EVIDENCE / "15101/passport.json").read_bytes()
    assert _sha(passport) == policy.baseline_sha256
    pin = json.loads(passport)
    table = DeltaTable(str(output / "gold/chembl/target"), version=0)
    assert (
        table.metadata().id
        == BASELINES["target_gold"]
        == pin["tables"]["target_gold"]["delta_id"]
    )
    records = table.to_pyarrow_table().to_pylist()
    rows = {r["target_id"]: r for r in records}
    assert len(records) == len(rows) == 9142
    assert (
        _sha("".join(k + "\n" for k in sorted(rows)).encode())
        == pin["source_gold"]["sorted_ids_lf"]
    )
    return rows


def _historical_step7():
    assignments = (_EVIDENCE / "15051/assignments.csv").read_bytes()
    passport = json.loads((_EVIDENCE / "15051/passport.json").read_bytes())
    assert _sha(assignments) == passport["output_sha256"]["assignments.csv"]
    rows = {
        r["target_id"]: r
        for r in csv.DictReader(assignments.decode().splitlines())
        if r["step"] == "7"
    }
    assert len(rows) == 1694
    return rows


def _owner_holds(source):
    owner = {}
    raw = source.read_bytes()
    assert _sha(raw) == _OWNER_SHA256
    for line in raw.splitlines():
        request = json.loads(line)["request"]
        assert request["review_status"] == "HOLD"
        owner[request["target_id"]] = frozenset({request["evidence_hash"]})
    assert len(owner) == 979
    return owner


def _assess(keys, rows, holds, resolver):
    return {
        key: resolver.resolve(
            {
                **rows[key],
                "target_subclass_status": "unassigned",
                "target_working_subclass": None,
            },
            composite=False,
            blocked=holds.get(key, frozenset()),
        )
        for key in keys
    }


def replay(output, owner_source):
    policy = CandidatePolicy((_ROOT / "admission-v1.json").read_bytes())
    resolver = Resolver(
        Catalog.load((_ROOT / "cascade-v1.jsonl").read_bytes(), policy), policy
    )
    rows = _source(output, policy)
    prior = _historical_step7()
    holds = _owner_holds(owner_source)
    expected = _assess(prior, rows, holds, resolver)
    for batch in (1, 100, 1000, len(prior)):
        keys = sorted(prior, reverse=True)
        actual = {}
        for offset in range(0, len(keys), batch):
            actual.update(_assess(keys[offset : offset + batch], rows, holds, resolver))
        assert actual == expected
    assert len(prior.keys() & holds.keys()) == 97
    assert all(expected[k] is None for k in prior.keys() & holds.keys())
    for key, old in sorted(prior.items()):
        hit = expected[key]
        yield {
            "target_id": key,
            "parent": old["parent"],
            "previous_label": old["subclass"],
            "owner_overlap_held": key in holds,
            "candidate_step": hit.step if hit else "",
            "candidate_label": hit.label if hit else "",
            "basis": hit.basis if hit else "hold_or_ineligible",
        }


if __name__ == "__main__":
    result = list(replay(Path(sys.argv[1]), Path(sys.argv[2])))
    with Path(sys.argv[3]).open("x", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(result[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
