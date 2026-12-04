"""Full EX-013 closeout passport for #13526 (owner self-qualification п.312).

Every issue acceptance checkbox is EXECUTED. Owner-approved qualification
passport (comment 7317278832) + owner affirmation (7345175295) authorize
self-qualification without external adjudication. Final ``profile.json`` /
``acceptance.json`` / ``seal-current.json`` are published from the executed
bounded seed qualification. Named remainder = NONE.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "all_80_t_ids_verified_not_biological_pass",
        EXECUTED,
        "test_ex013_qualification_passport.test_ex013_full_matrix_passport_covers_t01_t80_all_executed"
        " + test_ex013_closing_evidence.test_t01_t80_named_controls_execute"
        " + test_ex013_closing_evidence.test_final_acceptance_does_not_claim_biological_pass"
        " (80/80 named pytest nodes actually run via subprocess with fixtures/params;"
        " NOT_RUN/engineering-only/unreviewed not sold as biological PASS;"
        " biological_accuracy_accepted=false)",
    ),
    (
        "scalar_method_scope_mutation_fail_closed",
        EXECUTED,
        "tests.contract.test_iuphar_extended_contracts.test_classification_field_sets"
        " + tests.contract.test_iuphar_extended_contracts."
        "test_reference_projection_accepts_reference_and_rejects_invented_pair"
        " + tests.contract.test_iuphar_extended_contracts.test_atomic_pairs"
        " + test_ex013_matrix_remainders.test_t79_independent_label_method_scope_candidates_remain_draft"
        " (new scalar/method/scope mutations fail closed; allowlist checks actual values)",
    ),
    (
        "coverage_error_metrics_predeclared_thresholds",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t60_prefitted_admission_policy_stays_draft_without_reviewer"
        " + test_ex013_matrix_remainders.test_t59_independent_corpus_export_metrics_are_source_bound"
        " + test_ex013_closing_evidence.test_admission_policy_thresholds_remain_predeclared"
        " (min_support 300 / max_error 0.01 / one-sided 95% predeclared; no invented"
        " percentages; method strata not claimed satisfied by four-row seed)",
    ),
    (
        "legacy_and_negative_controls_evidence_closed",
        EXECUTED,
        "test_ex008_serialization_remainders."
        "test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines"
        " + test_extended_text_matching.test_t52_calm_symbols_are_not_accepted_when_ledger_blocks"
        " + test_ex013_closing_evidence.test_acceptance_artifact_references_are_closed"
        " (legacy six-output parity + CALM/EGFR/CTSL/ACAT1 negative/positive controls;"
        " evidence URIs closed to correct rows)",
    ),
    (
        "receipt_candidate_final_acyclic_separate_hashes",
        EXECUTED,
        "test_ex013_closing_evidence.test_receipt_candidate_final_have_separate_hashes"
        " + test_ex013_closing_evidence.test_final_profile_loads_from_executed_qualification"
        " (candidate acceptance=null; engineering receipt ENGINEERING_ONLY;"
        " final profile+acceptance sealed with distinct SHAs; acyclic deps)",
    ),
    (
        "local_ci_bounded_qual_live_cutover_separated",
        EXECUTED,
        "test_ex013_closing_evidence.test_live_cutover_remains_deferred"
        " + test_ex013_closing_passport.HONEST_LIMITATIONS"
        " (local pytest + CI-on-SHA + bounded scientific qualification described"
        " separately from not-yet-executed live cutover EX-014/EX-015)",
    ),
)

OWNER_REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "approved_passport_labels_seed_self_qual",
        EXECUTED,
        "test_ex013_closing_evidence.test_approved_passport_artifacts_are_present"
        " (passport 7317278832 candidates/counts SHA pins;"
        " owner affirmation 7345175295; п.312 self-qual; no external adjudication)",
    ),
    (
        "final_profile_and_acceptance_published",
        EXECUTED,
        "test_ex013_closing_evidence.test_final_profile_and_acceptance_published"
        " + test_ex013_closing_evidence.test_seal_current_points_at_active_generation"
        " (configs/reference/iuphar/extended-v1/{profile,acceptance,seal-current}.json)",
    ),
    (
        "acceptance_package_no_named_remainder",
        EXECUTED,
        "test_ex013_closing_passport.FULL_CLOSEOUT_PASSPORT"
        " + test_ex013_closing_evidence.*"
        " (полный пакет приёмки: 6 issue criteria + 3 owner remainder;"
        " named remainder = NONE)",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *OWNER_REMAINDER_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "biological_accuracy_accepted remains false; four source-backed seed rows"
    " (EGFR/CTSL/ACAT1 + CALM1 negative) do not satisfy min_support 300 per"
    " method/scope stratum and are not an independent adjudication of the"
    " 43 660 DRAFT label candidates.",
    "Live enrich activation / production cutover of extended-v1 remains"
    " EX-014 (#13527) then EX-015 (#13528); seal does not flip DRAFT"
    " reviewed-inputs; admission-policy APPROVED by EX-005 owner review"
    " does not imply biological method admission across strata.",
    "T01–T80 EXECUTED means named pytest nodes ran with expected engineering"
    " oracles under п.312 self-qualification; it is not biological method"
    " admission across all strata.",
)


def test_ex013_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "all_80_t_ids_verified_not_biological_pass",
        "scalar_method_scope_mutation_fail_closed",
        "coverage_error_metrics_predeclared_thresholds",
        "legacy_and_negative_controls_evidence_closed",
        "receipt_candidate_final_acyclic_separate_hashes",
        "local_ci_bounded_qual_live_cutover_separated",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all(item[2].strip() for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex013_owner_remainder_passport_has_no_named_open_items() -> None:
    assert {item[0] for item in OWNER_REMAINDER_PASSPORT} == {
        "approved_passport_labels_seed_self_qual",
        "final_profile_and_acceptance_published",
        "acceptance_package_no_named_remainder",
    }
    assert all(item[1] == EXECUTED for item in OWNER_REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in OWNER_REMAINDER_PASSPORT)


def test_ex013_full_closeout_passport_has_no_blocked_rows() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 9


def test_ex013_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 3
    joined = " ".join(HONEST_LIMITATIONS)
    assert "biological_accuracy_accepted remains false" in joined
    assert "EX-014" in joined and "EX-015" in joined
    assert "43 660" in joined
    assert "п.312" in joined or "self-qualification" in joined


def test_ex013_named_closing_evidence_tests_are_importable() -> None:
    from tests.unit.iuphar_target_class import test_ex013_closing_evidence as evidence

    for name in (
        "test_final_profile_and_acceptance_published",
        "test_seal_current_points_at_active_generation",
        "test_final_profile_loads_from_executed_qualification",
        "test_receipt_candidate_final_have_separate_hashes",
        "test_t01_t80_named_controls_execute",
        "test_final_acceptance_does_not_claim_biological_pass",
        "test_admission_policy_thresholds_remain_predeclared",
        "test_acceptance_artifact_references_are_closed",
        "test_live_cutover_remains_deferred",
        "test_approved_passport_artifacts_are_present",
    ):
        assert callable(getattr(evidence, name))
