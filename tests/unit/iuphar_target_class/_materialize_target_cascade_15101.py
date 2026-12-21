"""Materialize the owner-approved #15101 cascade as a separate Delta release.

Use the frozen Gold v13/Silver v24 pair. This is a working classification
snapshot, without scientific qualification or promotion of the active profile.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections.abc import Mapping
from pathlib import Path

import pyarrow as pa
from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_contract import (
    composite_classification_fields,
)
from bioetl.application.core.record_normalization_processor import (
    RecordNormalizationProcessor,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v37_normalization_profile,
)
from bioetl.infrastructure.storage.gold_writer import write_deltalake

_TARGET = Path("chembl/target")
_PROJECTION = Path("composite/target_classification")
_FIELDS = (
    "effective_class",
    "effective_subclasses",
    "effective_source",
    "target_subclass_evidence",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_ledger(path: Path, digest: str) -> dict[str, dict[str, str]]:
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if _sha256(data) != digest:
        raise ValueError(f"Evidence digest mismatch: {path}")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
    indexed = {row["target_id"]: row for row in rows}
    if len(indexed) != len(rows) or "" in indexed:
        raise ValueError(f"Duplicate or empty target ID: {path}")
    return indexed


def _source_table(path: Path, pin: Mapping[str, object]) -> tuple[DeltaTable, pa.Table]:
    table = DeltaTable(str(path))
    if table.metadata().id != pin["delta_id"] or table.version() != pin["version"]:
        raise ValueError(f"Unexpected Delta source identity: {path}")
    files = [Path(uri) for uri in table.file_uris()]
    if len(files) != 1 or files[0].name != pin["file"]:
        raise ValueError(f"Unexpected active Delta files: {path}")
    if _sha256(files[0].read_bytes()) != pin["file_sha256"]:
        raise ValueError(f"Unexpected Delta source digest: {path}")
    data = table.to_pyarrow_table()
    if set(data["target_class_profile_sha256"].to_pylist()) != {pin["profile_sha256"]}:
        raise ValueError(f"Unexpected source classification profile: {path}")
    ids = sorted(data["target_id"].to_pylist())
    if len(ids) != pin["rows"] or len(set(ids)) != len(ids):
        raise ValueError(f"Unexpected target keys: {path}")
    if _sha256(("\n".join(ids) + "\n").encode()) != pin["sorted_ids_lf"]:
        raise ValueError(f"Unexpected target key digest: {path}")
    return table, data


def _assignment_fields(row: dict, assignment: dict, parent: dict | None) -> dict:
    """Retain the original decision evidence and record the separate owner action."""
    recorded = row["effective_class"]
    expected = None if assignment["parent"] == "NULL" else assignment["parent"]
    if recorded != expected:
        raise ValueError(f"Source parent changed: {row['target_id']}")
    if (recorded is None) != (parent is not None) or (
        parent and parent["subclass"] != assignment["subclass"]
    ):
        raise ValueError(f"Unexpected parent supplement: {row['target_id']}")
    evidence = json.loads(row["target_subclass_evidence"])
    evidence["owner_cascade_15101"] = {
        "issue": 15101,
        "authority": "owner-decisions-361-362",
        "source_issue": 15051,
        "step": int(assignment["step"]),
        "basis": assignment["basis"],
        "subclass": assignment["subclass"],
        "parent_supplement": parent["basis"] if parent else None,
        "scientific_accuracy": "NOT_ASSESSED",
    }
    return {
        "effective_class": parent["class"] if parent else recorded,
        "effective_subclasses": serialize_json_canonical([assignment["subclass"]]),
        "effective_source": "owner_cascade_15101"
        if parent
        else row["effective_source"],
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }


def _project_pair(
    silver: pa.Table,
    gold: pa.Table,
    assignments: dict[str, dict[str, str]],
    parents: dict[str, dict[str, str]],
    regression: dict[str, dict[str, str]],
) -> tuple[pa.Table, pa.Table]:
    profile = target_v37_normalization_profile()
    normalizer = RecordNormalizationProcessor(
        provider="chembl",
        entity_type="target",
        profile=profile,
        content_hash_policy_authoritative=True,
        content_hash_include_fields=profile.hash_included_fields,
        content_hash_exclude_fields=profile.hash_excluded_fields,
    )
    silver_rows = {r["target_id"]: r for r in silver.to_pylist()}
    gold_rows = gold.to_pylist()
    if {r["target_id"] for r in gold_rows} != regression.keys():
        raise ValueError("Gold keys differ from the pinned regression cohort")
    for g in gold_rows:
        target = g["target_id"]
        s = silver_rows[target]
        if (
            "|".join(json.loads(g["effective_subclasses"]))
            != regression[target]["before"]
        ):
            raise ValueError(f"Source effective subclasses changed: {target}")
        if any(g[f] != s[f] for f in (*_FIELDS, "content_hash")):
            raise ValueError(f"Silver/Gold classification differs: {target}")
        if target not in assignments:
            continue
        if normalizer.compute_content_hash(s) != s["content_hash"]:
            raise ValueError(f"Source hash cannot be reproduced: {target}")
        fields = _assignment_fields(s, assignments[target], parents.get(target))
        s.update(fields)
        s["content_hash"] = normalizer.compute_content_hash(s)
        g.update(fields, content_hash=s["content_hash"])
    return (
        pa.Table.from_pylist(list(silver_rows.values()), schema=silver.schema),
        pa.Table.from_pylist(gold_rows, schema=gold.schema),
    )


def _write_and_check(
    path: Path, data: pa.Table, partition_by: list[str] | None = None
) -> dict:
    if not path.exists():
        write_deltalake(path, data, mode="error", partition_by=partition_by)
    table = DeltaTable(str(path))
    actual = table.to_pyarrow_table()
    if not actual.sort_by("target_id").equals(data.sort_by("target_id")):
        raise ValueError(f"Persisted rows differ from expected projection: {path}")
    return {
        "delta_id": table.metadata().id,
        "version": table.version(),
        "rows": actual.num_rows,
    }


def _verify_regression(
    before: pa.Table, after: pa.Table, expected: dict, path: Path
) -> dict:
    prior = {row["target_id"]: row for row in before.to_pylist()}
    resulting = {row["target_id"]: row for row in after.to_pylist()}
    if prior.keys() != resulting.keys() or prior.keys() != expected.keys():
        raise ValueError("Read-back cohort differs from the original Gold")
    rows = []
    counts = {
        "preserved": 0,
        "class_and_subclass": 0,
        "parents_added": 0,
        "assigned": 0,
    }
    remaining = []
    for target in sorted(prior):
        old, new = prior[target], resulting[target]
        status = expected[target]["status"]
        label = "|".join(json.loads(new["effective_subclasses"]))
        if label != expected[target]["after"]:
            raise ValueError(f"Read-back subclass differs: {target}")
        if status != "ADDED" and old != new:
            raise ValueError(f"Read-back changed untouched row: {target}")
        if status == "ADDED":
            other_fields = old.keys() - set(_FIELDS) - {"content_hash"}
            if any(old[field] != new[field] for field in other_fields):
                raise ValueError(f"Read-back changed unrelated fields: {target}")
            counts["assigned"] += 1
            counts["parents_added"] += int(
                old["effective_class"] is None and bool(new["effective_class"])
            )
        if status == "PRESERVED":
            counts["preserved"] += 1
        if status == "UNASSIGNED":
            remaining.append(target)
        elif new["effective_class"] and label:
            counts["class_and_subclass"] += 1
        rows.append(
            (
                target,
                old["effective_class"],
                new["effective_class"],
                expected[target]["before"],
                label,
                status,
            )
        )
    if (
        counts
        != {
            "preserved": 5525,
            "class_and_subclass": 9121,
            "parents_added": 22,
            "assigned": 3596,
        }
        or len(remaining) != 21
    ):
        raise ValueError(
            f"Read-back counts differ: {counts}; remaining={len(remaining)}"
        )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            (
                "target_id",
                "class_before",
                "class_after",
                "subclass_before",
                "subclass_after",
                "status",
            )
        )
        writer.writerows(rows)
    return {
        **counts,
        "denominator": len(rows),
        "remaining_ids": remaining,
        "regression_sha256": _sha256(path.read_bytes()),
    }


def materialize(source: Path, destination: Path, evidence: Path) -> dict:
    """Write and read back a deterministic, independently located physical release."""
    source, destination = source.resolve(), destination.resolve()
    if (
        source == destination
        or source in destination.parents
        or destination in source.parents
    ):
        raise ValueError("The release must have a separate destination")
    pins = _read_json(evidence / "14830/manifest.json")["inputs"]
    cascade = _read_json(evidence / "15051/passport.json")
    supplement = _read_json(evidence / "15061/passport.json")
    all_assignments = _read_ledger(
        evidence / "15051/assignments.csv", cascade["output_sha256"]["assignments.csv"]
    )
    assignments = {k: v for k, v in all_assignments.items() if v["subclass"]}
    parents = _read_ledger(
        evidence / "15061/assignments.csv",
        supplement["output_sha256"]["assignments.csv"],
    )
    regression = _read_ledger(
        evidence / "15051/regression.csv", cascade["output_sha256"]["regression.csv"]
    )
    if (
        len(assignments) != 3596
        or len(parents) != 22
        or not parents.keys() <= assignments.keys()
    ):
        raise ValueError("Unexpected authorized assignment cohort")
    silver_table, silver = _source_table(source / "silver" / _TARGET, pins["silver"])
    _, gold = _source_table(source / "gold" / _TARGET, pins["gold"])
    corrected_silver, corrected_gold = _project_pair(
        silver, gold, assignments, parents, regression
    )
    outputs = {
        "target_silver": _write_and_check(
            destination / "silver" / _TARGET,
            corrected_silver,
            silver_table.metadata().partition_columns,
        ),
        "target_gold": _write_and_check(destination / "gold" / _TARGET, corrected_gold),
    }
    for layer, data, fields in (
        ("silver", corrected_silver, composite_classification_fields("3.7.0", "1.7.0")),
        ("gold", corrected_gold, composite_classification_fields_for_version("1.7.0")),
    ):
        projection = data.select(("target_id", "entity_id", "content_hash", *fields))
        outputs[f"composite_{layer}_classification_projection"] = _write_and_check(
            destination / layer / _PROJECTION, projection
        )
    physical_gold = DeltaTable(str(destination / "gold" / _TARGET)).to_pyarrow_table()
    counts = _verify_regression(
        gold, physical_gold, regression, destination / "regression-15101.csv"
    )
    return {
        "issue": 15101,
        "source": str(source),
        "destination": str(destination),
        "tables": outputs,
        **counts,
        "scientific_accuracy": "NOT_ASSESSED",
        "production_cutover": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Frozen data/output root")
    parser.add_argument(
        "destination", type=Path, help="Separate working data/output root"
    )
    parser.add_argument("--evidence", type=Path, default=Path("reports/evidence"))
    args = parser.parse_args()
    receipt = materialize(args.source, args.destination, args.evidence)
    args.destination.joinpath("classification-15101.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
