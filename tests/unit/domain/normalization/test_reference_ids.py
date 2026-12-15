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
"""Tests for governed provider reference identifier canonicalization."""

from __future__ import annotations

import pytest

from bioetl.domain.normalization._reference_id_registry import (
    _REFERENCE_IDENTIFIER_FAMILY_SPECS,
    build_reference_identifier_families,
)
from bioetl.domain.normalization.reference_ids import (
    normalize_target_taxon_id,
    reference_identifier_families,
    reference_identifier_family,
)


pytestmark = pytest.mark.unit


def _legacy_transport_url(secure_url: str) -> str:
    return "http" + secure_url.removeprefix("https")


def test_target_taxon_normalization_preserves_fractional_value() -> None:
    assert normalize_target_taxon_id(" 9606.5 ") == "9606.5"
    assert normalize_target_taxon_id(9606.0) == "9606"


def test_reference_identifier_registry_covers_non_chembl_provider_families() -> None:
    registry = {family.name: family for family in reference_identifier_families()}

    assert {
        "chembl",
        "drugbank",
        "doi",
        "go",
        "interpro",
        "issn",
        "mesh",
        "mixed_identifier_set",
        "ncbi_taxonomy",
        "openalex_author",
        "openalex_institution",
        "openalex_topic",
        "openalex_work",
        "orcid",
        "pdb",
        "pfam",
        "pmcid",
        "pmid",
        "reactome",
        "ror",
        "semantic_scholar_author",
        "semantic_scholar_corpus",
        "semantic_scholar_paper",
        "uniprot_accession",
        "pubchem_cid",
    } <= registry.keys()

    openalex_author = registry["openalex_author"]
    assert openalex_author.normalizer is not None
    assert openalex_author.normalizer("https://openalex.org/a10") == "A10"

    reactome = registry["reactome"]
    assert reactome.normalizer is not None
    assert reactome.normalizer("https://reactome.org/content/detail/r-hsa-164843") == (
        "R-HSA-164843"
    )

    mixed = registry["mixed_identifier_set"]
    assert mixed.normalizer is not None
    assert mixed.normalizer(" p12345 ") == "P12345"
    assert mixed.normalizer("chembl0203") == "CHEMBL203"
    assert mixed.normalizer("db00001") == "DB00001"

    pubchem_cid = registry["pubchem_cid"]
    assert pubchem_cid.normalizer is not None
    assert pubchem_cid.normalizer(" CID:12345 ") == "12345"


def test_reference_identifier_registry_normalizes_legacy_transport_aliases() -> None:
    hex_id = "0123456789abcdef0123456789abcdef01234567"
    cases = (
        (
            "go",
            _legacy_transport_url("https://purl.obolibrary.org/obo/GO_0005524"),
            "GO:0005524",
        ),
        (
            "interpro",
            _legacy_transport_url(
                "https://www.ebi.ac.uk/interpro/entry/interpro/IPR000001"
            ),
            "IPR000001",
        ),
        (
            "pfam",
            _legacy_transport_url("https://pfam.xfam.org/family/PF00001"),
            "PF00001",
        ),
        (
            "reactome",
            _legacy_transport_url("https://reactome.org/content/detail/r-hsa-164843"),
            "R-HSA-164843",
        ),
        (
            "pdb",
            _legacy_transport_url("https://www.rcsb.org/structure/1abc"),
            "1ABC",
        ),
        (
            "orcid",
            _legacy_transport_url("https://orcid.org/0000-0001-2345-6789"),
            "0000-0001-2345-6789",
        ),
        (
            "ror",
            _legacy_transport_url("https://ror.org/0ABCDEF12/"),
            "https://ror.org/0abcdef12",
        ),
        ("openalex_author", _legacy_transport_url("https://openalex.org/a10"), "A10"),
        (
            "semantic_scholar_paper",
            _legacy_transport_url(f"https://www.semanticscholar.org/paper/{hex_id}"),
            hex_id,
        ),
        (
            "semantic_scholar_author",
            _legacy_transport_url(f"https://www.semanticscholar.org/author/{hex_id}"),
            hex_id,
        ),
    )

    for family_name, raw_value, expected in cases:
        normalizer = reference_identifier_family(family_name).normalizer

        assert normalizer is not None
        assert normalizer(raw_value) == expected


def test_uniprot_reference_identifier_registry_canonicalizes_uppercase_accessions() -> (
    None
):
    normalizer = reference_identifier_family("uniprot_accession").normalizer

    assert normalizer is not None
    assert normalizer(" p12345 ") == "P12345"
    assert normalizer("q9y6k9") == "Q9Y6K9"


