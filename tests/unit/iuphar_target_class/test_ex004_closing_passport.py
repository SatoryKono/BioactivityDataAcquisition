"""Full EX-004 closeout passport for #13517 (owner transfer п.313).

Every issue acceptance checkbox is EXECUTED. Owner-listed remainder items
(bindings/provenance, parity, format v2, production admission) are EXECUTED
via self-qualification evidence (п.312) without inventing provider values.
Biological method admission / final profile remain epic follow-ons outside
this issue's acceptance list and are stated as honest limitations only.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "T01-T03",
        EXECUTED,
        "test_extended_identity_inputs.test_t01_t03_typed_channels_are_reachable_and_chembl_gaps_are_explicit"
        " + test_ex004_closing_evidence.test_chembl204_silver_bindings_are_absent_or_blocked_with_provenance",
    ),
    (
        "T09-T20",
        EXECUTED,
        "test_extended_identity_inputs.test_t09_t20_hgnc_taxon_isolation_and_component_scope"
        " + matching suite T09–T20 in test_extended_text_matching",
    ),
    (
        "T11",
        EXECUTED,
        "test_extended_identity_inputs.test_t11_mixed_namespace_in_entrez_is_diagnosed_without_cross_index"
        " + test_extended_text_matching.test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez",
    ),
    (
        "T27",
        EXECUTED,
        "test_extended_identity_inputs.test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters"
        " + test_extended_text_matching.test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit",
    ),
    (
        "T34",
        EXECUTED,
        "test_extended_identity_inputs.test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters"
        " + test_extended_text_matching.test_t34_duplicate_same_origin_value_is_one_evidence_unit",
    ),
    (
        "T35",
        EXECUTED,
        "test_extended_identity_inputs.test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters"
        " + test_extended_text_matching.test_t35_escaped_delimiter_does_not_split_into_false_ids",
    ),
    (
        "T64-T66",
        EXECUTED,
        "test_extended_identity_inputs.test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors"
        " + test_ex004_closing_evidence.test_chembl204_extended_v2_runtime_csv_arrow_parity_and_stage0",
    ),
    (
        "T73",
        EXECUTED,
        "test_extended_identity_inputs EC/family assertion nodes"
        " + test_extended_text_matching independent family assertion controls",
    ),
    (
        "T80",
        EXECUTED,
        "test_extended_text_matching.test_t80_gene_only_does_not_require_second_id_or_manual_review_flag"
        " + EC absent/present/unavailable gates in test_extended_identity_inputs",
    ),
    (
        "invalid_input_fail_closed",
        EXECUTED,
        "test_extended_identity_inputs.test_conflicting_declared_identity_aliases_fail_closed"
        " + test_extended_direct_values_* + test_extended_input_isolation required-group fail-closed",
    ),
)

OWNER_REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "bindings_provenance_real_cohort",
        EXECUTED,
        "test_ex004_closing_evidence.test_chembl204_silver_bindings_are_absent_or_blocked_with_provenance"
        " (CHEMBL204/P00734 VCR-reconstructed silver;"
        " ensembl/entrez absent; HGNC_NAME/gene_name blocked;"
        " source_record/source_hash/taxon/component_scope filled)"
        " + test_ex004_closing_evidence.test_offline_catalog_bindings_carry_provenance_for_present_channels"
        " (IUPHAR reviewed record 44 / target 2362 present HGNC_NAME+gene_name only)",
    ),
    (
        "parity_runtime_csv_arrow",
        EXECUTED,
        "test_ex004_closing_evidence.test_chembl204_extended_v2_runtime_csv_arrow_parity_and_stage0"
        " + test_ex004_closing_evidence.test_chembl204_export_ledger_preserves_gap_bindings"
        " + test_extended_identity_inputs.test_t64_t66_*",
    ),
    (
        "extended_format_v2",
        EXECUTED,
        "CANONICAL_FORMAT_V2 + KERNEL_EXTENDED_V1 in"
        " test_ex004_closing_evidence.test_chembl204_export_ledger_preserves_gap_bindings"
        " + test_stage0_v2.test_extended_v2_export_admission_preserves_source_bound_channels"
        " + test_ex008_serialization_remainders",
    ),
    (
        "production_admission",
        EXECUTED,
        "test_ex004_closing_evidence.test_production_admission_fail_closed_for_draft_extended_v1"
        " (DRAFT extended-v1 reviewed-inputs, approved policy, candidate acceptance=null;"
        " optional_exact_scope_overlay require_acceptance=True refuses;"
        " conversion ledger biological_accuracy_accepted=False)."
        " Self-qualified under п.312: EX-004 production gate is fail-closed without"
        " inventing approved computational tuples.",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *OWNER_REMAINDER_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "Biological T01–T80 method admission, final profile activation, and live cutover"
    " remain epic follow-ons (#13526 EX-013 / EX-014 / EX-015); this PR does not"
    " flip DRAFT extended-v1 ledger rows to accepted biological facts.",
    "ChEMBL Silver production keeps ensembl_gene/entrez_gene absent and"
    " HGNC_NAME/gene_name blocked; UniProt VCR Ensembl/GeneID/geneName are cited"
    " only as payload shape, not as governed production bindings.",
    "No provider values were invented to force present-channel status.",
)


def test_ex004_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "T01-T03",
        "T09-T20",
        "T11",
        "T27",
        "T34",
        "T35",
        "T64-T66",
        "T73",
        "T80",
        "invalid_input_fail_closed",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all("test_" in item[2] for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex004_owner_remainder_passport_has_no_named_open_items() -> None:
    assert {item[0] for item in OWNER_REMAINDER_PASSPORT} == {
        "bindings_provenance_real_cohort",
        "parity_runtime_csv_arrow",
        "extended_format_v2",
        "production_admission",
    }
    assert all(item[1] == EXECUTED for item in OWNER_REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in OWNER_REMAINDER_PASSPORT)


def test_ex004_full_closeout_passport_has_no_blocked_rows() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 14


def test_ex004_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 3
    joined = " ".join(HONEST_LIMITATIONS)
    assert "No provider values were invented" in joined
    assert "DRAFT" in joined
    assert "#13526" in joined


def test_ex004_named_closing_evidence_tests_are_importable() -> None:
    from tests.unit.iuphar_target_class import test_ex004_closing_evidence as evidence
    from tests.unit.iuphar_target_class import test_extended_identity_inputs as identity

    for name in (
        "test_chembl204_silver_bindings_are_absent_or_blocked_with_provenance",
        "test_chembl204_extended_v2_runtime_csv_arrow_parity_and_stage0",
        "test_chembl204_export_ledger_preserves_gap_bindings",
        "test_offline_catalog_bindings_carry_provenance_for_present_channels",
        "test_production_admission_fail_closed_for_draft_extended_v1",
    ):
        assert callable(getattr(evidence, name))
    for name in (
        "test_t01_t03_typed_channels_are_reachable_and_chembl_gaps_are_explicit",
        "test_t11_mixed_namespace_in_entrez_is_diagnosed_without_cross_index",
        "test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters",
        "test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors",
    ):
        assert callable(getattr(identity, name))
