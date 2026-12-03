"""Index bounded EX-005 decisions without admitting entire source rows."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "configs/reference/iuphar/extended-v1"
TARGET = "_IUPHAR_target.csv"
FAMILY = "_IUPHAR_family.csv"


def build_index(base: Path) -> dict:
    """Bind each scoped decision to a source record and its review artifact."""
    names = (
        "reviewed-inputs.json",
        "ledger-source-evidence.json",
        "self-review-calm.json",
        "self-review-hmgcr.json",
        "self-review-misc.json",
        "self-review-pathway-0104.json",
        "self-review-pathway-human-types.json",
        "self-review-pathway-rodent-types.json",
        "self-review-pathway-species-pairs.json",
    )
    raw = {name: (base / name).read_bytes() for name in names}
    docs = {name: json.loads(content) for name, content in raw.items()}
    source_hash = hashlib.sha256(raw["ledger-source-evidence.json"]).hexdigest()
    for name in names[2:]:
        if docs[name]["ledger_source_evidence_sha256"] != source_hash:
            raise ValueError(f"{name} refers to a different ledger evidence artifact")

    ledger = docs["reviewed-inputs.json"]["ledger"]
    evidence = docs["ledger-source-evidence.json"]["entries"]
    by_key = {(row["source"], row["source_row"]): row for row in evidence}
    if len(by_key) != len(evidence) or len(ledger) != len(evidence):
        raise ValueError("duplicate or missing source evidence")
    cases = {}
    for row in ledger:
        key = row["source"], row["source_row"]
        original = by_key.get(key)
        if (
            key in cases
            or original is None
            or any(
                original[field] != row[field]
                for field in ("record_sha256", "source_sha256", "rules", "decision")
            )
        ):
            raise ValueError("ledger and source evidence differ")
        fields = original["source_fields"]
        cases[key] = {
            **row,
            "target_id": fields.get("target_id", ""),
            "family_id": fields.get("family_id", ""),
            "scoped_decisions": [],
        }

    def add(source: str, row: int, artifact: str, decision: str, claim: str) -> None:
        try:
            case = cases[source, row]
        except KeyError as exc:
            raise ValueError(
                f"review refers to unselected record {source}:{row}"
            ) from exc
        case["scoped_decisions"].append(
            {"artifact": artifact, "decision": decision, "claim": claim}
        )

    name = "self-review-calm.json"
    for item in docs[name]["entries"]:
        key = TARGET, item["source_row"]
        if cases[key]["record_sha256"] != item["record_sha256"]:
            raise ValueError("CALM record hash mismatch")
        add(
            *key, name, item["identity"], f"{item['hgnc_name']} identity as target 2351"
        )
        add(
            *key,
            name,
            item["target_accession"],
            f"target 2351 accession {item['swissprot']}",
        )

    name = "self-review-pathway-0104.json"
    pathway = docs[name]
    for target, numbers in pathway["target_records_by_id"].items():
        for row in numbers:
            if cases[TARGET, row]["target_id"] != target:
                raise ValueError("pathway target differs from ledger")
            add(
                TARGET,
                row,
                name,
                pathway["decision"],
                f"target {target} source family 0104",
            )
    family_review = pathway["family_type_review"]
    add(
        FAMILY,
        pathway["family_source_row"],
        name,
        family_review["decision"],
        "propagate family Enzyme.Isomerase type to every member",
    )

    for name in (
        "self-review-pathway-human-types.json",
        "self-review-pathway-rodent-types.json",
    ):
        for item in docs[name]["entries"]:
            for row in item["source_rows"]:
                if cases[TARGET, row]["target_id"] != item["target_id"]:
                    raise ValueError("type review target differs from ledger")
                add(
                    TARGET,
                    row,
                    name,
                    item["decision"],
                    f"{item['source_type']} for {item['uniprot']} (EC {', '.join(item['ec'])})",
                )

    name = "self-review-pathway-species-pairs.json"
    for item in docs[name]["entries"]:
        for decision in ("same_species_rows", "cross_species_rows"):
            for row in item[decision]:
                if cases[TARGET, row]["target_id"] != item["target_id"]:
                    raise ValueError("species review target differs from ledger")
                add(
                    TARGET,
                    row,
                    name,
                    decision,
                    "gene/protein species-specific field pair",
                )

    name = "self-review-hmgcr.json"
    for decision, numbers in docs[name]["decisions"].items():
        for row in numbers:
            if cases[TARGET, row]["target_id"] != "639":
                raise ValueError("HMGCR review target differs from ledger")
            add(TARGET, row, name, decision, "HMGCR target 639 scoped assertion")

    name = "self-review-misc.json"
    for item in docs[name]["entries"]:
        key = item["source"], item["source_row"]
        if cases[key]["record_sha256"] != item["record_sha256"]:
            raise ValueError("miscellaneous record hash mismatch")
        for assertion in item["assertions"]:
            add(*key, name, assertion["decision"], assertion["claim"])

    if any(not item["scoped_decisions"] for item in cases.values()):
        raise ValueError("source record lacks a scoped decision")
    return {
        "artifact": "ex005_scoped_self_review_index",
        "status": "SCOPED_REVIEW_NOT_ADMISSION_OR_QUALIFICATION",
        "inputs_sha256": {
            name: hashlib.sha256(raw[name]).hexdigest() for name in names
        },
        "limitations": [
            "Each decision addresses only its named assertion. It is not acceptance of the complete source record or of unexamined fields.",
            "Source membership and same-species source comparisons establish consistency, not independent biological accuracy.",
            "The indexed review does not update the unresolved runtime ledger, qualify a method, authorize a snapshot, or constitute an acceptance receipt.",
        ],
        "entries": list(cases.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    index = build_index(BASE)
    with args.destination.open("x", encoding="utf-8") as stream:
        json.dump(index, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
