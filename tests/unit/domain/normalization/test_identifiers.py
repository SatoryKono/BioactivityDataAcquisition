# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Tests for normalization identifiers module."""

from __future__ import annotations

from typing import Any, cast

import pytest

from bioetl.domain.normalization.reference_ids import normalize_pmcid_reference_id
from bioetl.domain.normalization.identifiers import (
    get_ontology_prefix,
    is_valid_ontology_id,
    normalize_doi,
    normalize_ontology_id,
    normalize_ontology_id_strict,
    normalize_pmid,
    strip_doi_prefix,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "value,expected", [("TS-TS-0001", "TS-0001"), ("UNKNOWN_001", "UNKNOWN_001")]
)
def test_ontology_prefix_edge_contracts(value: str, expected: str) -> None:
    from bioetl.domain.normalization.identifiers import normalize_ontology_id

    assert normalize_ontology_id(value) == expected


def test_canonical_fast_path_defensive_inconsistent_string_protocol() -> None:
    """Fault fixture only: builtin str cannot disagree about tuple/member prefixes."""
    from bioetl.domain.normalization.identifiers import _fast_path_canonical

    class InconsistentPrefix(str):
        def startswith(self, prefix, *args):
            return isinstance(prefix, tuple)

    assert _fast_path_canonical("BAO_001", InconsistentPrefix("BAO_001")) is None


LEGACY_HTTP_DOI = "http" + "://doi.org/10.1234/test"


class TestStripDOIPrefix:
    """Test DOI prefix stripping."""

    def test_strip_d_o_i_prefix__strip_doi_prefix__c34a1031(self) -> None:
        """Test stripping various DOI prefixes."""
        assert strip_doi_prefix("https://doi.org/10.1234/test") == "10.1234/test"
        assert strip_doi_prefix(LEGACY_HTTP_DOI) == "10.1234/test"
        assert strip_doi_prefix("doi:10.1234/test") == "10.1234/test"
        assert strip_doi_prefix("DOI:10.1234/test") == "10.1234/test"
        assert strip_doi_prefix("10.1234/test") == "10.1234/test"

    def test_strip_doi_prefix_case_insensitive(self) -> None:
        """Test case-insensitive prefix stripping."""
        assert strip_doi_prefix("HTTPS://DOI.ORG/10.1234/test") == "10.1234/test"
        assert strip_doi_prefix("DoI:10.1234/test") == "10.1234/test"

    def test_strip_doi_prefix_with_spaces(self) -> None:
        """Test prefix stripping with whitespace."""
        assert strip_doi_prefix("  https://doi.org/10.1234/test  ") == "10.1234/test"
        assert strip_doi_prefix(f"\t{LEGACY_HTTP_DOI}\t") == "10.1234/test"

    def test_strip_doi_prefix_handles_dx_doi_prefixes(self) -> None:
        """Test legacy dx.doi.org URL prefix stripping."""
        assert strip_doi_prefix("https://dx.doi.org/10.1234/test") == "10.1234/test"
        assert strip_doi_prefix("HTTP://DX.DOI.ORG/10.1234/test") == "10.1234/test"


class TestNormalizeDOI:
    """Test DOI normalization."""

    def test_normalize_doi_basic(self) -> None:
        """Test basic DOI normalization."""
        assert normalize_doi("10.1234/test") == "10.1234/test"
        assert normalize_doi("10.1234/TEST") == "10.1234/test"
        assert normalize_doi("HTTPS://DOI.ORG/10.1234/test") == "10.1234/test"

    def test_normalize_doi_with_prefixes(self) -> None:
        """Test DOI normalization with various prefixes."""
        assert normalize_doi("https://doi.org/10.1234/test") == "10.1234/test"
        assert normalize_doi(LEGACY_HTTP_DOI) == "10.1234/test"
        assert normalize_doi("doi:10.1234/test") == "10.1234/test"
        assert normalize_doi("DOI:10.1234/test") == "10.1234/test"

    def test_normalize_doi_whitespace(self) -> None:
        """Test DOI normalization with whitespace."""
        assert normalize_doi("  10.1234/test  ") == "10.1234/test"
        assert normalize_doi("\t10.1234/test\n") == "10.1234/test"

    def test_normalize_doi_none_and_empty(self) -> None:
        """Test None and empty string handling."""
        assert normalize_doi(None) is None
        assert normalize_doi("") is None
        assert normalize_doi("   ") is None

    def test_normalize_doi_invalid(self) -> None:
        """Test invalid DOI handling."""
        assert normalize_doi("   ") is None
        assert normalize_doi("invalid") == "invalid"


