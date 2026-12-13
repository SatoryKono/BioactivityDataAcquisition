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
"""Unit tests for custom DQ rule evaluators."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bioetl.domain.behavior._dq_rule_evaluators import (
    _conditional_matches,
    _cross_rule_violated,
    _custom_cross_rule_violated,
    _custom_rule_violated,
    _field_rule_violated,
)
from bioetl.domain.behavior._dq_condition_matchers import _condition_options
from bioetl.domain.behavior._dq_condition_matchers import _in_condition_matches
from bioetl.domain.behavior._dq_condition_matchers import _not_in_condition_matches
from bioetl.domain.behavior._dq_value_coercion import _coerce_list_like
from bioetl.domain.behavior._dq_value_coercion import _coerce_numeric_value
from bioetl.domain.behavior._dq_rule_evaluators_vocab import (
    _coerce_string_list_like,
    _coerce_target_json_list,
    _is_invalid_xref_item,
    _publication_taxonomy_strategy,
    _publication_taxonomy_rule_violated,
    _publication_taxonomy_vocabulary,
    _resolve_custom_validation_strategy,
    _target_json_vocabulary_strategy,
    _target_json_vocabulary_rule_violated,
    _target_xref_json_vocabulary_strategy,
    _target_xref_json_vocabulary_rule_violated,
    validate_target_organism_rule_violated,
)
from bioetl.domain.behavior.dq_rule_evaluator import _require_dq_rule_outcome
from bioetl.domain.behavior.dq_rule_evaluator import _apply_invalid_record_policy
from bioetl.domain.config.dq import DQConfig
from bioetl.domain.config.validation import CrossFieldValidation
from bioetl.domain.config.validation import FieldValidation
from bioetl.domain.exceptions import ValidationError
from bioetl.domain.types.dq_contracts import DQDisposition, DQRuleOutcome


pytestmark = pytest.mark.unit


def test_custom_evaluator_fail_closed_branches_are_explicit() -> None:
    with pytest.raises(ValidationError, match="Unknown custom validator: None"):
        _custom_rule_violated({}, "value", None)

    with pytest.raises(
        ValidationError,
        match="Unknown custom cross-field validator: None",
    ):
        _custom_cross_rule_violated({}, None)

    alias_rule = CrossFieldValidation(
        name="alias",
        fields=("doi", "publication_doi"),
        condition="custom",
        validator="validate_alias_equality",
    )
    assert _custom_cross_rule_violated(
        {"doi": "10.1/a", "publication_doi": "10.1/b"},
        alias_rule,
    )


def test_vocabulary_strategy_guards_reject_unresolved_names() -> None:
    assert _target_json_vocabulary_strategy([], None)
    assert _target_xref_json_vocabulary_strategy([], None)
    assert _publication_taxonomy_strategy("article", None)


@pytest.mark.parametrize("value", [object(), "   "])
def test_target_organism_rejects_non_string_or_empty_values(value: object) -> None:
    assert validate_target_organism_rule_violated({}, value)


def test_dq_outcome_type_guard_rejects_replacement_regression() -> None:
    with pytest.raises(
        TypeError,
        match="dataclass replacement did not preserve DQRuleOutcome",
    ):
        _require_dq_rule_outcome(object())


def test_cross_rule_requires_complete_conditional_configuration() -> None:
    rule = CrossFieldValidation(
        name="conditional",
        fields=("trigger", "required"),
        condition="conditional_required",
    )

    with pytest.raises(
        ValidationError,
        match="requires trigger_field and required_field",
    ):
        _cross_rule_violated({"trigger": True}, rule)


def test_xref_vocabulary_rejects_non_list_payload() -> None:
    assert _target_xref_json_vocabulary_rule_violated(
        object(),
        allowed_values=frozenset({"UniProt"}),
    )


def test_invalid_record_policy_preserves_already_blocking_outcome() -> None:
    outcome = DQRuleOutcome(
        rule_id="already-failed",
        violation_kind="business_rule_violation",
        severity="error",
        disposition=DQDisposition.FAIL,
    )

    assert (
        _apply_invalid_record_policy(
            outcome,
            dq_config=DQConfig(invalid_record_policy="quarantine"),
            severity="error",
        )
        is outcome
    )


def test_target_component_types_json_vocab_custom_rule_accepts_canonical_json() -> None:
    rule = FieldValidation(
        field="component_types",
        validation_type="custom",
        validator="validate_target_component_types_json_vocab",
    )

    assert (
        _field_rule_violated(
            {"component_types": '["DNA","PROTEIN"]'},
            rule,
        )
        is False
    )


def test_target_component_types_json_vocab_custom_rule_rejects_unknown_member() -> None:
    rule = FieldValidation(
        field="component_types",
        validation_type="custom",
        validator="validate_target_component_types_json_vocab",
    )

    assert (
        _field_rule_violated(
            {"component_types": '["PROTEIN","UNKNOWN_COMPONENT"]'},
            rule,
        )
        is True
    )


def test_target_component_relationships_json_vocab_custom_rule_rejects_malformed_json() -> (
    None
):
    rule = FieldValidation(
        field="component_relationships",
        validation_type="custom",
        validator="validate_target_component_relationships_json_vocab",
    )

    assert (
        _field_rule_violated(
            {"component_relationships": "not-json"},
            rule,
        )
        is True
    )


def test_target_cross_references_json_vocab_custom_rule_accepts_governed_sources() -> (
    None
):
    rule = FieldValidation(
        field="cross_references",
        validation_type="custom",
        validator="validate_target_xref_src_db_json_vocab",
    )

    assert (
        _field_rule_violated(
            {
                "cross_references": (
                    '[{"xref_id":"P12345","xref_src_db":"UniProt"},'
                    '{"xref_id":"IPR000001","xref_src_db":"InterPro"}]'
                )
            },
            rule,
        )
        is False
    )


def test_target_cross_references_json_vocab_custom_rule_accepts_cgd_source() -> None:
    rule = FieldValidation(
        field="cross_references",
        validation_type="custom",
        validator="validate_target_xref_src_db_json_vocab",
    )

    assert (
        _field_rule_violated(
            {"cross_references": ('[{"xref_id":"CAL0000189182","xref_src_db":"CGD"}]')},
            rule,
        )
        is False
    )


def test_target_cross_references_json_vocab_custom_rule_rejects_unknown_source() -> (
    None
):
    rule = FieldValidation(
        field="cross_references",
        validation_type="custom",
        validator="validate_target_xref_src_db_json_vocab",
    )

    assert (
        _field_rule_violated(
            {
                "cross_references": (
                    '[{"xref_id":"P12345","xref_src_db":"UniProt"},'
                    '{"xref_id":"XYZ1","xref_src_db":"UnknownDB"}]'
                )
            },
            rule,
        )
        is True
    )


def test_target_component_xrefs_json_vocab_custom_rule_rejects_unknown_source() -> None:
    rule = FieldValidation(
        field="target_component_xrefs",
        validation_type="custom",
        validator="validate_target_component_xref_src_db_json_vocab",
    )

    assert (
        _field_rule_violated(
            {
                "target_component_xrefs": (
                    '[{"xref_id":"P12345","xref_src_db":"UniProt"},'
                    '{"xref_id":"XYZ1","xref_src_db":"UnknownDB"}]'
                )
            },
            rule,
        )
        is True
    )


def test_target_organism_custom_rule_accepts_classifiable_non_binomial_names() -> None:
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    assert (
        _field_rule_violated(
            {"organism": "Bacteria", "taxonomy_id": 2},
            rule,
        )
        is False
    )
    assert (
        _field_rule_violated(
            {
                "organism": "Influenza A virus (strain A/Aichi/2/1968 H3N2)",
                "taxonomy_id": 387139,
            },
            rule,
        )
        is False
    )
    assert (
        _field_rule_violated(
            {"organism": "Trichophyton", "taxonomy_id": 5550},
            rule,
        )
        is False
    )


def test_target_organism_custom_rule_accepts_supported_chembl_target_organisms() -> (
    None
):
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    supported_cases = (
        {"organism": "Ascaris suum", "taxonomy_id": 6253},
        {"organism": "Saccharomyces cerevisiae S288c", "taxonomy_id": 559292},
        {"organism": "Penicillium chrysogenum", "taxonomy_id": 5076},
        {"organism": "Caenorhabditis elegans", "taxonomy_id": 6239},
    )

    for record in supported_cases:
        assert _field_rule_violated(record, rule) is False


def test_target_organism_custom_rule_rejects_unclassifiable_non_binomial_name() -> None:
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    assert (
        _field_rule_violated(
            {"organism": "Unknown blob", "taxonomy_id": 999999},
            rule,
        )
        is True
    )


def test_target_organism_custom_rule_keeps_binomial_fallback_without_taxonomy_id() -> (
    None
):
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    assert (
        _field_rule_violated(
            {"organism": "Unknown blob"},
            rule,
        )
        is False
    )


def test_target_organism_custom_rule_preserves_historical_binomial_acceptance() -> None:
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    preserved_regex_cases = (
        {"organism": "Homo sapiens"},
        {"organism": "Mus musculus"},
        {"organism": "Unknown blob"},
    )

    for record in preserved_regex_cases:
        assert _field_rule_violated(record, rule) is False


def test_target_organism_custom_rule_rejects_malformed_labels_without_supported_match() -> (
    None
):
    rule = FieldValidation(
        field="organism",
        validation_type="custom",
        validator="validate_target_organism_supported_name",
    )

    rejected_cases = (
        {"organism": "unknown blob"},
        {"organism": "UnknownBlob"},
        {"organism": "??"},
    )

    for record in rejected_cases:
        assert _field_rule_violated(record, rule) is True


def test_field_rule_dispatch_covers_required_null_range_pattern_and_enum_rules() -> (
    None
):
    assert _field_rule_violated(
        {},
        FieldValidation(field="pmid", validation_type="required"),
    )
    assert _field_rule_violated(
        {"pmid": None},
        FieldValidation(field="pmid", validation_type="not_null"),
    )
    assert _field_rule_violated(
        {"pmid": float("nan")},
        FieldValidation(field="pmid", validation_type="required"),
    )
    assert _field_rule_violated(
        {"pmid": float("nan")},
        FieldValidation(field="pmid", validation_type="not_null"),
    )
    assert not _field_rule_violated(
        {"year": 2024},
        FieldValidation(
            field="year",
            validation_type="range",
            min_value=1900,
            max_value=2100,
        ),
    )
    assert _field_rule_violated(
        {"year": "not-numeric"},
        FieldValidation(
            field="year",
            validation_type="range",
            min_value=1900,
            max_value=2100,
        ),
    )
    assert not _field_rule_violated(
        {"doi": "10.1000/example"},
        FieldValidation(field="doi", validation_type="pattern", pattern=r"^10\."),
    )
    assert _field_rule_violated(
        {"doi": "bad"},
        FieldValidation(field="doi", validation_type="pattern", pattern=r"^10\."),
    )
    assert not _field_rule_violated(
        {"source": "pubmed"},
        FieldValidation(
            field="source",
            validation_type="enum",
            allowed=("pubmed", "crossref"),
        ),
    )
    assert _field_rule_violated(
        {"source": "unknown"},
        FieldValidation(
            field="source",
            validation_type="enum",
            allowed=("pubmed", "crossref"),
        ),
    )
    # JSON list/object values must violate enum without TypeError (#14202).
    assert _field_rule_violated(
        {"source": []},
        FieldValidation(
            field="source",
            validation_type="enum",
            allowed=("pubmed", "crossref"),
        ),
    )
    assert _field_rule_violated(
        {"source": {}},
        FieldValidation(
            field="source",
            validation_type="enum",
            allowed=("pubmed", "crossref"),
        ),
    )


def test_field_rule_dispatch_covers_max_length_list_custom_and_unknown_rules() -> None:
    assert not _field_rule_violated(
        {"title": "short"},
        FieldValidation(field="title", validation_type="max_length", max_length=10),
    )
    assert _field_rule_violated(
        {"title": "too long"},
        FieldValidation(field="title", validation_type="max_length", max_length=3),
    )
    assert not _field_rule_violated(
        {"authors": ["A"]},
        FieldValidation(field="authors", validation_type="not_empty_list"),
    )
    assert _field_rule_violated(
        {"authors": []},
        FieldValidation(field="authors", validation_type="not_empty_list"),
    )
    assert not _field_rule_violated(
        {"smiles": "CCO"},
        FieldValidation(
            field="smiles",
            validation_type="custom",
            validator="smiles_validator",
        ),
    )
    assert _field_rule_violated(
        {"smiles": "invalid smiles"},
        FieldValidation(
            field="smiles",
            validation_type="custom",
            validator="smiles_validator",
        ),
    )
    assert not _field_rule_violated(
        {"field": "value"},
        FieldValidation(field="field", validation_type="required"),
    )


def test_field_rule_dispatch_covers_malformed_rule_inputs_and_unknown_dispatcher() -> (
    None
):
    unknown_rule = SimpleNamespace(field="field", validation_type="unknown")
    with pytest.raises(
        ValidationError,
        match="Unknown field validation type: 'unknown'",
    ):
        _field_rule_violated({"field": "value"}, unknown_rule)  # type: ignore[arg-type]

    # Incomplete pattern rules are rejected at construction time.
    with pytest.raises(ValueError, match="pattern"):
        FieldValidation(field="doi", validation_type="pattern", pattern=None)
    assert _field_rule_violated(
        {"doi": 10},
        FieldValidation(field="doi", validation_type="pattern", pattern=r"^10\."),
    )
    with pytest.raises(ValueError, match="max_length"):
        FieldValidation(field="title", validation_type="max_length", max_length=None)
    assert _field_rule_violated(
        {"title": 123},
        FieldValidation(field="title", validation_type="max_length", max_length=5),
    )
    assert _field_rule_violated(
        {"authors": object()},
        FieldValidation(field="authors", validation_type="not_empty_list"),
    )
    with pytest.raises(
        ValidationError,
        match="Unknown custom validator: 'unknown'",
    ):
        _field_rule_violated(
            {"field": "value"},
            FieldValidation(
                field="field",
                validation_type="custom",
                validator="unknown",
            ),
        )
    assert _field_rule_violated(
        {"protein_class_id": "PC1", "parent_id": "PC1"},
        FieldValidation(
            field="protein_class_id",
            validation_type="custom",
            validator="validate_hierarchy_no_self_reference",
        ),
    )


def test_field_rule_dispatch_ignores_optional_missing_values() -> None:
    assert not _field_rule_violated(
        {},
        FieldValidation(
            field="optional",
            validation_type="range",
            min_value=0,
            max_value=10,
        ),
    )
    assert not _field_rule_violated(
        {"optional": None},
        FieldValidation(field="optional", validation_type="pattern", pattern=r".+"),
    )
    assert not _field_rule_violated(
        {"optional": None},
        FieldValidation(field="optional", validation_type="enum", allowed=("x",)),
    )
    assert not _field_rule_violated(
        {"optional": None},
        FieldValidation(
            field="optional", validation_type="custom", validator="unknown"
        ),
    )


def test_cross_rule_dispatch_covers_standard_conditions_and_unknown_condition() -> None:
    assert _cross_rule_violated(
        {"a": 1},
        CrossFieldValidation(name="all", fields=("a", "b"), condition="all_present"),
    )
    assert _cross_rule_violated(
        {"a": None, "b": None},
        CrossFieldValidation(name="any", fields=("a", "b"), condition="any_present"),
    )
    assert _cross_rule_violated(
        {"a": 1, "b": 2},
        CrossFieldValidation(
            name="exclusive",
            fields=("a", "b"),
            condition="mutually_exclusive",
        ),
    )
    assert _cross_rule_violated(
        {"trigger": "yes"},
        CrossFieldValidation(
            name="conditional",
            fields=("trigger", "required"),
            condition="conditional_required",
            trigger_field="trigger",
            required_field="required",
        ),
    )
    assert not _cross_rule_violated(
        {"trigger": None},
        CrossFieldValidation(
            name="conditional",
            fields=("trigger", "required"),
            condition="conditional_required",
            trigger_field="trigger",
            required_field="required",
        ),
    )
    assert _cross_rule_violated(
        {"protein_class_id": "PC1", "parent_id": "PC1"},
        CrossFieldValidation(
            name="custom",
            fields=("protein_class_id", "parent_id"),
            condition="custom",
            validator="validate_hierarchy_no_self_reference",
        ),
    )
    with pytest.raises(
        ValidationError,
        match="Unknown custom cross-field validator: None",
    ):
        _cross_rule_violated(
            {"a": 1},
            CrossFieldValidation(name="unknown", fields=("a",), condition="custom"),
        )
    unknown_rule = SimpleNamespace(fields=("a",), condition="unknown")
    with pytest.raises(
        ValidationError,
        match="Unknown cross-field validation condition: 'unknown'",
    ):
        _cross_rule_violated({"a": 1}, unknown_rule)  # type: ignore[arg-type]


def test_cross_rule_equality_passes_with_zero_or_one_present_value() -> None:
    rule = CrossFieldValidation(
        name="alias_eq",
        fields=("doi", "publication_doi"),
        condition="equality",
    )

    assert _cross_rule_violated({}, rule) is False
    assert _cross_rule_violated({"doi": "10.1000/xyz"}, rule) is False
    assert _cross_rule_violated({"publication_doi": "10.1000/xyz"}, rule) is False


def test_cross_rule_equality_detects_mismatched_present_values() -> None:
    rule = CrossFieldValidation(
        name="alias_eq",
        fields=("doi", "publication_doi"),
        condition="equality",
    )

    assert (
        _cross_rule_violated(
            {"doi": "10.1000/xyz", "publication_doi": "10.1000/xyz"},
            rule,
        )
        is False
    )
    assert (
        _cross_rule_violated(
            {"doi": "10.1000/xyz", "publication_doi": "10.1000/abc"},
            rule,
        )
        is True
    )


class _ConditionalRule:
    condition_field = "kind"
    condition_operator = "eq"
    condition_value = "target"


class _UnknownConditionalRule:
    condition_field = "kind"
    condition_operator = "unknown"
    condition_value = "target"


def test_conditional_matches_uses_registered_matchers_and_rejects_unknown_operator() -> (
    None
):
    assert _conditional_matches({"kind": "target"}, _ConditionalRule()) is True  # type: ignore[arg-type]
    assert _conditional_matches({"kind": "other"}, _ConditionalRule()) is False  # type: ignore[arg-type]
    with pytest.raises(
        ValidationError,
        match="Unknown conditional operator: 'unknown'",
    ):
        _conditional_matches({"kind": "target"}, _UnknownConditionalRule())  # type: ignore[arg-type]


def test_condition_options_and_membership_matchers_are_tuple_stable() -> None:
    assert _condition_options("target") == ("target",)
    assert _condition_options(("target", "decoy")) == ("target", "decoy")
    assert _in_condition_matches("target", ("target", "decoy")) is True
    assert _in_condition_matches("missing", "target") is False
    assert _not_in_condition_matches("missing", ("target", "decoy")) is True
    assert _not_in_condition_matches("target", "target") is False


def test_value_coercion_rejects_bool_numeric_and_decodes_json_lists() -> None:
    assert _coerce_numeric_value(True) is None
    assert _coerce_numeric_value("1.25") == 1.25
    assert _coerce_numeric_value("not-numeric") is None
    assert _coerce_list_like(("a", "b")) == ["a", "b"]
    assert sorted(_coerce_list_like({"b", "a"}) or []) == ["a", "b"]
    assert _coerce_list_like('["a", 1]') == ["a", 1]
    assert _coerce_list_like("not-json") is None


def test_vocabulary_strategy_resolution_and_target_json_coercion() -> None:
    strategy = _resolve_custom_validation_strategy(
        "validate_target_component_types_json_vocab"
    )
    assert strategy is not None
    assert (
        strategy('["PROTEIN"]', "validate_target_component_types_json_vocab") is False
    )
    assert strategy('["UNKNOWN"]', "validate_target_component_types_json_vocab") is True
    assert _resolve_custom_validation_strategy("missing") is None

    assert _coerce_string_list_like("") == []
    assert _coerce_string_list_like("{}") is None
    assert _coerce_string_list_like("[not-json]") is None
    assert _coerce_target_json_list(["PROTEIN"]) == ["PROTEIN"]
    assert _coerce_target_json_list({"bad": "shape"}) is None
    assert _target_json_vocabulary_rule_violated(
        ["PROTEIN", 123],
        allowed_values=frozenset({"PROTEIN"}),
    )


def test_xref_and_publication_taxonomy_vocabulary_strategies() -> None:
    xref_strategy = _resolve_custom_validation_strategy(
        "validate_target_xref_src_db_json_vocab"
    )
    assert xref_strategy is not None
    assert (
        xref_strategy(
            '[{"xref_src_db":"UniProt"}]',
            "validate_target_xref_src_db_json_vocab",
        )
        is False
    )
    assert (
        xref_strategy(
            '[{"xref_src_db":"UnknownDB"}]',
            "validate_target_xref_src_db_json_vocab",
        )
        is True
    )
    assert _target_xref_json_vocabulary_rule_violated(
        ["bad"],
        allowed_values=frozenset({"UniProt"}),
    )
    assert _is_invalid_xref_item({"xref_src_db": 1}, frozenset({"UniProt"}))

    taxonomy = _publication_taxonomy_vocabulary(
        "validate_publication_type_unified_taxonomy"
    )
    assert taxonomy is not None
    taxonomy_strategy = _resolve_custom_validation_strategy(
        "validate_publication_type_unified_taxonomy"
    )
    assert taxonomy_strategy is not None
    assert (
        taxonomy_strategy(
            "not-in-taxonomy", "validate_publication_type_unified_taxonomy"
        )
        is True
    )
    assert not _publication_taxonomy_rule_violated(
        "research-article",
        allowed_values=frozenset({"research-article"}),
    )
    assert _publication_taxonomy_rule_violated(
        123,
        allowed_values=frozenset({"research-article"}),
    )
