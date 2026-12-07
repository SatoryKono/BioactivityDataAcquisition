"""Build scoped gene identifiers and preserve their source provenance."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.application.composite.helpers.target_classification_values import (
    first_present,
    first_text,
    put_value,
)
from bioetl.domain.types import JsonDict

_IDMAPPING_ACCESSION = "uniprot.idmapping.uniprot_accession"


def gene_origins(
    row: Mapping[str, object],
    hashes: Mapping[tuple[str, str], str],
    *,
    target_id: str | None,
    accession: str | None,
) -> list[dict[str, object]]:
    """Return gene origins only when their source accession matches the target."""
    if accession is None or not _valid_idmapping_accession(row):
        return []
    result: list[dict[str, object]] = []
    for provider in ("protein", "idmapping"):
        column = f"uniprot.{provider}.gene_primary"
        value = first_text(row, (column,))[1]
        source_column = (
            "uniprot.protein.accession"
            if provider == "protein"
            else _IDMAPPING_ACCESSION
        )
        source_accession = first_text(row, (source_column,))[1]
        if value is None or (source_column in row and source_accession != accession):
            continue
        origin: dict[str, object] = {
            "namespace": "gene_name",
            "raw_token": value,
            "origin_group": f"uniprot.{provider}",
            "multiplicity_role": "independent",
            "qualified_column": column,
            "entity_scope": accession,
        }
        source_key = accession if provider == "protein" else target_id or ""
        _add_gene_provenance(origin, row, hashes, provider, source_key)
        result.append(origin)
    return result


def _valid_idmapping_accession(row: Mapping[str, object]) -> bool:
    return _IDMAPPING_ACCESSION not in row or (
        first_text(row, (_IDMAPPING_ACCESSION,))[1] is not None
    )


def _add_gene_provenance(
    origin: JsonDict,
    row: Mapping[str, object],
    hashes: Mapping[tuple[str, str], str],
    provider: str,
    source_key: str,
) -> None:
    put_value(
        origin, "source_content_hash", hashes.get((f"uniprot_{provider}", source_key))
    )
    taxon = first_present(row, (f"uniprot.{provider}.taxonomy_id",))[1]
    if taxon is not None:
        origin["species_scope"] = str(taxon)