class TestNormalizePMID:
    """Test PMID normalization."""

    def test_normalize_pmid_string(self) -> None:
        """Test PMID normalization from string."""
        assert normalize_pmid("1234567") == "1234567"
        assert normalize_pmid("  1234567  ") == "1234567"
        assert normalize_pmid("001234567") == "1234567"
        assert normalize_pmid("PMID:001234567") == "1234567"
        assert normalize_pmid("https://pubmed.ncbi.nlm.nih.gov/1234567/") == "1234567"

    def test_normalize_pmid_integer(self) -> None:
        """Test PMID normalization from integer."""
        assert normalize_pmid(1234567) == "1234567"
        # Test with string that has leading zeros
        assert normalize_pmid("001234567") == "1234567"

    def test_normalize_pmid_invalid(self) -> None:
        """Test invalid PMID handling."""
        assert normalize_pmid("abc123") is None
        assert normalize_pmid("12345678901") is None  # Too long
        assert normalize_pmid("123") == "123"  # Short PMIDs are allowed
        assert normalize_pmid("") is None
        assert normalize_pmid("   ") is None

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("\u00b2", None), ("\u0660\u0661", "1"), ("9" * 5000, None)],
        ids=["superscript", "arabic-indic-decimal", "oversized"],
    )
    def test_pmid_decimal_input(self, raw: str, expected: str | None) -> None:
        assert normalize_pmid(raw) == expected

    def test_normalize_pmid_none(self) -> None:
        """Test None handling."""
        assert normalize_pmid(None) is None

    def test_normalize_pmid_boolean(self) -> None:
        """Test boolean handling."""
        assert normalize_pmid(True) is None
        assert normalize_pmid(False) is None

    def test_normalize_pmid_boundaries_and_non_string_values(self) -> None:
        """Test PMID integer bounds and unsupported value types."""
        assert normalize_pmid(0) is None
        assert normalize_pmid(-1) is None
        assert normalize_pmid(9_999_999_999) == "9999999999"
        assert normalize_pmid(10_000_000_000) is None
        assert normalize_pmid(cast(Any, 12.5)) is None
        assert normalize_pmid("http://pubmed.ncbi.nlm.nih.gov/00042/") == "42"


