"""Validate reviewed input provenance pins and admission decisions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from iuphar_target_class.stage0.io import sha256_bytes as sha256

from ._artifact_fields import require_sha256
from .supplemental_csv import SupplementalCsv, SupplementalRecord

_TARGET_CSV = "_IUPHAR_target.csv"
_FAMILY_CSV = "_IUPHAR_family.csv"


def _decision(
    row: Mapping[str, object],
) -> Literal["accepted", "rejected_with_proof", "unresolved"]:
    decision = row["decision"]
    if decision == "accepted":
        return "accepted"
    if decision == "rejected_with_proof":
        return "rejected_with_proof"
    if decision == "unresolved":
        return "unresolved"
    raise ValueError("invalid admission decision")


def _pinned_sources(
    doc: dict[str, object], sources: Mapping[str, bytes]
) -> dict[str, str]:
    pins = doc["source_sha256"]
    if (
        not isinstance(pins, dict)
        or not pins
        or any(not isinstance(k, str) or not k.strip() for k in pins)
    ):
        raise ValueError("extended reviewed inputs require named source digests")
    hashes = {name: require_sha256(digest) for name, digest in pins.items()}
    if set(sources) != set(hashes) or any(
        not isinstance(sources[name], bytes) or sha256(sources[name]) != digest
        for name, digest in hashes.items()
    ):
        raise ValueError("extended reviewed source digest mismatch")
    return hashes


def _reviewed_identity_valid(
    assertion: dict[str, object], source: str, record: SupplementalRecord
) -> bool:
    fields, tokens = record.fields, record.tokens
    identity_fields = {
        ("ensembl", "gene_id"): "ensembl_gene",
        ("entrez", "gene_id"): "entrez_gene",
        ("hgnc", "name"): "HGNC_NAME",
        ("gene", "gene_name"): "gene_name",
        ("gene", "synonym"): "synonyms",
    }
    scope = assertion["scope"]
    if not isinstance(scope, dict):
        raise ValueError("reviewed scope must be an object")
    field = identity_fields.get((scope["namespace"], scope["field"]))
    if source != _TARGET_CSV or field is None:
        return False
    values = tokens.get(field, (fields[field],))
    return (
        fields["target_id"] == assertion["target_id"] and assertion["value"] in values
    )


def _reviewed_row_valid(
    kind: str, assertion: dict[str, object], source: str, record: SupplementalRecord
) -> bool:
    fields, tokens = record.fields, record.tokens
    if kind == "identity_edges":
        return _reviewed_identity_valid(assertion, source, record)
    if kind == "memberships":
        if source == _TARGET_CSV:
            return bool(
                fields["target_id"] == assertion["target_id"]
                and fields["family_id"] == assertion["family_id"]
            )
        return (
            fields["family_id"] == assertion["family_id"]
            and assertion["target_id"] in tokens["target_id"]
        )
    if kind == "family_graph":
        return (
            source == _FAMILY_CSV
            and fields["family_id"] == assertion["child_family_id"]
            and assertion["parent_family_id"] in tokens["parent_family_id"]
        )
    return (
        source == _TARGET_CSV
        and fields["target_id"] == assertion["target_id"]
        and fields["Type_name"] == assertion["type_name"]
        and (fields["type_index"] or None) == assertion["type_index"]
    )


def _reviewed_record(
    assertion: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> tuple[str, SupplementalRecord]:
    provenance = assertion["provenance"]
    if not isinstance(provenance, dict):
        raise ValueError("reviewed provenance must be an object")
    source = provenance["source"]
    number = provenance["source_row"]
    if (
        not isinstance(source, str)
        or not isinstance(number, str)
        or not number.isascii()
        or not number.isdecimal()
        or str(int(number)) != number
    ):
        raise ValueError("review source row must be a positive record number")
    index = int(number) - 1
    if source not in parsed or index < 0 or index >= len(parsed[source].records):
        raise ValueError("review source row does not exist")
    return source, parsed[source].records[index]


def _validate_reviewed_document(
    doc: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> None:
    """Bind supported reviewed relations to the exact cited data record.

    Taxon, entity and component are review scope, not columns in these CSVs;
    source row verification does not independently establish that scope.
    """
    if doc["coverage"] or doc["ledger"]:
        raise ValueError(
            "coverage and ledger relations cannot be verified from CSV rows"
        )
    for kind in ("identity_edges", "memberships", "family_graph", "type_assertions"):
        assertions = doc[kind]
        if not isinstance(assertions, list):
            raise ValueError("reviewed relations must be a list")
        for assertion in assertions:
            if not isinstance(assertion, dict):
                raise ValueError("reviewed relation must be an object")
            source, record = _reviewed_record(assertion, parsed)
            if not _reviewed_row_valid(kind, assertion, source, record):
                raise ValueError(
                    f"{kind} differs from its pinned source row or is unsupported"
                )


def _validate_supplemental_candidate_assertion(
    kind: str, assertion: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> None:
    if kind == "identity_edges":
        raise ValueError(
            "supplemental identities need separate scope and collision proof"
        )
    if kind in {"memberships", "type_assertions"} and (
        assertion.get("taxon"),
        assertion.get("entity"),
        assertion.get("component"),
    ) != (None, "target", None):
        raise ValueError("supplemental annotations need separate scope proof")
    source, record = _reviewed_record(assertion, parsed)
    if not _reviewed_row_valid(kind, assertion, source, record):
        raise ValueError(f"{kind} differs from its pinned source row")


def _validate_candidate_type_pairs(
    review: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> None:
    pairs = review["type_pairs"]
    if not isinstance(pairs, list):
        raise ValueError("candidate type pairs must be a list")
    for pair in pairs:
        if not isinstance(pair, dict):
            raise ValueError("candidate type pair must be an object")
        _, record = _reviewed_record(pair, parsed)
        if (record.fields["Type_name"], record.fields["type_index"]) != (
            pair["type_name"],
            pair["type_index"],
        ):
            raise ValueError("type pair differs from its pinned source row")
