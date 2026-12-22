"""Build the RF-003 review without modifying any physical Target table.

python -m tests.unit.iuphar_target_class._owner_replay_15158 OUTPUT APPROVAL_CSV NEW_JSONL
"""

from __future__ import annotations

import csv
import io
import json
import sys
from hashlib import sha256
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
from deltalake import DeltaTable

from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_owner_review import _review

_RELEASE = Path("configs/reference/iuphar/candidate-v4")
_INPUT = Path("reports/evidence")
_APPROVAL = "9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f"  # pragma: allowlist secret
_SOURCES = {
    "14782/decisions-979.csv": "2af71ed6a4c0eee0921660d4ef927ac1d2bf48021c15aee90bc26409305098e4",  # pragma: allowlist secret
    "14804/decisions.csv": "255167c7d473d4e3948a8149ef7f43f81c72d016f6ce2e395ebb941428d91094",  # pragma: allowlist secret
    "14807/targets.csv": "adee86329ff57ddbebd40286df45b80949ff6db1caa1d2fe8fb79cda2d189adf",  # pragma: allowlist secret
    "14807/requests.json": "7d40cd7eccb588ad3f8fdf1fa3c2560de14da8e906d06e2abc262379da58ad0c",  # pragma: allowlist secret
}
_BEFORE = (
    "target_id",
    "entity_id",
    "decision_status",
    "iuphar_class",
    "effective_class",
    "effective_subclasses",
    "target_working_subclass",
    "target_subclass_status",
    "ec_assignment_status",
)
_KEYS = (
    "target_type",
    "taxonomy_id",
    "primary_component_id",
    "target_components",
    "component_descriptions",
    "component_accessions",
)


def _checked(path, digest):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Source mismatch {path.name}")
    return raw.decode("utf-8-sig")


def _index(raw):
    rows = list(csv.DictReader(io.StringIO(raw)))
    result = {r["target_id"]: r for r in rows}
    assert len(rows) == len(result)
    return result


def _table(output, layer, keys, policy):
    level = "gold" if "gold" in layer else "silver"
    compact = layer.startswith("composite")
    source = "composite/target_classification" if compact else "chembl/target"
    passport = _checked(_INPUT / "15101/passport.json", policy.baseline_sha256)
    pin = json.loads(passport)["tables"][layer]
    table = DeltaTable(str(output / level / source), version=0)
    assert table.metadata().id == pin["delta_id"] == BASELINES[layer]
    assert pin["version"] == 0
    columns = _BEFORE if compact else _BEFORE + _KEYS
    arrow = table.to_pyarrow_table(columns=list(columns))
    assert (
        arrow.num_rows == pin["rows"] == pc.count_distinct(arrow["target_id"]).as_py()
    )
    expected_keys = json.loads(passport)["source_" + level]["sorted_ids_lf"]
    data = "".join(key + "\n" for key in sorted(arrow["target_id"].to_pylist()))
    assert sha256(data.encode()).hexdigest() == expected_keys
    subset = arrow.filter(
        pc.is_in(arrow["target_id"], value_set=pa.array(sorted(keys)))
    )
    assert subset.num_rows == len(keys)
    return {r["target_id"]: r for r in subset.to_pylist()}


def _operation(row, label, previous):
    scalar = row["target_working_subclass"]
    if scalar == "Multifunctional":
        assert row["ec_assignment_status"] == "multiple_groups"
        return "ANNOTATE_ACTIVITY"
    if previous != [label]:
        return "CORRECT_SUBCLASS"
    if scalar is None:
        return "SYNC_WORKING_SUBCLASS"
    # Existing broad official label. Scalar replacement is outside the sync operation.
    assert row["target_subclass_status"] == "official" and scalar != label
    return "REFINE_FAMILY"


def _identity(key, flags, absent):
    if key in absent:
        return "UNIPROT_IDMAPPING_ABSENT"
    if flags[key]["identity_hold"] == "1":
        return "UNIPROT_IDENTITY_HOLD"
    return "MATCHED_RF112"


