"""Candidate-only review of official species identities before projection."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from iuphar_target_class.identifier_normalization import parse_uniprot_isoform
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._official_targets_csv import (
    _TARGET_ID,
    CANDIDATE_PROJECTION_VERSION,
    SPECIES_COLUMNS,
    CandidateAccessions,
    _consistent_identity,
    _tokens,
)
from .snapshot_evidence import SourceEvidence


@dataclass(frozen=True, slots=True)
class SpeciesLedger:
    """Only admitted pairs can contribute accessions to the snapshot."""

    admitted: Mapping[tuple[str, str], list[str]]
    payload: bytes
    has_unresolved_accessions: bool


def _accessions(
    value: str,
    pair: tuple[str, str],
    pending: dict[tuple[str, str, str], str],
) -> tuple[list[str], list[dict[str, str | None]]]:
    ids: list[str] = []
    decisions: list[dict[str, str | None]] = []
    for token in _tokens(value):
        if parse_uniprot_isoform(token).valid:
            ids.append(token)
            continue
        key = (*pair, token)
        verified = key in pending
        accession = pending.pop(key, None)
        if verified:
            if (
                not isinstance(accession, str)
                or accession != accession.strip().upper()
                or "-" in accession
                or not parse_uniprot_isoform(accession).valid
            ):
                raise ValueError("invalid verified UniProt accession")
            ids.append(accession)
        decisions.append(
            {
                "raw_token": token,
                "accession": accession,
                "status": "verified" if verified else "unresolved",
            }
        )
    return list(dict.fromkeys(ids)), decisions


def _identity(
    row: Mapping[str, str], taxon: str, accessions: list[str]
) -> tuple[str, str]:
    prefix, symbol = SPECIES_COLUMNS[taxon]
    if row["Subunit id"] or row["Subunit name"]:
        return "complex", "subunit_or_complex"
    genes = _tokens(row[prefix + " Entrez Gene"])
    symbols = _tokens(row[symbol])
    if len(genes) > 1 or len(symbols) > 1:
        return "ambiguous", "multiple_gene_identities"
    if not (genes or symbols):
        if not accessions:
            return "missing", "no_supported_species_identity"
        if len({parse_uniprot_isoform(a).value for a in accessions}) > 1:
            return "ambiguous", "multiple_unanchored_accessions"
    return "unambiguous", "single_species_identity"


def _decision(
    row: Mapping[str, str],
    taxon: str,
    records: list[int],
    exclusion: str | None,
    pending: dict[tuple[str, str, str], str],
) -> tuple[dict[str, object], list[str], bool]:
    prefix, symbol = SPECIES_COLUMNS[taxon]
    swissprot = row[prefix + " SwissProt"]
    ids, tokens = _accessions(swissprot, (row[_TARGET_ID], taxon), pending)
    status, reason = _identity(row, taxon, ids)
    # Multiple isoforms of one accession are distinct from multiple primary
    # accessions. A single gene symbol alone cannot validate all of the latter.
    conflict = (
        status == "unambiguous"
        and len({parse_uniprot_isoform(a).value for a in ids}) > 1
    )
    if conflict:
        winner = pending.pop((row[_TARGET_ID], taxon, swissprot), None)
        if winner is not None and winner not in ids:
            raise ValueError("verified accession not among competing identifiers")
        ids = [winner] if winner else []
        reason = (
            "verified_competing_accession"
            if winner
            else "unresolved_competing_accessions"
        )
    disposition = "projected" if status == "unambiguous" else "uncovered"
    # Separate arrays are evidence sets. Their order never establishes a
    # relationship between an accession, an Entrez identifier and a symbol.
    entry: dict[str, object] = {
        "target_id": row[_TARGET_ID],
        "taxon_id": taxon,
        "source_records": records,
        "disposition": "excluded" if exclusion is not None else disposition,
        "exclusion_reason": exclusion,
        "identity_status": status,
        "reason": reason,
        "raw_swissprot": swissprot,
        "raw_entrez_gene": row[prefix + " Entrez Gene"],
        "raw_gene_symbol": row[symbol],
        "raw_gene_authority_id": row.get(symbol.removesuffix(" symbol") + " id"),
        "accessions": ids,
        "accession_decisions": tokens,
    }
    unresolved = any(item["status"] == "unresolved" for item in tokens)
    return entry, ids, unresolved or (conflict and not ids)


def build_species_ledger(
    evidence: SourceEvidence,
    groups: Mapping[str, list[tuple[int, dict[str, str]]]],
    species: list[str],
    source_sha256: str,
    candidate_accessions: CandidateAccessions,
) -> SpeciesLedger:
    """Account for the full raw denominator without extending reviewed coverage."""
    excluded = cast("list[dict[str, object]]", evidence.scope["excluded_targets"])
    reasons = {str(item["target_id"]): str(item["rationale"]) for item in excluded}
    pending = dict(candidate_accessions)
    entries: list[dict[str, object]] = []
    unresolved = False
    counts: Counter[str] = Counter(projected=0, uncovered=0, excluded=0)
    admitted: dict[tuple[str, str], list[str]] = {}
    for target in sorted(groups, key=int):
        group = groups[target]
        row = _consistent_identity(group)
        records = [number for number, _ in group]
        for taxon in species:
            entry, ids, missing = _decision(
                row, taxon, records, reasons.get(target), pending
            )
            unresolved |= missing
            entries.append(entry)
            disposition = str(entry["disposition"])
            counts[disposition] += 1
            if disposition == "projected":
                admitted[target, taxon] = ids
    if pending:
        raise ValueError("verified accessions do not match invalid species tokens")
    payload = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_variant_ledger",
            "schema_version": 1,
            "projection_version": CANDIDATE_PROJECTION_VERSION,
            "source_sha256": source_sha256,
            "coverage_sha256": evidence.coverage_sha256,
            "counts": dict(counts),
            "variants": entries,
        }
    )
    return SpeciesLedger(admitted, payload, unresolved)
