"""Read the RF-002 controls from completed, isolated V40 and V37 Delta tables."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from deltalake import DeltaTable

from bioetl.domain.normalization import target_curated_membership as curated
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    WORKING_REVIEW_REASON,
    WORKING_REVIEW_RULE,
    WORKING_REVIEW_SOURCE,
)

EXPECTED = {
    "CHEMBL227": ("Receptor", "G protein-coupled receptors"),
    "CHEMBL263": ("Receptor", "G protein-coupled receptors"),
    "CHEMBL2111": ("Enzyme", "Translocase"),
    "CHEMBL2112": ("Enzyme", "Translocase"),
    "CHEMBL3039": ("Enzyme", "Translocase"),
    "CHEMBL2365": ("Ion Channel", "Other ion channels"),
    "CHEMBL4745": ("Ion Channel", "Other ion channels"),
    "CHEMBL4977": ("Other Protein Target", "Transcription factors"),
    "CHEMBL2065": ("Enzyme", "Hydrolase"),
}
WORKING = {"CHEMBL3041": "G protein-coupled receptors", "CHEMBL4271": "SLC"}
KEYS = set(EXPECTED) | set(WORKING) | {"CHEMBL3255"}


def _read(root: Path, layer: str):
    table = DeltaTable(str(root / "data/output" / layer / "chembl/target"))
    rows = {
        row["target_id"]: row
        for row in table.to_pyarrow_table(
            filters=[("target_id", "in", sorted(KEYS))]
        ).to_pylist()
        if row.get("_is_current", True)
    }
    return rows, {"delta_id": table.metadata().id, "version": table.version()}


def _entry(layer, key, row, old):
    evidence = json.loads(row["target_subclass_evidence"] or "{}")
    official = [
        field
        for field, value in old.items()
        if (field.startswith("iuphar_") or field == "decision_status")
        and row.get(field) != value
    ]
    validity = valid_effective_subclasses(
        row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
    )
    pair = (row["effective_class"], row["target_working_subclass"])
    labels = json.loads(row["effective_subclasses"] or "[]")
    no_fallback = "candidate_cascade" not in evidence
    specific = key in EXPECTED and all(
        (
            pair == EXPECTED[key],
            labels == [EXPECTED[key][1]],
            evidence.get("source") == curated.SOURCE,
            evidence.get("rule_version") == curated.RULE,
            evidence.get("reason") == "exact_component_review",
            no_fallback,
        )
    )
    membership = key in WORKING and all(
        (
            row["target_working_subclass"] == WORKING[key],
            evidence.get("source") == WORKING_REVIEW_SOURCE,
            evidence.get("rule_version") == WORKING_REVIEW_RULE,
            evidence.get("reason") == WORKING_REVIEW_REASON,
            no_fallback,
        )
    )
    held = key == "CHEMBL3255" and all(
        (
            row["target_working_subclass"] is None,
            evidence.get("owner_review_hold", {}).get("reason") is not None,
            no_fallback,
        )
    )
    return {
        "layer": layer,
        "target_id": key,
        "candidate_class": pair[0],
        "candidate_working": pair[1],
        "effective_subclasses": labels,
        "candidate_status": row["target_subclass_status"],
        "source": evidence.get("source"),
        "rule_version": evidence.get("rule_version"),
        "reason": evidence.get("reason"),
        "references": evidence.get("references"),
        "owner_review_hold": evidence.get("owner_review_hold"),
        "capture_before_cascade": no_fallback,
        "component_id": row.get("primary_component_id"),
        "taxon": row.get("taxonomy_id"),
        "accessions": row.get("component_accessions"),
        "profile": row.get("target_class_profile_sha256"),
        "official_or_decision_changes": official,
        "valid_projection": validity,
        "passed": not official and validity and (specific or membership or held),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt-root", type=Path, required=True)
    parser.add_argument("--legacy-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (args.attempt_root / "exit-code.txt").read_text().strip() != "0":
        raise ValueError("Candidate workflow did not exit successfully")
    report = {"state": "PHYSICAL_SOURCE_VERIFIED", "layers": {}}
    entries = []
    failures = []
    for layer in ("silver", "gold"):
        current, pin = _read(args.attempt_root, layer)
        baseline, ref = _read(args.legacy_root, layer)
        source_keys = KEYS - ({"CHEMBL2065"} if layer == "gold" else set())
        if set(current) != source_keys or set(baseline) != source_keys:
            failures.append(
                {
                    "layer": layer,
                    "reason": "cohort/key drift",
                    "actual": sorted(current),
                    "baseline": sorted(baseline),
                    "expected": sorted(source_keys),
                }
            )
        for key in sorted(source_keys & current.keys() & baseline.keys()):
            entry = _entry(layer, key, current[key], baseline[key])
            entries.append(entry)
            if not entry["passed"]:
                failures.append(entry)
        report["layers"][layer] = {
            "candidate": pin,
            "legacy": ref,
            "expected_keys": sorted(source_keys),
            "actual_keys": sorted(current),
        }
    report["entries"] = entries
    report["failures"] = failures
    report["status"] = "PASS" if not failures else "FAIL"
    raw = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode()
    with args.output.open("xb") as stream:
        stream.write(raw)
    print(args.output, hashlib.sha256(raw).hexdigest(), report["status"])
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
