"""Reconcile official species rows with a separately pinned UniProtKB export."""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from iuphar_target_class.identifier_normalization import parse_uniprot_isoform

from ._manifest import (
    checked_bytes,
    header,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
    text,
)
from ._official_target_projection import project_official_export
from ._official_targets_csv import (
    CANDIDATE_PROJECTION_VERSION,
    SPECIES_COLUMNS,
    OfficialProjection,
    _read_export,
    _tokens,
)
from .snapshot_evidence import SourceEvidence

_REVIEW = "species-review.json"
_LEDGER = "variant-ledger.json"
_FIELDS = ("Entry", "Entry Name", "Gene Names (primary)", "Organism (ID)", "Reviewed")
_KEYS = {
    "projection_version",
    "species_review",
    "variant_ledger",
    "species_registry_sha256",
}


def _response(
    document: Mapping[str, object], fields: tuple[str, ...]
) -> list[list[str]]:
    """Validate frozen UniProtKB metadata before interpreting any row."""
    raw = text(document, "uniprot_tsv")
    if sha256(raw.encode()) != require_sha256(document.get("uniprot_tsv_sha256")):
        raise ValueError("UniProtKB response digest mismatch")
    if not text(document, "uniprot_query").startswith(
        "https://rest.uniprot.org/uniprotkb/search?"
    ) or not re.fullmatch(r"\d{4}_\d{2}", text(document, "uniprot_release"), re.ASCII):
        raise ValueError("missing UniProtKB release or search provenance")
    reader = csv.reader(io.StringIO(raw), delimiter="\t", strict=True)
    if tuple(next(reader, [])) != fields:
        raise ValueError("unexpected UniProtKB identity columns")
    rows = list(reader)
    if any(len(row) != len(fields) for row in rows):
        raise ValueError("unexpected UniProtKB identity row")
    return rows


def _reviewed_entries(
    document: Mapping[str, object],
) -> dict[tuple[str, str], tuple[str, str]]:
    """Keep only unique reviewed primary accessions per entry name and species."""
    matches: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for accession, name, gene, taxon, status in _response(document, _FIELDS):
        # An existing accession must never be reinterpreted as an entry name.
        if status == "reviewed" and not parse_uniprot_isoform(name).valid:
            matches[name, taxon].add((accession, gene))
    return {key: next(iter(rows)) for key, rows in matches.items() if len(rows) == 1}


def _competition(document: Mapping[str, object]) -> dict[str, list[str]]:
    """Account for every competing token, including inactive entries."""
    evidence = document.get("competing_accessions")
    if (
        not isinstance(evidence, dict)
        or evidence.get("uniprot_release") != document["uniprot_release"]
    ):
        raise ValueError("missing or inconsistent UniProtKB competition evidence")
    fields = (*_FIELDS[:3], "Gene Names (synonym)", *_FIELDS[3:], "GeneID")
    records: dict[str, list[str]] = {}
    for row in _response(evidence, fields):
        if row[0] in records:
            raise ValueError("duplicate UniProtKB competition evidence")
        records[row[0]] = row
    return records


def _supports(row: list[str], taxon: str, symbol: str, gene_id: str) -> bool:
    """Synonyms require independent GeneID support. Conflicting IDs veto a name."""
    accession, _, gene, aliases, species, status, gene_ids = row
    if status != "reviewed" or taxon != species or not symbol:
        return False
    identifiers = {item for item in gene_ids.split(";") if item}
    if identifiers and gene_id and identifiers != {gene_id}:
        return False
    supported_alias = symbol in aliases.split() and identifiers == {gene_id}
    return bool(gene) and _primary(accession) and (gene == symbol or supported_alias)


def _resolve_competition(
    raw: str, records: dict[str, list[str]], taxon: str, symbol: str, gene_id: str
) -> str | None:
    """Never pick the first accession or infer a winner from an incomplete export."""
    tokens = _tokens(raw)
    if len(tokens) < 2 or not records.keys() >= set(tokens):
        return None
    hits = [
        token for token in tokens if _supports(records[token], taxon, symbol, gene_id)
    ]
    return hits[0] if len(hits) == 1 else None


