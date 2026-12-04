"""Public parser contracts independent of adapters and reference data."""

from __future__ import annotations

import pytest

from iuphar_target_class.identifier_normalization import (
    decode_token_escapes,
    normalize_text,
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    parse_uniprot_isoform,
    split_tokens,
)
from iuphar_target_class.identity_channels import parse_channel_tokens

pytestmark = pytest.mark.unit


def test_ensembl_preserves_raw_and_version_without_cross_namespace() -> None:
    result = parse_ensembl_gene(" ensrnog00000057814.3 ")
    assert (result.raw_token, result.value, result.version) == (
        " ensrnog00000057814.3 ",
        "ENSRNOG00000057814",
        "3",
    )
    assert not parse_ensembl_gene("ENST00000000001").valid
    assert not parse_ensembl_gene("309262").valid


def test_mixed_namespace_is_diagnosable() -> None:
    values = tuple(map(parse_entrez_gene, split_tokens("309262|ENSRNOG00000057814")))
    assert [(v.raw_token, v.value) for v in values] == [
        ("309262", "309262"),
        ("ENSRNOG00000057814", None),
    ]
    assert parse_entrez_gene("GeneID: 309262").value == "309262"
    assert not parse_entrez_gene("HGNC:309262").valid


def test_escaped_and_encoded_pipes_do_not_create_identifiers() -> None:
    for raw in (r"123\|456", "123&#124;456", "123&amp;#124;456"):
        assert len(split_tokens(raw)) == 1
        assert not parse_entrez_gene(split_tokens(raw)[0]).valid
    assert split_tokens(r"123\\|456") == (r"123\\", "456")


def test_decode_token_escapes_keeps_raw_and_search_value_apart() -> None:
    raw = r"alpha\|beta"
    assert split_tokens(raw) == (raw,)
    assert decode_token_escapes(raw) == "alpha|beta"
    parsed = parse_channel_tokens("gene_name", raw)[0]
    assert (parsed.raw_token, parsed.value) == (raw, "alpha|beta")
    html = parse_channel_tokens("gene_name", "alpha&#124;beta")[0]
    assert html.value == "alpha|beta"


def test_symbol_syntax_not_approval_and_signs_are_preserved() -> None:
    assert parse_approved_symbol(" hla-dra ").value == "HLA-DRA"
    assert parse_approved_symbol("C12orf57").value == "C12ORF57"
    assert not parse_approved_symbol("ENSRNOG00000057814").valid
    assert not parse_approved_symbol("HGNC:123").valid


def test_uniprot_isoform_retains_suffix_and_raw() -> None:
    result = parse_uniprot_isoform(" p12345-2 ")
    assert (result.raw_token, result.value, result.isoform_suffix) == (
        " p12345-2 ",
        "P12345",
        "-2",
    )
    assert not parse_uniprot_isoform("P12345-0").valid


def test_text_canonicalization_is_idempotent_and_retains_punctuation() -> None:
    value = "  Ａlpha &amp;amp; beta\u00a0 receptor-1  "
    normalized = normalize_text(value)
    assert normalized == "alpha & beta receptor-1"
    assert normalize_text(normalized) == normalized
    assert normalize_text("\uff06amp;") == "&"
    assert normalize_text("&amp;NotEqual;") == normalize_text("&NotEqual;") == "≠"
