"""Derive text edges only where a same-record identifier witnesses species."""

from __future__ import annotations

from iuphar_target_class.identifier_normalization import (
    decode_token_escapes,
    normalize_text,
    split_tokens,
)
from iuphar_target_class.reference_catalog import (
    IdentityEdge,
    Limits,
    Provenance,
    Scope,
)

from ._raw_candidate_edges import SOURCE, TARGET_ID


def _append_text_edges(
    result: list[IdentityEdge],
    row: dict[str, str],
    target: str,
    number: int,
    taxon: str,
    gene_column: str,
    witness: str,
    digest: str,
    available: int,
) -> None:
    for column, namespace, field in (
        (gene_column, "gene", "gene_name"),
        ("Target name", "text", "full_name"),
        ("synonyms", "text", "synonym"),
    ):
        raw = row[column].strip()
        tokens = split_tokens(raw) if column == "synonyms" else (raw,)
        origin = Provenance(
            SOURCE + "#" + column,
            str(number),
            digest,
            "unreviewed:raw-species-v2:scope=" + witness,
        )
        for token in tokens:
            value = normalize_text(
                decode_token_escapes(token) if column == "synonyms" else token
            )
            if value:
                result.append(
                    IdentityEdge(
                        target, Scope(namespace, field, taxon, "target"), value, origin
                    )
                )
                if len(result) > available:
                    raise ValueError("raw candidate resource_limit")


def raw_text_edges(
    rows: list[tuple[int, dict[str, str]]],
    scoped_edges: list[IdentityEdge],
    limits: Limits,
    digest: str,
) -> list[IdentityEdge]:
    """Retain text only in species supported by an identifier on the same row."""
    gene_columns = {"9606": "HGNC name", "10116": "RGD name", "10090": "MGI name"}
    required = {*gene_columns.values(), "Target name", "synonyms"}
    if any(not required <= row.keys() for _, row in rows):
        raise ValueError("unexpected raw source text headers")
    witnesses: dict[tuple[str, str, str], set[str]] = {}
    for edge in scoped_edges:
        assert edge.scope.taxon is not None
        key = (edge.provenance.source_row, edge.target_id, edge.scope.taxon)
        witnesses.setdefault(key, set()).add(
            edge.provenance.origin_group.rsplit("#", 1)[1]
        )
    result: list[IdentityEdge] = []
    for number, row in rows:
        target = row[TARGET_ID].strip()
        for taxon, gene_column in gene_columns.items():
            columns = witnesses.get((str(number), target, taxon))
            if columns:
                _append_text_edges(
                    result,
                    row,
                    target,
                    number,
                    taxon,
                    gene_column,
                    min(columns),
                    digest,
                    limits.max_records - len(scoped_edges),
                )
    return result
