"""Lossless parsing of the two local supplemental IUPHAR CSV sources.

Parsing establishes source facts only; it does not approve any relation.
Record numbers are one-based data records, excluding the header and counting
blank records. Raw record bytes include the original line ending, if present.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

TARGET_HEADER = (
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
)
FAMILY_HEADER = (
    "family_id",
    "family_name",
    "family_name_backup",
    "parent_family_id",
    "subfamily_id",
    "target_id",
    "type",
    "type_index",
    "Type_name",
)
_HEADERS = {"_IUPHAR_target.csv": TARGET_HEADER, "_IUPHAR_family.csv": FAMILY_HEADER}
_LIST_FIELDS = {
    "_IUPHAR_target.csv": frozenset(
        {
            "ensembl_gene",
            "entrez_gene",
            "synonyms",
            "swissprot",
            "subunit_id",
            "HGNC_ID",
        }
    ),
    "_IUPHAR_family.csv": frozenset({"parent_family_id", "subfamily_id", "target_id"}),
}


@dataclass(frozen=True, slots=True)
class Diagnostic:
    field: str
    token: str
    code: str


@dataclass(frozen=True, slots=True)
class SupplementalRecord:
    record_number: int
    raw: bytes
    sha256: str
    fields: Mapping[str, str]
    tokens: Mapping[str, tuple[str, ...]]
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True, slots=True)
class SupplementalCsv:
    source_name: str
    raw: bytes
    sha256: str
    records: tuple[SupplementalRecord, ...]


def _list_tokens(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    tokens = []
    start = 0
    backslashes = 0
    for index, char in enumerate(value):
        if char == "|" and backslashes % 2 == 0:
            tokens.append(value[start:index])
            start = index + 1
        backslashes = backslashes + 1 if char == "\\" else 0
    tokens.append(value[start:])
    return tuple(tokens)


def parse_supplemental_csv(raw: bytes, source_name: str) -> SupplementalCsv:
    """Parse source bytes without IO, normalizing neither identities nor tokens."""
    if source_name not in _HEADERS:
        raise ValueError("unsupported supplemental CSV source")
    stream = io.StringIO(raw.decode("utf-8"), newline="")
    reader = csv.reader(stream, strict=True)
    try:
        header = next(reader, None)
        if header is None or tuple(header) != _HEADERS[source_name]:
            raise ValueError("unsupported supplemental CSV header")
        records = []
        number = 0
        while True:
            start = stream.tell()
            row = next(reader, None)
            if row is None:
                break
            number += 1
            if len(row) != len(header):
                raise ValueError(f"invalid supplemental CSV width at record {number}")
            end = stream.tell()
            stream.seek(start)
            record_raw = stream.read(end - start).encode("utf-8")
            fields = dict(zip(header, row, strict=True))
            tokens = {
                name: _list_tokens(value)
                for name, value in fields.items()
                if name in _LIST_FIELDS[source_name]
            }
            diagnostics = []
            for token in tokens.get("entrez_gene", ()):
                if token.strip() and not re.fullmatch(r"[0-9]+", token.strip()):
                    diagnostics.append(
                        Diagnostic("entrez_gene", token, "invalid_entrez_gene")
                    )
            for token in tokens.get("swissprot", ()):
                if "_" in token.strip():
                    diagnostics.append(
                        Diagnostic("swissprot", token, "uniprot_entry_name")
                    )
            records.append(
                SupplementalRecord(
                    number,
                    record_raw,
                    hashlib.sha256(record_raw).hexdigest(),
                    MappingProxyType(fields),
                    MappingProxyType(tokens),
                    tuple(diagnostics),
                )
            )
    except csv.Error as exc:
        raise ValueError(f"invalid supplemental CSV: {exc}") from exc
    return SupplementalCsv(
        source_name, raw, hashlib.sha256(raw).hexdigest(), tuple(records)
    )
