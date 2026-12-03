"""Rebuild isolated candidate facts from their pinned CSV sources."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping

_EXTENDED_FAMILY_CSV = "_IUPHAR_family.csv"
_EXTENDED_TARGET_CSV = "_IUPHAR_target.csv"


def _add_extended_candidate_relations(
    facts: dict[tuple[str, ...], list[int]],
    row: dict[str, str],
    filename: str,
    number: int,
    *,
    family_source: bool,
) -> None:
    def add(kind: str, values: tuple[str, ...]) -> None:
        if all(values):
            facts.setdefault((kind, *values, filename), []).append(number)

    targets = [value.strip() for value in row["target_id"].split("|")]
    families = [value.strip() for value in row["family_id"].split("|")]
    if family_source:
        family_id = row["family_id"].strip()
        add("family", (family_id, row["family_name"].strip()))
        for parent in row["parent_family_id"].split("|"):
            add("family_edge", (family_id, parent.strip()))
    if len(targets) == 1 or len(families) == 1:
        for target_id in targets:
            for family_id in families:
                add("membership", (target_id, family_id))


def _collect_extended_candidate_facts(
    raw_sources: Mapping[str, bytes],
) -> tuple[dict[tuple[str, ...], list[int]], dict[tuple[str, ...], list[int]]]:
    """Collect literal relations and type evidence from the verified CSVs."""
    facts: dict[tuple[str, ...], list[int]] = {}
    ledger: dict[tuple[str, ...], list[int]] = {}
    headers = {
        _EXTENDED_FAMILY_CSV: (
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
        _EXTENDED_TARGET_CSV: (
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

    family, target = _EXTENDED_FAMILY_CSV, _EXTENDED_TARGET_CSV
    for filename in (family, target):
        stream = io.StringIO(raw_sources[filename].decode("utf-8-sig"), newline="")
        reader = csv.DictReader(stream, strict=True)
        if tuple(reader.fieldnames or ()) != headers[filename]:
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
            _add_extended_candidate_relations(
                facts, row, filename, number, family_source=filename == family
            )
    return facts, ledger


def _rebuild_extended_candidate(
    raw_sources: Mapping[str, bytes], sources: Mapping[str, object], *, version: int = 2
) -> bytes:
    """Independently reproduce the explicitly versioned literal CSV projection."""
    if type(version) is not int or version not in (2, 3):
        raise ValueError("unsupported extended candidate rebuild version")
    facts, ledger = _collect_extended_candidate_facts(raw_sources)
    fields = {
        "family": ("family_id", "name"),
        "family_edge": ("child_family_id", "parent_family_id"),
        "membership": ("target_id", "family_id"),
    }

    def provenance(filename: str, rows: list[int]) -> dict[str, object]:
        source = sources[filename]
        assert isinstance(source, dict)
        return {
            "source": source["path"],
            "source_sha256": source["sha256"],
            "source_records": rows,
            "rule_version": f"ex-007-csv-literal-v{version}",
            "data_version": "extended-v1",
        }

    relations = []
    for key, rows in sorted(facts.items()):
        kind, *parts, filename = key
        relation: dict[str, object] = {
            "kind": kind,
            **dict(zip(fields[kind], parts, strict=True)),
        }
        if kind == "membership":
            relation.update(taxon=None, entity="target", component=None)
        relation["provenance"] = provenance(filename, rows)
        relations.append(relation)
    type_ledger = [
        {
            "target_id": target_id,
            "family_id": family_id,
            "type": type_value,
            "Type_name": type_name,
            "type_index": type_index,
            "status": "unresolved",
            "provenance": provenance(filename, rows),
        }
        for (
            filename,
            target_id,
            family_id,
            type_value,
            type_name,
            type_index,
        ), rows in sorted(ledger.items())
    ]
    snapshot = {
        "artifact": "bioetl_iuphar_extended_candidate_snapshot",
        "schema_version": version,
        "data_version": "extended-v1",
        "acceptance": None,
        "deterministic": True,
        "provenance_tracked": True,
        "curator_reviewed": False,
        "source_record_numbering": "one-based CSV record number; header is record 1",
        "identity_edges": [],
        "coverage": [],
        "relations": relations,
        "type_ledger": type_ledger,
    }
    if version == 3:
        target_rows = csv.DictReader(
            io.StringIO(
                raw_sources[_EXTENDED_TARGET_CSV].decode("utf-8-sig"), newline=""
            ),
            strict=True,
        )
        identity_fields = (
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
        snapshot["source_identity_facts"] = [
            {
                "values": {field: row[field] for field in identity_fields},
                "status": "unresolved",
                "provenance": provenance(_EXTENDED_TARGET_CSV, [number]),
            }
            for number, row in enumerate(target_rows, 2)
        ]
    return (
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
