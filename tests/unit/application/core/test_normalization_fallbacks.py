# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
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
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for shared application normalization fallback helpers."""

from __future__ import annotations

import pytest

from bioetl.application.core.normalization_fallbacks import (
    UNHANDLED_FALLBACK_NORMALIZATION,
    canonicalize_json_like_string,
    count_enantiomers_if_enabled,
    is_date_field,
    is_doi_field,
    is_json_like_string,
    is_pmid_field,
    is_smiles_field,
    normalize_named_text_field,
    normalize_special_fallback_field,
)
from bioetl.application.core.normalization_rules import NormalizationRulesPolicy
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.ports.noop import NoOpStereochemistry


pytestmark = pytest.mark.unit


def test_field_classifiers_cover_expected_fallback_cases() -> None:
    rules = NormalizationRulesPolicy()
    assert is_doi_field("publication_doi", rule_set=rules) is True
    assert is_pmid_field("publication_pmid", rule_set=rules) is True
    assert is_date_field("publication_date", rule_set=rules) is True
    assert is_date_field("created_ts", rule_set=rules) is False
    assert is_smiles_field("canonical_smiles") is True


def test_json_like_string_detection_and_canonicalization() -> None:
    assert is_json_like_string(' {"b":2,"a":1} ') is True
    assert is_json_like_string("plain text") is False
    assert canonicalize_json_like_string(' {"b":2,"a":1} ') == '{"a":1,"b":2}'
    assert canonicalize_json_like_string("{not json}") == "{not json}"


def test_named_text_fallback_normalizers_use_rule_buckets() -> None:
    rules = NormalizationRulesPolicy()
    assert (
        normalize_named_text_field("title", "  Example <b>Title</b>  ", rule_set=rules)
        == "Example Title"
    )
    assert (
        normalize_named_text_field("abstract", "  Example   abstract  ", rule_set=rules)
        == "Example abstract"
    )
    assert normalize_named_text_field("oa_status", " GOLD ", rule_set=rules) == "gold"
    assert normalize_named_text_field("other", " value ", rule_set=rules) is None


def test_special_fallback_normalizers_delegate_to_canonical_helpers() -> None:
    rules = NormalizationRulesPolicy()
    assert (
        normalize_special_fallback_field(
            "publication_doi",
            " https://doi.org/10.1000/ABC ",
            rule_set=rules,
        )
        == "10.1000/abc"
    )
    assert (
        normalize_special_fallback_field(
            "publication_pmid", " PMID:12345 ", rule_set=rules
        )
        == "12345"
    )
    assert (
        normalize_special_fallback_field("publication_date", "2024-02", rule_set=rules)
        == "2024-02-29"
    )
    assert (
        normalize_special_fallback_field("canonical_smiles", "C", rule_set=rules) == "C"
    )
    assert (
        normalize_special_fallback_field("other", "value", rule_set=rules)
        is UNHANDLED_FALLBACK_NORMALIZATION
    )


class _NeverCalculate:
    def count_enantiomers(
        self, smiles: str, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        pytest.fail(
            f"Unexpected calculator call for policy {policy.policy_version}: {smiles!r}"
        )


@pytest.mark.parametrize("structure", [None, "", "  ", "CCO"])
def test_disabled_stereochemistry_skips_empty_and_present_inputs(
    structure: str | None,
) -> None:
    assert (
        count_enantiomers_if_enabled(
            structure, policy=StereoPolicy(enabled=False), calculator=_NeverCalculate()
        )
        is None
    )


@pytest.mark.parametrize("structure", [None, "", "  	"])
def test_enabled_stereochemistry_short_circuits_missing_structure(
    structure: str | None,
) -> None:
    result = count_enantiomers_if_enabled(
        structure, policy=StereoPolicy(enabled=True), calculator=_NeverCalculate()
    )
    assert result is not None
    assert result.status is StereochemistryStatus.MISSING_STRUCTURE
    assert result.policy_version == "1.0.0"
    assert result.enantiomer_pairs is None


def test_enabled_stereochemistry_preserves_toolkit_unavailable_outcome() -> None:
    policy = StereoPolicy(enabled=True, policy_version="2.0.0")
    result = count_enantiomers_if_enabled(
        "CCO", policy=policy, calculator=NoOpStereochemistry()
    )
    assert result is not None
    assert result.status is StereochemistryStatus.TOOLKIT_UNAVAILABLE
    assert result.policy_version == "2.0.0"
    assert (result.enantiomer_pairs, result.chiral_isomers, result.achiral_isomers) == (
        None,
        None,
        None,
    )


def test_enabled_stereochemistry_passes_structure_and_policy_to_toolkit() -> None:
    policy = StereoPolicy(enabled=True, max_isomers_limit=12, random_seed=7)
    expected = EnantiomerCountResult(
        status=StereochemistryStatus.LIMIT_EXCEEDED,
        policy_version=policy.policy_version,
    )

    class _Calculator:
        def count_enantiomers(
            self, smiles: str, *, policy: StereoPolicy
        ) -> EnantiomerCountResult:
            assert smiles == "CCO"
            assert policy.max_isomers_limit == 12
            assert policy.random_seed == 7
            return expected

    result = count_enantiomers_if_enabled(
        "  CCO  ", policy=policy, calculator=_Calculator()
    )
    assert result is expected
