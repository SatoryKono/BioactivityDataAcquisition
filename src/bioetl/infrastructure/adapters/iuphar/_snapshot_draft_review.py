"""Validate unapproved IUPHAR source observations."""

from __future__ import annotations

from collections.abc import Mapping

from iuphar_target_class.reference_catalog import Limits, ReferenceCatalog

from ._manifest import header, object_document, sha256
from .supplemental_csv import SupplementalCsv, parse_supplemental_csv

_SOURCE_NAMES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})


def _valid_draft_rules(rules: object) -> bool:
    return (
        isinstance(rules, list)
        and bool(rules)
        and all(isinstance(rule, str) and rule.strip() for rule in rules)
    )


def _validate_row(
    row: dict[str, object],
    parsed: Mapping[str, SupplementalCsv],
    seen: set[tuple[str, int]],
) -> None:
    if set(row) != {
        "decision",
        "record_sha256",
        "rules",
        "source",
        "source_row",
        "source_sha256",
    }:
        raise ValueError("invalid draft observation fields")
    name, number, rules = row["source"], row["source_row"], row["rules"]
    if (
        not isinstance(name, str)
        or name not in parsed
        or type(number) is not int
        or not 1 <= number <= len(parsed[name].records)
        or not _valid_draft_rules(rules)
        or row["decision"] != "unresolved"
    ):
        raise ValueError("invalid draft observation")
    if (name, number) in seen:
        raise ValueError("duplicate draft source record")
    seen.add((name, number))
    if (
        row["source_sha256"] != parsed[name].sha256
        or row["record_sha256"] != parsed[name].records[number - 1].sha256
    ):
        raise ValueError("draft observation digest mismatch")


def parse_draft_observations(
    raw: bytes, *, sources: Mapping[str, bytes], limits: Limits
) -> ReferenceCatalog:
    """Verify unapproved observations without turning them into reference facts."""
    doc = object_document(raw)
    header(doc, "bioetl_iuphar_draft_observations")
    if (
        set(doc)
        != {
            "artifact",
            "schema_version",
            "status",
            "source_sha256",
            "blanket_policy",
            "ledger",
        }
        or doc["status"] != "DRAFT"
    ):
        raise ValueError("invalid draft observations schema")
    if doc["blanket_policy"] != {
        "status": "unreviewed",
        "scope": "all source records, including records not in ledger",
        "effect": "No identity, membership, family edge, type, coverage or rejection is approved or inferred.",
    }:
        raise ValueError("invalid draft blanket policy")
    if set(sources) != _SOURCE_NAMES or doc["source_sha256"] != {
        name: sha256(data) for name, data in sources.items()
    }:
        raise ValueError("draft source digest mismatch")
    parsed = {
        name: parse_supplemental_csv(data, name) for name, data in sources.items()
    }
    rows = doc.get("ledger")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("reviewed inputs require a list of objects: ledger")
    seen: set[tuple[str, int]] = set()
    for row in rows:
        _validate_row(row, parsed, seen)
    return ReferenceCatalog((), (), (), (), (), (), limits)
