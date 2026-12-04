"""Parse pinned raw records and derive species-scoped identifier edges."""

from __future__ import annotations

import csv
import io
import re

from iuphar_target_class.identifier_normalization import (
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    parse_uniprot_isoform,
)
from iuphar_target_class.reference_catalog import (
    IdentityEdge,
    Limits,
    Provenance,
    Scope,
)

SOURCE = "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
TARGET_ID = "Target id"
HGNC_ID = "HGNC id"
COLUMNS = {
    "9606": ("Human SwissProt", "Human Entrez Gene", "Human Ensembl Gene"),
    "10116": ("Rat SwissProt", "Rat Entrez Gene", "Rat Ensembl Gene"),
    "10090": ("Mouse SwissProt", "Mouse Entrez Gene", "Mouse Ensembl Gene"),
}


def source_rows(raw: bytes) -> list[tuple[int, dict[str, str]]]:
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    version = next(reader, None)
    if version != ["# GtoPdb Version: 2026.3.1 - published: 2026-10-12"]:
        raise ValueError("unexpected raw source version")
    headers = next(reader, None)
    required = {
        TARGET_ID,
        "Family id",
        "Subunit id",
        "Subunit name",
        HGNC_ID,
        "HGNC symbol",
    }
    required.update(column for columns in COLUMNS.values() for column in columns)
    if (
        headers is None
        or len(headers) != len(set(headers))
        or not required <= set(headers)
    ):
        raise ValueError("unexpected raw source headers")
    rows = []
    for number, values in enumerate(reader, 3):
        if len(values) != len(headers):
            raise ValueError("invalid raw source record")
        rows.append((number, dict(zip(headers, values, strict=True))))
    return rows


def _hgnc_edge(
    target: str, token: str, number: int, digest: str
) -> IdentityEdge | None:
    if re.fullmatch(r"[1-9]\d*", token, re.ASCII) is None:
        return None
    origin = Provenance(
        SOURCE + "#" + HGNC_ID, str(number), digest, "unreviewed:raw-species-v1"
    )
    return IdentityEdge(
        target, Scope("hgnc", "id", "9606", "target"), "HGNC:" + token, origin
    )


def _taxon_edges(
    row: dict[str, str],
    target: str,
    number: int,
    taxon: str,
    columns: tuple[str, ...],
    digest: str,
) -> tuple[list[IdentityEdge], int]:
    specs = [
        (columns[0], "uniprot", "accession", parse_uniprot_isoform),
        (columns[1], "entrez", "gene_id", parse_entrez_gene),
        (columns[2], "ensembl", "gene_id", parse_ensembl_gene),
    ]
    if taxon == "9606":
        specs.append(("HGNC symbol", "hgnc", "name", parse_approved_symbol))
    edges: list[IdentityEdge] = []
    excluded = 0
    for column, namespace, field, parse in specs:
        token = row[column].strip()
        if not token:
            continue
        parsed = parse(token)
        if not parsed.valid or parsed.isoform_suffix or parsed.version:
            excluded += 1
            continue
        assert parsed.value is not None
        origin = Provenance(
            SOURCE + "#" + column, str(number), digest, "unreviewed:raw-species-v1"
        )
        edges.append(
            IdentityEdge(
                target, Scope(namespace, field, taxon, "target"), parsed.value, origin
            )
        )
    if taxon == "9606" and row[HGNC_ID].strip():
        hgnc_edge = _hgnc_edge(target, row[HGNC_ID].strip(), number, digest)
        if hgnc_edge is not None:
            edges.append(hgnc_edge)
        else:
            excluded += 1
    return edges, excluded


def raw_edges(
    rows: list[tuple[int, dict[str, str]]], limits: Limits, digest: str
) -> tuple[list[IdentityEdge], int, int]:
    # A target appearing as a complex anywhere cannot be reduced to its components.
    complex_ids = {
        row[TARGET_ID].strip()
        for _, row in rows
        if row["Subunit id"].strip() or row["Subunit name"].strip()
    }
    edges: list[IdentityEdge] = []
    excluded = subunits = 0
    for number, row in rows:
        target = row[TARGET_ID].strip()
        if target in complex_ids or re.fullmatch(r"[1-9]\d*", target, re.ASCII) is None:
            subunits += int(target in complex_ids)
            continue
        for taxon, columns in COLUMNS.items():
            taxon_edges, taxon_excluded = _taxon_edges(
                row, target, number, taxon, columns, digest
            )
            edges.extend(taxon_edges)
            excluded += taxon_excluded
            if len(edges) > limits.max_records:
                raise ValueError("raw candidate resource_limit")
    return edges, excluded, subunits
