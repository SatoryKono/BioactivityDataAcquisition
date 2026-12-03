"""Species-scoped, unreviewed qualification facts from the pinned raw export.

This is deliberately separate from the v2/v3 candidate and from production
admission. A source digest authenticates bytes, not biological correctness.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from iuphar_target_class.identifier_normalization import (
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    parse_uniprot_isoform,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_catalog import (
    IdentityEdge,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

from ._manifest import checked_bytes, object_document, require_sha256

RAW_SHA256 = "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
_SOURCE = "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
_COLUMNS = {
    "9606": ("Human SwissProt", "Human Entrez Gene", "Human Ensembl Gene"),
    "10116": ("Rat SwissProt", "Rat Entrez Gene", "Rat Ensembl Gene"),
    "10090": ("Mouse SwissProt", "Mouse Entrez Gene", "Mouse Ensembl Gene"),
}


@dataclass(frozen=True, slots=True)
class RawCandidateQualification:
    """An incomplete in-memory index; neither acceptance nor coverage is claimed."""

    source_sha256: str
    snapshot: IndexedSnapshot
    excluded_cells: int
    excluded_subunit_rows: int


def _source_rows(raw: bytes) -> list[tuple[int, dict[str, str]]]:
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    version = next(reader, None)
    if version != ["# GtoPdb Version: 2026.3.1 - published: 2026-10-12"]:
        raise ValueError("unexpected raw source version")
    headers = next(reader, None)
    required = {"Target id", "Subunit id", "Subunit name", "HGNC id", "HGNC symbol"}
    required.update(column for columns in _COLUMNS.values() for column in columns)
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


def _complex_ids(rows: list[tuple[int, dict[str, str]]]) -> set[str]:
    # A target appearing as a complex anywhere cannot be reduced to its components.
    return {
        row["Target id"].strip()
        for _, row in rows
        if row["Subunit id"].strip() or row["Subunit name"].strip()
    }


def _hgnc_edge(target: str, token: str, number: int) -> IdentityEdge | None:
    if re.fullmatch(r"[1-9][0-9]*", token, re.ASCII) is None:
        return None
    origin = Provenance(
        _SOURCE + "#HGNC id", str(number), RAW_SHA256, "unreviewed:raw-species-v1"
    )
    return IdentityEdge(
        target, Scope("hgnc", "id", "9606", "target"), "HGNC:" + token, origin
    )


def _eligible_target(target: str, complex_ids: set[str]) -> bool:
    return (
        target not in complex_ids
        and re.fullmatch(r"[1-9][0-9]*", target, re.ASCII) is not None
    )


def _raw_edges(
    rows: list[tuple[int, dict[str, str]]], limits: Limits
) -> tuple[list[IdentityEdge], int, int]:
    complex_ids = _complex_ids(rows)
    edges: list[IdentityEdge] = []
    excluded = subunits = 0
    for number, row in rows:
        target = row["Target id"].strip()
        if not _eligible_target(target, complex_ids):
            subunits += int(target in complex_ids)
            continue
        for taxon, columns in _COLUMNS.items():
            specs = [
                (columns[0], "uniprot", "accession", parse_uniprot_isoform),
                (columns[1], "entrez", "gene_id", parse_entrez_gene),
                (columns[2], "ensembl", "gene_id", parse_ensembl_gene),
            ]
            if taxon == "9606":
                specs.append(("HGNC symbol", "hgnc", "name", parse_approved_symbol))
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
                    _SOURCE + "#" + column,
                    str(number),
                    RAW_SHA256,
                    "unreviewed:raw-species-v1",
                )
                edges.append(
                    IdentityEdge(
                        target,
                        Scope(namespace, field, taxon, "target"),
                        parsed.value,
                        origin,
                    )
                )
            if taxon == "9606" and row["HGNC id"].strip():
                hgnc_edge = _hgnc_edge(target, row["HGNC id"].strip(), number)
                if hgnc_edge is not None:
                    edges.append(hgnc_edge)
                else:
                    excluded += 1
            if len(edges) > limits.max_records:
                raise ValueError("raw candidate resource_limit")
    return edges, excluded, subunits


def _raw_snapshot(edges: list[IdentityEdge], limits: Limits) -> IndexedSnapshot:
    catalog = ReferenceCatalog(tuple(edges), (), (), (), (), (), limits)
    groups: dict[tuple[str, str], dict[str, set[str]]] = {}
    names = {
        ("uniprot", "accession"): "uniprot_ids",
        ("entrez", "gene_id"): "entrez_gene_ids",
        ("ensembl", "gene_id"): "ensembl_gene_ids",
        ("hgnc", "id"): "hgnc_ids",
        ("hgnc", "name"): "hgnc_names",
    }
    for edge in catalog.identity_edges:
        edge_taxon = edge.scope.taxon
        assert edge_taxon is not None
        key = (edge.target_id, edge_taxon)
        groups.setdefault(key, {}).setdefault(
            names[edge.scope.namespace, edge.scope.field], set()
        ).add(edge.value)
    targets = tuple(
        CatalogTarget(
            target,
            tuple(sorted(values.get("uniprot_ids", ()))),
            None,
            None,
            taxon,
            (),
            (),
            hgnc_ids=tuple(sorted(values.get("hgnc_ids", ()))),
            ensembl_gene_ids=tuple(sorted(values.get("ensembl_gene_ids", ()))),
            entrez_gene_ids=tuple(sorted(values.get("entrez_gene_ids", ()))),
            hgnc_names=tuple(sorted(values.get("hgnc_names", ()))),
        )
        for (target, taxon), values in sorted(groups.items())
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="isolated-raw:" + RAW_SHA256,
        mapping_version="raw-species-v1",
        complete=False,
        admission_complete=False,
        catalog=targets,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    return replace(snapshot, reference_catalog=catalog, official_species=frozenset())


def load_raw_candidate_qualification(
    path: Path, *, usage: str, limits: Limits
) -> RawCandidateQualification:
    """Rebuild a candidate from the pinned raw source bytes."""
    if usage != "isolated_qualification":
        raise ValueError("raw candidate requires isolated_qualification usage")
    rows = _source_rows(checked_bytes(path, RAW_SHA256))
    edges, excluded, subunits = _raw_edges(rows, limits)
    snapshot = _raw_snapshot(edges, limits)
    return RawCandidateQualification(RAW_SHA256, snapshot, excluded, subunits)


def _encoded(document: object) -> bytes:
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _snapshot_document(candidate: RawCandidateQualification) -> dict[str, object]:
    catalog = candidate.snapshot.reference_catalog
    assert catalog is not None
    return {
        "artifact": "bioetl_iuphar_raw_species_candidate_snapshot",
        "schema_version": 1,
        "rule_version": "raw-species-v1",
        "acceptance": None,
        "curator_reviewed": False,
        "complete": False,
        "source_record_numbering": "one-based CSV record number; version is record 1; header is record 2",
        "excluded_cells": candidate.excluded_cells,
        "excluded_subunit_rows": candidate.excluded_subunit_rows,
        "identity_edges": [asdict(edge) for edge in catalog.identity_edges],
    }


def _profile_document(snapshot_bytes: bytes) -> dict[str, object]:
    return {
        "artifact": "bioetl_iuphar_raw_species_candidate_profile",
        "schema_version": 1,
        "rule_version": "raw-species-v1",
        "acceptance": None,
        "curator_reviewed": False,
        "complete": False,
        "source": {"path": "../" + _SOURCE, "sha256": RAW_SHA256},
        "snapshot": {
            "path": "snapshot.json",
            "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
        },
    }


def render_raw_candidate(source: Path, *, limits: Limits) -> tuple[bytes, bytes]:
    """Render deterministic profile and snapshot from the pinned raw export."""
    candidate = load_raw_candidate_qualification(
        source, usage="isolated_qualification", limits=limits
    )
    snapshot = _encoded(_snapshot_document(candidate))
    return _encoded(_profile_document(snapshot)), snapshot


@dataclass(frozen=True, slots=True)
class RawCandidateCompanion:
    """Verified source-owned candidate bytes and their isolated index."""

    profile_bytes: bytes
    snapshot_bytes: bytes
    candidate: RawCandidateQualification


def load_raw_candidate_companion(
    profile_path: Path, expected_sha256: str, *, usage: str, limits: Limits
) -> RawCandidateCompanion:
    """Verify the declared closure and byte-for-byte rebuild before returning it."""
    if usage != "isolated_qualification":
        raise ValueError("raw candidate requires isolated_qualification usage")
    profile_path = profile_path.resolve()
    profile_bytes = checked_bytes(profile_path, expected_sha256)
    profile = object_document(profile_bytes)
    reference = profile.get("snapshot")
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference.get("path") != "snapshot.json"
    ):
        raise ValueError("invalid raw candidate snapshot reference")
    snapshot_bytes = checked_bytes(
        profile_path.parent / "snapshot.json", require_sha256(reference.get("sha256"))
    )
    if profile_bytes != _encoded(_profile_document(snapshot_bytes)):
        raise ValueError("invalid raw candidate profile")
    source = profile_path.parent.parent / _SOURCE
    candidate = load_raw_candidate_qualification(source, usage=usage, limits=limits)
    if snapshot_bytes != _encoded(_snapshot_document(candidate)):
        raise ValueError("raw candidate differs from deterministic source rebuild")
    return RawCandidateCompanion(profile_bytes, snapshot_bytes, candidate)
