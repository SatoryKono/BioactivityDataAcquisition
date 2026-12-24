"""Pure token parsers shared by input and reference catalog projections.

These functions establish syntax, not biological validity or source authority.
Callers must supply the namespace and preserve their own scope and provenance.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from functools import cache


@dataclass(frozen=True, slots=True)
class ParsedIdentifier:
    """One token, including invalid tokens that must remain diagnosable."""

    raw_token: str
    namespace: str
    value: str | None
    version: str | None = None
    isoform_suffix: str | None = None

    @property
    def valid(self) -> bool:
        return self.value is not None


@cache
def normalize_text(value: str) -> str:
    """Canonicalize Unicode, HTML entities, case and whitespace, retaining signs."""
    # Unicode normalization can itself introduce an HTML entity.
    while True:
        decoded = value
        while True:
            transformed = unicodedata.normalize("NFKC", html.unescape(decoded))
            if transformed == decoded:
                break
            decoded = transformed
        normalized = " ".join(decoded.casefold().split())
        if normalized == value:
            return normalized
        value = normalized


def split_tokens(value: str) -> tuple[str, ...]:
    """Split literal unescaped pipes; keep escaping in the original token.

    Backslash escapes the following character. HTML entities are deliberately
    decoded only after tokenization, so encoded pipes cannot invent tokens.
    """
    tokens: list[str] = []
    start = 0
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            tokens.append(value[start:index])
            start = index + 1
    tokens.append(value[start:])
    return tuple(tokens)


def decode_token_escapes(token: str) -> str:
    """Remove one level of backslash escaping from a tokenized value.

    ``raw_token`` keeps the escaped form; search values decode after
    ``split_tokens`` so ``alpha\\|beta`` matches catalog ``alpha|beta``.
    A trailing lone backslash is retained.
    """
    chars: list[str] = []
    escaped = False
    for char in token:
        if escaped:
            chars.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        else:
            chars.append(char)
    if escaped:
        chars.append("\\")
    return "".join(chars)


def parse_ensembl_gene(raw_token: str) -> ParsedIdentifier:
    """Parse an Ensembl gene token; retain version separately from lookup key."""
    match = re.fullmatch(
        r"(ENS[A-Z]*G\d{11})(?:\.([1-9]\d*))?",
        raw_token.strip(),
        re.IGNORECASE | re.ASCII,
    )
    return ParsedIdentifier(
        raw_token,
        "ensembl_gene_id",
        match[1].upper() if match else None,
        version=match[2] if match else None,
    )


def parse_entrez_gene(raw_token: str) -> ParsedIdentifier:
    """Parse a positive ASCII GeneID, optionally explicitly prefixed GeneID:."""
    match = re.fullmatch(
        r"(?:GeneID:\s*)?([1-9]\d*)", raw_token.strip(), re.IGNORECASE | re.ASCII
    )
    return ParsedIdentifier(raw_token, "entrez_gene_id", match[1] if match else None)


def parse_uniprot_isoform(raw_token: str) -> ParsedIdentifier:
    """Parse a UniProt accession and retain its optional isoform suffix."""
    token = raw_token.strip()
    accession, separator, suffix = token.partition("-")
    valid_accession = re.fullmatch(
        r"[OPQ]\d[A-Z0-9]{3}\d|[A-NR-Z]\d(?:[A-Z][A-Z0-9]{2}\d){1,2}",
        accession,
        re.IGNORECASE | re.ASCII,
    )
    valid_suffix = not separator or re.fullmatch(r"[1-9]\d*", suffix, re.ASCII)
    valid = bool(valid_accession and valid_suffix)
    return ParsedIdentifier(
        raw_token,
        "uniprot",
        accession.upper() if valid else None,
        isoform_suffix=f"-{suffix}" if valid and separator else None,
    )


def approved_symbol_key(value: str) -> str:
    """HGNC_NAME search key: NFKC, HTML unescape, strip, ASCII upper."""
    return unicodedata.normalize("NFKC", html.unescape(value)).strip().upper()


def parse_approved_symbol(raw_token: str) -> ParsedIdentifier:
    """Parse symbol syntax only; approval and human scope require source evidence."""
    token = approved_symbol_key(raw_token)
    match = re.fullmatch(r"[A-Z][A-Z0-9]*(?:[._-][A-Z0-9]+)*", token, re.ASCII)
    # Stable Ensembl IDs are not symbols, even when their syntax overlaps.
    if parse_ensembl_gene(token).valid or re.fullmatch(
        r"ENS[A-Z]*[GTP]\d+(?:\.\d+)?", token, re.ASCII
    ):
        match = None
    return ParsedIdentifier(raw_token, "approved_symbol", token if match else None)


__all__ = [
    "ParsedIdentifier",
    "approved_symbol_key",
    "decode_token_escapes",
    "normalize_text",
    "parse_approved_symbol",
    "parse_ensembl_gene",
    "parse_entrez_gene",
    "parse_uniprot_isoform",
    "split_tokens",
]