def test_chembl_reference_identifier_registry_canonicalizes_shared_families() -> None:
    taxonomy = reference_identifier_family("ncbi_taxonomy").normalizer
    doi = reference_identifier_family("doi").normalizer
    pmid = reference_identifier_family("pmid").normalizer
    pmcid = reference_identifier_family("pmcid").normalizer
    mesh = reference_identifier_family("mesh").normalizer

    assert taxonomy is not None
    assert taxonomy(" NCBITaxon:009606 ") == 9606
    assert taxonomy("https://www.ncbi.nlm.nih.gov/taxonomy/9606") == 9606
    assert taxonomy(True) is None

    assert doi is not None
    assert doi(" https://doi.org/10.1000/XYZ ") == "10.1000/xyz"

    assert pmid is not None
    assert pmid(" PMID:0012345 ") == "12345"
    assert pmid("pmid:abc") is None
    assert pmid("PMID:\u00b2") is None
    assert pmid("PMID:\u0660\u0661") == "1"

    assert pmcid is not None
    assert pmcid(" pmcid:pmc12345 ") == "PMC12345"
    assert pmcid("not-a-pmcid") == "not-a-pmcid"

    assert mesh is not None
    assert mesh(" mesh:d012345 ") == "D012345"
    assert mesh("bad-mesh") == "bad-mesh"


def test_semantic_scholar_corpus_id_registry_preserves_numeric_scalar_contract() -> (
    None
):
    corpus = reference_identifier_family("semantic_scholar_corpus")

    assert corpus.storage_representation == "numeric_scalar"
    assert corpus.collection_semantics == "scalar"
    assert corpus.normalizer is None


def test_ror_reference_identifier_canonicalizes_only_ror_inputs() -> None:
    """#12003 (CF-003): non-ROR text must not be rewritten as ror.org URLs."""
    normalizer = reference_identifier_family("ror").normalizer

    assert normalizer is not None

    # Bare ROR id and ROR URLs canonicalize to the https URL form.
    assert normalizer("0ABCDEF12") == "https://ror.org/0abcdef12"
    assert normalizer("https://ror.org/0ABCDEF12/") == ("https://ror.org/0abcdef12")
    assert normalizer("ror.org/02mhbdp94") == "https://ror.org/02mhbdp94"

    # Arbitrary URLs, DOI links, and free text pass through unchanged.
    assert normalizer("https://example.com/0abcdef12") == (
        "https://example.com/0abcdef12"
    )
    assert normalizer("https://doi.org/10.1234/example") == (
        "https://doi.org/10.1234/example"
    )
    assert normalizer("not-a-ror") == "not-a-ror"

    # Malformed ROR-shaped strings are preserved, not canonicalized.
    assert normalizer("https://ror.org/not-a-ror") == ("https://ror.org/not-a-ror")
    assert normalizer("0abcdef123") == "0abcdef123"


def test_build_reference_identifier_families_rejects_missing_required_keys() -> None:
    """Reject missing normalizer keys with a deterministic sorted diagnostic."""
    expected_keys = {s[3] for s in _REFERENCE_IDENTIFIER_FAMILY_SPECS if s[3]}
    with pytest.raises(ValueError, match="Missing required normalizer keys:") as exc:
        build_reference_identifier_families({})

    assert str(sorted(expected_keys)) in str(exc.value)


def test_build_reference_identifier_families_rejects_synthetic_orphan_key() -> None:
    """Reject a normalizer key absent from the governed family specifications."""
    expected_keys = {s[3] for s in _REFERENCE_IDENTIFIER_FAMILY_SPECS if s[3]}
    normalizers = dict.fromkeys(expected_keys)
    normalizers["synthetic_orphan_key"] = None

    with pytest.raises(ValueError, match="Unexpected extra normalizer keys:") as exc:
        build_reference_identifier_families(normalizers)

    assert "['synthetic_orphan_key']" in str(exc.value)


def test_build_reference_identifier_families_allows_explicit_none_normalizers() -> None:
    """Accept explicitly disabled normalizers for every required family key."""
    expected_keys = {s[3] for s in _REFERENCE_IDENTIFIER_FAMILY_SPECS if s[3]}
    normalizers = dict.fromkeys(expected_keys)

    families = build_reference_identifier_families(normalizers)
    assert len(families) == len(_REFERENCE_IDENTIFIER_FAMILY_SPECS)
    for family in families:
        assert family.normalizer is None
