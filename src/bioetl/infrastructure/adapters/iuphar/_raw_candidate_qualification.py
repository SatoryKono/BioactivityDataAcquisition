"""Species-scoped, unreviewed qualification facts from the pinned raw export.

This is deliberately separate from the v2/v3 candidate and from production
admission. A source digest authenticates bytes, not biological correctness.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_catalog import IdentityEdge, Limits, ReferenceCatalog

from ._manifest import checked_bytes, object_document, require_sha256
from ._raw_candidate_edges import SOURCE as _SOURCE
from ._raw_candidate_edges import raw_edges, source_rows
from ._raw_candidate_text import raw_text_edges

RAW_SHA256 = "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
_SNAPSHOT_FILE = "snapshot.json"


@dataclass(frozen=True, slots=True)
class RawCandidateQualification:
    """An incomplete in-memory index; neither acceptance nor coverage is claimed."""

    source_sha256: str
    snapshot: IndexedSnapshot
    excluded_cells: int
    excluded_subunit_rows: int
    version: int = 1


def read_pinned_raw_rows(path: Path, digest: str) -> list[tuple[int, dict[str, str]]]:
    """Read and parse the raw export only after checking its supplied digest."""
    return source_rows(checked_bytes(path, digest))


def _raw_snapshot(
    edges: list[IdentityEdge], limits: Limits, *, version: int
) -> IndexedSnapshot:
    catalog = ReferenceCatalog(tuple(edges), (), (), (), (), (), limits)
    groups: dict[tuple[str, str], dict[str, set[str]]] = {}
    names = {
        ("uniprot", "accession"): "uniprot_ids",
        ("entrez", "gene_id"): "entrez_gene_ids",
        ("ensembl", "gene_id"): "ensembl_gene_ids",
        ("hgnc", "id"): "hgnc_ids",
        ("hgnc", "name"): "hgnc_names",
        ("gene", "gene_name"): "gene_names",
        ("text", "full_name"): "full_names",
        ("text", "synonym"): "synonyms",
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
            tuple(sorted(values.get("synonyms", ()))),
            hgnc_ids=tuple(sorted(values.get("hgnc_ids", ()))),
            full_names=tuple(sorted(values.get("full_names", ()))),
            ensembl_gene_ids=tuple(sorted(values.get("ensembl_gene_ids", ()))),
            entrez_gene_ids=tuple(sorted(values.get("entrez_gene_ids", ()))),
            hgnc_names=tuple(sorted(values.get("hgnc_names", ()))),
            gene_names=tuple(sorted(values.get("gene_names", ()))),
        )
        for (target, taxon), values in sorted(groups.items())
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="isolated-raw:" + RAW_SHA256 + (":v2" if version == 2 else ""),
        mapping_version=f"raw-species-v{version}",
        complete=False,
        admission_complete=False,
        catalog=targets,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    qualified: IndexedSnapshot = replace(
        snapshot, reference_catalog=catalog, official_species=frozenset()
    )
    return qualified


def load_raw_candidate_qualification(
    path: Path, *, usage: str, limits: Limits, version: int = 1
) -> RawCandidateQualification:
    """Rebuild a candidate from the pinned raw source bytes."""
    if usage != "isolated_qualification":
        raise ValueError("raw candidate requires isolated_qualification usage")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("unsupported raw candidate version")
    rows = read_pinned_raw_rows(path, RAW_SHA256)
    edges, excluded, subunits = raw_edges(rows, limits, RAW_SHA256)
    if version == 2:
        edges.extend(raw_text_edges(rows, edges, limits, RAW_SHA256))
    snapshot = _raw_snapshot(edges, limits, version=version)
    return RawCandidateQualification(RAW_SHA256, snapshot, excluded, subunits, version)


def _encoded(document: object) -> bytes:
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _snapshot_document(candidate: RawCandidateQualification) -> dict[str, object]:
    catalog = candidate.snapshot.reference_catalog
    assert catalog is not None
    return {
        "artifact": "bioetl_iuphar_raw_species_candidate_snapshot",
        "schema_version": candidate.version,
        "rule_version": f"raw-species-v{candidate.version}",
        "acceptance": None,
        "curator_reviewed": False,
        "complete": False,
        "source_record_numbering": "one-based CSV record number; version is record 1; header is record 2",
        "excluded_cells": candidate.excluded_cells,
        "excluded_subunit_rows": candidate.excluded_subunit_rows,
        "identity_edges": [asdict(edge) for edge in catalog.identity_edges],
    }


def _profile_document(snapshot_bytes: bytes, version: int) -> dict[str, object]:
    return {
        "artifact": "bioetl_iuphar_raw_species_candidate_profile",
        "schema_version": version,
        "rule_version": f"raw-species-v{version}",
        "acceptance": None,
        "curator_reviewed": False,
        "complete": False,
        "source": {"path": "../" + _SOURCE, "sha256": RAW_SHA256},
        "snapshot": {
            "path": _SNAPSHOT_FILE,
            "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
        },
    }


def render_raw_candidate(
    source: Path, *, limits: Limits, version: int = 1
) -> tuple[bytes, bytes]:
    """Render deterministic profile and snapshot from the pinned raw export."""
    candidate = load_raw_candidate_qualification(
        source, usage="isolated_qualification", limits=limits, version=version
    )
    snapshot = _encoded(_snapshot_document(candidate))
    return _encoded(_profile_document(snapshot, version)), snapshot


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
    version = profile.get("schema_version")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("unsupported raw candidate version")
    reference = profile.get("snapshot")
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference.get("path") != _SNAPSHOT_FILE
    ):
        raise ValueError("invalid raw candidate snapshot reference")
    snapshot_bytes = checked_bytes(
        profile_path.parent / _SNAPSHOT_FILE, require_sha256(reference.get("sha256"))
    )
    if profile_bytes != _encoded(_profile_document(snapshot_bytes, version)):
        raise ValueError("invalid raw candidate profile")
    source = profile_path.parent.parent / _SOURCE
    candidate = load_raw_candidate_qualification(
        source, usage=usage, limits=limits, version=version
    )
    if snapshot_bytes != _encoded(_snapshot_document(candidate)):
        raise ValueError("raw candidate differs from deterministic source rebuild")
    return RawCandidateCompanion(profile_bytes, snapshot_bytes, candidate)