def _accessions(
    evidence: SourceEvidence, document: Mapping[str, object]
) -> dict[tuple[str, str, str], str]:
    entries = _reviewed_entries(document)
    records = _competition(document)
    result: dict[tuple[str, str, str], str] = {}
    rows = _read_export(
        evidence.raw_artifacts["targets_csv"], evidence.provider_release
    )
    columns = {
        taxon: spec
        for taxon, spec in SPECIES_COLUMNS.items()
        if taxon in cast("list[str]", evidence.scope["species_taxon_ids"])
    }
    for row in rows:
        for taxon, (prefix, symbol) in columns.items():
            raw = row[prefix + " SwissProt"]
            winner = _resolve_competition(
                raw, records, taxon, row[symbol], row[prefix + " Entrez Gene"]
            )
            if winner is not None:
                result[row["Target id"], taxon, raw] = winner
            for token in _tokens(raw):
                accession, gene = entries.get((token, taxon), ("", ""))
                if _confirmed(accession, gene, row[symbol]):
                    result[row["Target id"], taxon, token] = accession
    return result


def _confirmed(accession: str, gene: str, symbol: str) -> bool:
    return bool(gene) and gene == symbol and _primary(accession)


def _primary(accession: str) -> bool:
    return (
        accession.isupper()
        and accession == accession.strip()
        and "-" not in accession
        and parse_uniprot_isoform(accession).valid
    )


def _project(
    evidence: SourceEvidence,
    review: bytes,
    reviewed: bytes,
    registry_sha256: str,
) -> OfficialProjection:
    document = object_document(review)
    header(document, "bioetl_iuphar_species_review")
    if document.get("projection_version") != CANDIDATE_PROJECTION_VERSION:
        raise ValueError("unsupported species projection version")
    if document.get("input_sha256") != {
        "acquisition": evidence.acquisition_sha256,
        "coverage": evidence.coverage_sha256,
        "reviewed_inputs": sha256(reviewed),
        "gold_family_approvals": registry_sha256,
    }:
        raise ValueError("species review differs from pinned input digests")
    return project_official_export(
        evidence, candidate_accessions=_accessions(evidence, document)
    )


def _registry_hash(files: Mapping[str, bytes]) -> str:
    registries = [v for k, v in files.items() if k.startswith("gold-family-approvals-")]
    if len(registries) != 1 or "reviewed-inputs.json" not in files:
        raise ValueError(
            "species candidate requires reviewed inputs and one Gold registry"
        )
    return sha256(registries[0])


def compile_species_projection(
    evidence: SourceEvidence, files: dict[str, bytes], review: bytes | None
) -> OfficialProjection:
    """Preserve legacy bytes unless the caller supplies independent species evidence."""
    if review is None:
        return project_official_export(evidence)
    registry = _registry_hash(files)
    projection = _project(evidence, review, files["reviewed-inputs.json"], registry)
    if projection.variant_ledger is None:
        raise ValueError("missing candidate species ledger")
    files[_REVIEW], files[_LEDGER] = review, projection.variant_ledger
    return projection


def species_references(files: Mapping[str, bytes]) -> dict[str, object]:
    """Bind both the raw independent response and every excluded or projected pair."""
    return {
        "projection_version": CANDIDATE_PROJECTION_VERSION,
        "species_registry_sha256": _registry_hash(files),
        "species_review": {"path": _REVIEW, "sha256": sha256(files[_REVIEW])},
        "variant_ledger": {"path": _LEDGER, "sha256": sha256(files[_LEDGER])},
    }


def _pinned(root: Path, reference: object, name: str) -> bytes:
    path, digest = referenced_path(root, reference)
    if path != root.resolve() / name or reference != {"path": name, "sha256": digest}:
        raise ValueError("species evidence reference cannot be redirected")
    return checked_bytes(path, digest)


def verify_species_projection(
    evidence: SourceEvidence,
    document: Mapping[str, object],
    root: Path,
    reviewed: bytes | None,
) -> tuple[OfficialProjection, bytes | None]:
    """Recompute candidate outputs on reload, including the excluded variants."""
    if not _KEYS.intersection(document):
        return project_official_export(evidence), None
    if (
        reviewed is None
        or document.get("projection_version") != CANDIDATE_PROJECTION_VERSION
    ):
        raise ValueError("invalid candidate species projection")
    registry = require_sha256(document.get("species_registry_sha256"))
    review = _pinned(root, document.get("species_review"), _REVIEW)
    projection = _project(evidence, review, reviewed, registry)
    if (
        _pinned(root, document.get("variant_ledger"), _LEDGER)
        != projection.variant_ledger
    ):
        raise ValueError("species ledger differs from verified projection")
    return projection, review
