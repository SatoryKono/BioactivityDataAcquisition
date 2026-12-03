"""Generate an unaccepted EX-007 candidate from the pinned local CSVs."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
OUTPUT = ROOT / "configs/reference/iuphar/extended-v3"
VERSION = "extended-v1"
RULE = "ex-007-csv-literal-v3"
HEADERS = {
    "_IUPHAR_family.csv": (
        "family_id",
        "family_name",
        "family_name_backup",
        "parent_family_id",
        "subfamily_id",
        "target_id",
        "type",
        "type_index",
        "Type_name",
    ),
    "_IUPHAR_target.csv": (
        "ensembl_gene",
        "entrez_gene",
        "Type_name",
        "type_index",
        "type",
        "target_name",
        "target_id",
        "synonyms",
        "swissprot",
        "subunit_id",
        "name",
        "HGNC_NAME",
        "HGNC_ID",
        "gene_name",
        "family_name",
        "family_id",
    ),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()


def _collect_row_facts(
    facts: dict[tuple, list[int]], filename: str, number: int, row: dict[str, str]
) -> None:
    def add(kind: str, values: tuple[str, ...], filename: str, row: int) -> None:
        if all(values):
            facts.setdefault((kind, *values, filename), []).append(row)

    families = [value.strip() for value in row["family_id"].split("|")]
    targets = [value.strip() for value in row["target_id"].split("|")]
    if filename == "_IUPHAR_family.csv":
        add(
            "family",
            (row["family_id"].strip(), row["family_name"].strip()),
            filename,
            number,
        )
        for parent in row["parent_family_id"].split("|"):
            add(
                "family_edge",
                (row["family_id"].strip(), parent.strip()),
                filename,
                number,
            )
    # Two independent lists do not identify their pairwise association.
    if len(targets) == 1 or len(families) == 1:
        for target in targets:
            for family in families:
                add("membership", (target, family), filename, number)


def _collect_facts(content: dict[str, bytes]) -> tuple[dict, dict]:
    facts: dict[tuple, list[int]] = {}
    ledger: dict[tuple, list[int]] = {}

    for filename in HEADERS:
        stream = io.StringIO(content[filename].decode("utf-8-sig"), newline="")
        reader = csv.DictReader(stream, strict=True)
        if tuple(reader.fieldnames or ()) != HEADERS[filename]:
            raise ValueError(f"unexpected CSV headers: {filename}")
        for number, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"invalid CSV record {number}: {filename}")
            ledger.setdefault(
                (
                    filename,
                    row["target_id"],
                    row["family_id"],
                    row["type"],
                    row["Type_name"],
                    row["type_index"],
                ),
                [],
            ).append(number)
            _collect_row_facts(facts, filename, number, row)

    return facts, ledger


def _identity_facts(content: bytes, source_hash: str) -> list[dict]:
    filename = "_IUPHAR_target.csv"
    reader = csv.DictReader(
        io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True
    )
    fields = (
        "target_id",
        "ensembl_gene",
        "entrez_gene",
        "swissprot",
        "subunit_id",
        "HGNC_NAME",
        "HGNC_ID",
        "gene_name",
        "name",
        "target_name",
        "synonyms",
    )
    return [
        {
            "values": {field: row[field] for field in fields},
            "status": "unresolved",
            "provenance": {
                "source": f"../2026.3.1/sources/reviewed/{filename}",
                "source_sha256": source_hash,
                "source_records": [number],
                "rule_version": RULE,
                "data_version": VERSION,
            },
        }
        for number, row in enumerate(reader, 2)
    ]


def _render_records(
    facts: dict, ledger: dict, hashes: dict[str, str]
) -> tuple[list, list]:
    fields = {
        "family": ("family_id", "name"),
        "family_edge": ("child_family_id", "parent_family_id"),
        "membership": ("target_id", "family_id"),
    }

    def provenance(filename: str, rows: list[int]) -> dict:
        return {
            "source": f"../2026.3.1/sources/reviewed/{filename}",
            "source_sha256": hashes[filename],
            "source_records": rows,
            "rule_version": RULE,
            "data_version": VERSION,
        }

    relations = []
    for key, rows in sorted(facts.items()):
        kind, *parts, filename = key
        relation = {"kind": kind, **dict(zip(fields[kind], parts, strict=True))}
        if kind == "membership":
            relation.update(taxon=None, entity="target", component=None)
        relation["provenance"] = provenance(filename, rows)
        relations.append(relation)
    type_ledger = [
        {
            "target_id": target,
            "family_id": family,
            "type": type_value,
            "Type_name": type_name,
            "type_index": type_index,
            "status": "unresolved",
            "provenance": provenance(filename, rows),
        }
        for (
            filename,
            target,
            family,
            type_value,
            type_name,
            type_index,
        ), rows in sorted(ledger.items())
    ]
    return relations, type_ledger


def build(source: Path) -> tuple[dict, dict]:
    files = tuple(HEADERS)
    content = {name: (source / name).read_bytes() for name in files}
    hashes = {name: digest(data) for name, data in content.items()}
    facts, ledger = _collect_facts(content)
    relations, type_ledger = _render_records(facts, ledger, hashes)
    status = {
        "deterministic": True,
        "provenance_tracked": True,
        "curator_reviewed": False,
        "acceptance": None,
    }
    snapshot = {
        "artifact": "bioetl_iuphar_extended_candidate_snapshot",
        "schema_version": 3,
        "data_version": VERSION,
        **status,
        "source_record_numbering": "one-based CSV record number; header is record 1",
        "identity_edges": [],
        "source_identity_facts": _identity_facts(
            content["_IUPHAR_target.csv"], hashes["_IUPHAR_target.csv"]
        ),
        "coverage": [],
        "relations": relations,
        "type_ledger": type_ledger,
    }
    profile = {
        "artifact": "bioetl_iuphar_extended_candidate_profile",
        "schema_version": 3,
        "data_version": VERSION,
        "rule_version": RULE,
        **status,
        "snapshot": {"path": "snapshot.json", "sha256": digest(encoded(snapshot))},
        "sources": {
            name: {
                "path": f"../2026.3.1/sources/reviewed/{name}",
                "sha256": hashes[name],
            }
            for name in files
        },
    }
    return snapshot, profile


def main() -> None:
    snapshot, profile = build(SOURCE)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, value in (
        ("snapshot.json", snapshot),
        ("candidate-profile.json", profile),
    ):
        (OUTPUT / name).write_bytes(encoded(value))


if __name__ == "__main__":
    main()