class TestNormalizePMCID:
    """Test governed PMCID normalization."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        (
            ("PMC1234567", "PMC1234567"),
            ("pmc1234567", "PMC1234567"),
            ("1234567", "PMC1234567"),
            ("  PMC1234567  ", "PMC1234567"),
            ("\t1234567\n", "PMC1234567"),
            ("PMCID:456", "PMC456"),
            ("pmc123", "PMC123"),
            ("PMC123", "PMC123"),
            (None, None),
            ("", None),
            ("   ", None),
            ("invalid", "invalid"),
            ("abc", "abc"),
            ("ABC123", "ABC123"),
        ),
    )
    def test_normalize_pmcid_reference_id(
        self, raw: str | None, expected: str | None
    ) -> None:
        assert normalize_pmcid_reference_id(raw) == expected


class TestNormalizeOntologyID:
    """Test ontology ID normalization."""

    def test_normalize_ontology_id_go(self) -> None:
        """Test GO ontology ID normalization."""
        assert normalize_ontology_id("GO:0008150") == "GO_0008150"
        assert normalize_ontology_id("go:0008150") == "GO_0008150"
        assert normalize_ontology_id("0008150") == "0008150"  # Unknown format preserved

    def test_normalize_ontology_id_clo(self) -> None:
        """Test CLO ontology ID normalization."""
        assert normalize_ontology_id("CLO:0000045") == "CLO_0000045"
        assert normalize_ontology_id("clo:0000045") == "CLO_0000045"
        assert (
            normalize_ontology_id("cl:0000045") == "CL_0000045"
        )  # CL prefix preserved

    def test_normalize_ontology_id_efo(self) -> None:
        """Test EFO ontology ID normalization."""
        assert normalize_ontology_id("EFO:0000319") == "EFO_0000319"
        assert normalize_ontology_id("efo:0000319") == "EFO_0000319"
        assert normalize_ontology_id("  EFO:0000319  ") == "EFO_0000319"

    def test_normalize_ontology_id_uberon(self) -> None:
        """Test UBERON ontology ID normalization."""
        assert normalize_ontology_id("UBERON:0002107") == "UBERON_0002107"
        assert normalize_ontology_id("uberon:0002107") == "UBERON_0002107"

    def test_normalize_ontology_id_chebi(self) -> None:
        """Test CHEBI ontology ID normalization."""
        assert (
            normalize_ontology_id("CHEBI:12345") == "CHEBI_12345"
        )  # No zero-padding for colon format
        assert normalize_ontology_id("chebi:12345") == "CHEBI_12345"

    def test_normalize_ontology_id_bto(self) -> None:
        """Test BTO ontology ID normalization."""
        assert normalize_ontology_id("BTO:0000089") == "BTO_0000089"
        assert normalize_ontology_id("bto:0000089") == "BTO_0000089"
        assert normalize_ontology_id("bto_0000089") == "BTO_0000089"

    def test_normalize_ontology_id_caloha(self) -> None:
        """Test CALOHA ID normalization."""
        assert normalize_ontology_id("TS-1234") == "TS-1234"
        assert normalize_ontology_id("ts-1234") == "TS-1234"
        assert normalize_ontology_id("CALOHA:1234") == "TS-1234"
        assert normalize_ontology_id("CALOHA:TS-1234") == "TS-1234"
        assert normalize_ontology_id("caloha_ts-1234") == "TS-1234"

    def test_normalize_ontology_id_obo_uri(self) -> None:
        """Test OBO URI normalization."""
        assert (
            normalize_ontology_id("https://purl.obolibrary.org/obo/BTO_0000089")
            == "BTO_0000089"
        )
        assert (
            normalize_ontology_id("https://purl.obolibrary.org/obo/BAO_0000190")
            == "BAO_0000190"
        )
        assert (
            normalize_ontology_id("http://purl.obolibrary.org/obo/PR_000000001")
            == "PR_000000001"
        )

    def test_normalize_ontology_id_zero_padding(self) -> None:
        """Test zero-padding for space format IDs."""
        assert (
            normalize_ontology_id("GO:12345") == "GO_12345"
        )  # Colon format no padding
        assert normalize_ontology_id("CL:123") == "CL_123"  # Colon format no padding
        assert (
            normalize_ontology_id("EFO 1") == "EFO_0000001"
        )  # Space format gets padding
        assert (
            normalize_ontology_id("UBERON 7") == "UBERON_0000007"
        )  # Space format gets padding

    @pytest.mark.parametrize("separator", ("\t", "\n", "\u00a0"))
    def test_normalize_ontology_id_all_whitespace_separators(
        self, separator: str
    ) -> None:
        """Preserve normalization for every whitespace separator accepted by split."""
        assert normalize_ontology_id(f"UBERON{separator}7") == "UBERON_0000007"
        assert normalize_ontology_id_strict(f"UBERON{separator}7") == "UBERON_0000007"

    def test_normalize_ontology_id_accepts_string_subclasses(self) -> None:
        """String subclasses remain valid normalization inputs."""

        class OntologyIdentifier(str):
            pass

        value = OntologyIdentifier("GO:0008150")
        assert normalize_ontology_id(value) == "GO_0008150"

    def test_normalize_ontology_id_none_and_empty(self) -> None:
        """Test None and empty string handling."""
        assert normalize_ontology_id(cast(Any, None)) is None
        assert normalize_ontology_id("") == ""  # Empty string returns empty string
        assert normalize_ontology_id("   ") is None  # Whitespace-only returns None

    def test_normalize_ontology_id_invalid(self) -> None:
        """Test invalid ontology ID handling."""
        assert normalize_ontology_id("invalid") == "invalid"  # Unknown format preserved
        assert normalize_ontology_id("ABC123") == "ABC123"  # Unknown format preserved

    def test_normalize_ontology_id_additional_branch_formats(self) -> None:
        """Test less common ontology format branches."""
        assert normalize_ontology_id(cast(Any, 123)) is None
        assert normalize_ontology_id("UNKNOWN:123") == "UNKNOWN:123"
        assert normalize_ontology_id("BAO_0000190") == "BAO_0000190"
        assert normalize_ontology_id("bao_0000190") == "BAO_0000190"
        assert normalize_ontology_id("CALOHA_1234") == "TS-1234"
        assert normalize_ontology_id("GO 8150 extra") == "GO 8150 extra"
        assert normalize_ontology_id("UNKNOWN 1") == "UNKNOWN 1"


class TestOntologyHelpers:
    """Test ontology helper APIs."""

    def test_normalize_ontology_id_strict_rejects_unknown_ids(self) -> None:
        assert normalize_ontology_id_strict("GO:0008150") == "GO_0008150"
        assert normalize_ontology_id_strict("UNKNOWN:123") is None
        assert normalize_ontology_id_strict("   ") is None

    def test_get_ontology_prefix_handles_canonical_colon_and_missing(self) -> None:
        assert get_ontology_prefix("GO_0008150") == "GO"
        assert get_ontology_prefix("go:0008150") == "GO"
        assert get_ontology_prefix("UNKNOWN:123") is None
        assert get_ontology_prefix("not-an-id") is None
        assert get_ontology_prefix(cast(Any, None)) is None

    def test_is_valid_ontology_id_rejects_non_string_and_unknown_values(self) -> None:
        assert is_valid_ontology_id("GO_0008150") is True
        assert is_valid_ontology_id("go:0008150") is True
        assert is_valid_ontology_id("UNKNOWN:123") is False
        assert is_valid_ontology_id(cast(Any, None)) is False
        assert is_valid_ontology_id(cast(Any, 123)) is False