def _reason(status, operation, row):
    if status != "MATCHED_RF112":
        return status
    if operation == "REFINE_FAMILY":
        return "OFFICIAL_SCALAR_REPLACEMENT_HOLD"
    if row["target_subclass_status"] == "conflicting":
        return "CONFLICT_HOLD"
    if operation == "ANNOTATE_ACTIVITY":
        return "ACTIVITY_REVIEW_REQUIRED"
    return "MISSING_L3A_ADMISSION"


def _decision(row, entry, approval, old, status):
    key = row["target_id"]
    parent = entry["parent"]
    label = entry["approved_label"]
    assert parent == row["effective_class"] == approval["parent"]
    assert (label, "USER_APPROVED") == (
        approval["approved_subclass"],
        approval["user_approval"],
    )
    assert (old["l2d_admission"], old["activation"]) == ("DENIED", "EXCLUDED")
    assert entry["outcome"] == "BLOCKED" and entry["production_admitted"] == "0"
    previous = json.loads(row["effective_subclasses"])
    op = _operation(row, label, previous)
    digest = sha256(
        json.dumps(
            [entry, approval, old, status], sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    request = {
        **{
            k: entry[k]
            for k in (
                "target_id",
                "entity_id",
                "component_id",
                "taxon",
                "accession",
                "form_sha256",
            )
        },
        "decision_id": "RF003:v1:" + key,
        "entity": "SINGLE PROTEIN",
        "profile": "L3A",
        "operation": op,
        "previous_class": parent,
        "previous_subclasses": previous,
        "previous_working_subclass": row["target_working_subclass"],
        "previous_status": row["target_subclass_status"],
        "previous_decision_status": row["decision_status"],
        "iuphar_class": row["iuphar_class"],
        "supersedes": old["decision_id"],
        "proposed_class": parent,
        "proposed_subclasses": [label] if op == "CORRECT_SUBCLASS" else previous,
        "approvals": ["owner"],
        "independent_conclusion": None,
        "review_status": "HOLD",
        "evidence_hash": digest,
    }
    return {
        "request": request,
        "identity_status": status,
        "historical_id": old["decision_id"],
        "historical_reason": old["reason"],
        "approved_label": label,
        "activity": label
        if op == "ANNOTATE_ACTIVITY" and label != "Multifunctional"
        else None,
        "reason": _reason(status, op, row),
    }


def build(output, approval):
    policy = CandidatePolicy((_RELEASE / "admission-v1.json").read_bytes())
    sources = {
        path: _checked(_INPUT / path, digest) for path, digest in _SOURCES.items()
    }
    records = _index(sources["14782/decisions-979.csv"])
    history = _index(sources["14804/decisions.csv"])
    flags = _index(sources["14807/targets.csv"])
    absent = set(
        json.loads(sources["14807/requests.json"])["uniprot_idmapping"][
            "confirmed_absent"
        ]
    )
    approvals = _index(_checked(approval, _APPROVAL))
    assert records.keys() == history.keys() == approvals.keys() and len(records) == 979
    tables = {k: _table(output, k, records, policy) for k in BASELINES}
    for key in sorted(records):
        row = tables["target_gold"][key]
        status = _identity(key, flags, absent)
        item = _decision(row, records[key], approvals[key], history[key], status)
        line = json.dumps(item, sort_keys=True, separators=(",", ":")).encode() + b"\n"
        for layer, table in tables.items():
            assert all(table[key][k] == row[k] for k in _BEFORE)
            partner = "target_gold" if "gold" in layer else "target_silver"
            _review(line, policy, layer).check_original(tables[partner][key])
        yield line


if __name__ == "__main__":
    payload = b"".join(build(Path(sys.argv[1]), Path(sys.argv[2])))
    with Path(sys.argv[3]).open("xb") as stream:
        stream.write(payload)
    print(sha256(payload).hexdigest())
