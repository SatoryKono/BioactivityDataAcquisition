"""Extended identifier contract remains opt-in and preserves legacy lookup."""

import pytest

from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    COMPONENT_SCOPE_POLICY,
    EC_EFFECTIVE_POLICIES,
    EXTENDED_IDENTIFIER_ROLES,
    EXTENDED_MATCHING_RULES,
    EXTENDED_POLICY_CAPABILITIES,
    EXTENDED_POLICY_VERSION,
    RANKED_CLASS_POLICIES,
    REVIEWED_CLASS_POLICY_VERSION,
    TRANSCRIPTION_FACTOR_POLICIES,
    normalize_hgnc_ids,
    parse_hgnc_id_with_prefix,
)

pytestmark = pytest.mark.unit


def test_extended_contract_is_explicit_and_immutable() -> None:
    assert EXTENDED_POLICY_VERSION != REVIEWED_CLASS_POLICY_VERSION
    for policies in (
        ANCHOR_PRIORITY_POLICIES,
        EC_EFFECTIVE_POLICIES,
        RANKED_CLASS_POLICIES,
        TRANSCRIPTION_FACTOR_POLICIES,
    ):
        assert EXTENDED_POLICY_VERSION not in policies
    assert "reviewed_class" in EXTENDED_POLICY_CAPABILITIES
    assert {
        "hgnc_id",
        "ensembl_gene_id",
        "entrez_gene_id",
        "approved_symbol",
        "gene_name",
        "synonym",
    } == set(EXTENDED_IDENTIFIER_ROLES)
    assert {"gene_only", "synonym_only"} <= EXTENDED_MATCHING_RULES.keys()
    assert "never confirm" in COMPONENT_SCOPE_POLICY["name_only"]
    with pytest.raises(TypeError):
        EXTENDED_IDENTIFIER_ROLES["synonym"] = "changed"  # type: ignore[index]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("hgnc: 123", ("123", "hgnc:")),
        ("123", ("123", None)),
        ("HGNC:01", None),
        ("ENSG123", None),
    ],
)
def test_hgnc_lookup_and_original_prefix(
    raw: str, expected: tuple[str, str | None] | None
) -> None:
    assert parse_hgnc_id_with_prefix(raw) == expected
    assert normalize_hgnc_ids(raw) == ((expected[0],) if expected else ())
