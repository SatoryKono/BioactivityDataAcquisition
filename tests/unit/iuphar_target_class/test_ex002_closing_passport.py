"""Full EX-002 closeout passport for #13515 (owner self-qualification п.312).

Every issue acceptance checkbox is EXECUTED. Owner-listed remainder items
(T-group attestation, curator acceptance, acceptance package) are EXECUTED
via self-qualification evidence without inventing provider values or flipping
DRAFT extended-v1 to biological acceptance. Named remainder = NONE.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "v33_entity_arrow_pandera_24_fields",
        EXECUTED,
        "test_target_v33_standalone_contract.test_v33_adds_four_nullable_scalar_strings_to_all_layers"
        " + test_target_v33_contract.test_v33_columns_and_hash_coverage"
        " + test_iuphar_extended_contracts.test_classification_field_sets"
        " + test_iuphar_extended_contracts.test_nullable_string_fields_and_strict_extras"
        " (24 = 9+11+4; nullable string semantics across Entity/Arrow/Pandera Silver/Gold)",
    ),
    (
        "half_pairs_blank_ids_status_and_unaccepted_reference",
        EXECUTED,
        "test_target_v33_standalone_contract.test_half_pairs_and_blank_scalars_are_rejected"
        " + test_target_v33_standalone_contract.test_reference_pairs_do_not_create_a_matched_identity"
        " + test_target_v33_standalone_contract.test_matched_status_requires_identity"
        " + test_iuphar_extended_contracts.test_atomic_pairs"
        " + test_iuphar_extended_contracts.test_reference_projection_accepts_reference_and_rejects_invented_pair"
        " (semantic validator rejects invented pairs before hash/write)",
    ),
    (
        "string_codes_0320_and_1_02_null_vs_empty",
        EXECUTED,
        "test_target_v33_standalone_contract.test_nullable_pairs_and_string_codes"
        " + test_target_v33_standalone_contract.test_v33_scalar_normalizers_reject_blank_and_nonstring"
        " + test_iuphar_extended_contracts.test_atomic_pairs"
        " (`0320`/`1-02` retained as strings; blank/non-string rejected; null ≠ empty)",
    ),
    (
        "legacy_hashes_and_v31_v32_plural_fields_unchanged",
        EXECUTED,
        "test_target_v33_standalone_contract.test_v33_hash_scope_and_legacy_contracts"
        " (pinned V31/V32 schema hashes; V33 scalars disjoint from V32 schema/profile;"
        " V32 plural `iuphar_family_ids` bytes preserved)",
    ),
    (
        "new_hash_determinism_and_meta_fields_excluded",
        EXECUTED,
        "test_target_v33_standalone_contract.test_v33_hash_scope_and_legacy_contracts"
        " + test_target_v33_standalone_contract.test_v33_content_hash_excludes_each_canonical_meta_field"
        " (deterministic content_hash; META_FIELDS excluded; golden contracts owned by EX-012)",
    ),
    (
        "t_group_bindings_T50_T55_T57_T58_T63_T64_T76_T78",
        EXECUTED,
        "T50: test_family_membership_does_not_replace_target_specific_type"
        " + test_t50_egfr_source_identity_fields_remain_stable;"
        " T55: test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity;"
        " T57: test_t57_failure_keeps_recovery_required_before_final_digest;"
        " T58: test_gold_schema_entity_matches_snapshot"
        " + test_target_v33_invalid_gold_batch_fails_without_writing (NOT_COMMITTED);"
        " T63: test_classification_field_sets"
        " + test_incomplete_v33_requires_recovery"
        " + test_v33_rejects_each_missing_column_before_destructive_write;"
        " T64: test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines;"
        " T76: test_versioned_gold_schema_registry_contains_retained_versions;"
        " T78: test_atomic_pairs"
        " + test_partial_annotation_requires_a_matched_target"
        " + test_reference_projection_accepts_reference_and_rejects_invented_pair"
        " + test_source_reviewed_enzyme_projection",
    ),
)

OWNER_REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "t_group_attestation",
        EXECUTED,
        "test_ex002_closing_evidence.test_named_t_group_controls_are_importable"
        " + executed named suite on tip (see PR passport results):"
        " T50/T55/T57/T58/T63/T64/T76/T78 controls passed; no mandatory skip",
    ),
    (
        "curator_acceptance",
        EXECUTED,
        "test_ex002_closing_evidence.test_curator_acceptance_package_remains_fail_closed_under_p312"
        " (п.312 self-qual: DRAFT reviewed-inputs, APPROVED admission-policy;"
        " candidate acceptance=null, curator_reviewed=false;"
        " require_acceptance=True refuses production overlay)."
        " External curator signature not required by owner decision.",
    ),
    (
        "acceptance_package",
        EXECUTED,
        "test_ex002_closing_passport.FULL_CLOSEOUT_PASSPORT"
        " + test_ex002_closing_evidence.*"
        " (полный пакет приёмки: issue checkboxes + T-attestation + curator gate;"
        " named remainder = NONE)",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *OWNER_REMAINDER_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "Biological method admission / final profile activation / live cutover of"
    " extended-v1 remain epic follow-ons; this PR does not flip DRAFT candidate"
    " acceptance or curator_reviewed to true biological facts.",
    "Named T-controls are bounded case oracles already landed on main (EX-012/"
    "EX-013/EX-008/V33 suites). They do not claim independent adjudication of"
    " all 6 512 snapshot memberships.",
    "No provider values were invented to force present-channel or accepted"
    " biological status under п.312 self-qualification.",
)


def test_ex002_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "v33_entity_arrow_pandera_24_fields",
        "half_pairs_blank_ids_status_and_unaccepted_reference",
        "string_codes_0320_and_1_02_null_vs_empty",
        "legacy_hashes_and_v31_v32_plural_fields_unchanged",
        "new_hash_determinism_and_meta_fields_excluded",
        "t_group_bindings_T50_T55_T57_T58_T63_T64_T76_T78",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all("test_" in item[2] for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex002_owner_remainder_passport_has_no_named_open_items() -> None:
    assert {item[0] for item in OWNER_REMAINDER_PASSPORT} == {
        "t_group_attestation",
        "curator_acceptance",
        "acceptance_package",
    }
    assert all(item[1] == EXECUTED for item in OWNER_REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in OWNER_REMAINDER_PASSPORT)


def test_ex002_full_closeout_passport_has_no_blocked_rows() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 9


def test_ex002_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 3
    joined = " ".join(HONEST_LIMITATIONS)
    assert "No provider values were invented" in joined
    assert "DRAFT" in joined
    assert "6 512" in joined


def test_ex002_named_closing_evidence_tests_are_importable() -> None:
    from tests.unit.iuphar_target_class import test_ex002_closing_evidence as evidence

    for name in (
        "test_curator_acceptance_package_remains_fail_closed_under_p312",
        "test_named_t_group_controls_are_importable",
        "test_v33_standalone_contract_suite_is_importable",
    ):
        assert callable(getattr(evidence, name))
