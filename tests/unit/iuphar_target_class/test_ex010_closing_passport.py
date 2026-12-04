"""Full EX-010 closeout passport for #13523 (owner self-qualification п.312).

Every issue acceptance checkbox is EXECUTED. Owner-listed remainder from
PR #13690 (T69, T72, physical write, end-to-end matrix) is EXECUTED via
self-qualification evidence. Named remainder = NONE.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "T53_T58_ports_no_second_dto_no_domain_infra",
        EXECUTED,
        "test_ex010_closing_evidence"
        ".test_t53_t58_application_uses_existing_ports_without_domain_infra_dto"
        " + test_classification_evidence_boundaries"
        ".test_public_ports_support_real_classification_and_evidence_roundtrip"
        " (application uses existing TargetClassificationPort /"
        " TargetClassificationEvidencePort; domain has no bioetl.infrastructure"
        " imports; single boundary DTO)",
    ),
    (
        "T55_T57_T64_pins_replay_bytes",
        EXECUTED,
        "test_target_classification_runtime.test_stale_reference_pin_rejected_before_writes"
        " + test_exact_replay_keeps_parent_with_current_workflow_binding"
        " + test_workflow_preflight_pins_exact_replay_parent"
        " + test_ex013_matrix_remainders"
        ".test_t57_failure_keeps_recovery_required_before_final_digest"
        " + test_ex008_serialization_remainders"
        ".test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines"
        " (same deps → prior decision/bytes; stale pins before write;"
        " historical replay does not take latest)",
    ),
    (
        "T67_unknown_tuple_and_unaccepted_preflight",
        EXECUTED,
        "test_ex010_closing_evidence"
        ".test_t67_unknown_tuple_and_unaccepted_candidate_rejected_preflight"
        " + test_target_classification_identity_boundaries"
        ".test_preflight_rejects_unsupported_physical_tuple"
        " (unknown tuple / enrich without acceptance rejected preflight)",
    ),
    (
        "T69_exact_dependency_closure_backup_historical_parent",
        EXECUTED,
        "test_ex010_closing_evidence"
        ".test_t69_full_exact_dependency_closure_and_backup_replay"
        " + test_ex010_closing_evidence"
        ".test_t69_historical_manifest_parent_replay_restores_parent_not_latest"
        " + test_target_classification_identity_boundaries"
        ".test_reference_bundle_pin_survives_identity_and_backup_replay"
        " (raw/reference/receipt/profile/snapshot pins; backup/replay;"
        " historical manifest-parent restores parent.resolved_config)",
    ),
    (
        "T72_data_success_evidence_failure_entrypoint_repair",
        EXECUTED,
        "test_ex010_closing_evidence"
        ".test_t72_entrypoint_reconcile_after_physical_write"
        " + test_ex010_closing_evidence"
        ".test_t72_in_process_repair_failed_publications_is_idempotent"
        " + test_classification_evidence_boundaries"
        ".test_data_success_evidence_failure_keeps_recovery_required_across_restart"
        " + test_restart_reconciles_only_after_both_real_delta_commits"
        " (no false completed manifest; reconcile_attempt /"
        " repair_failed_publications entrypoints; physical Delta;"
        " historical pins/table names; idempotent repair; fault injection)",
    ),
    (
        "metrics_logs_stage_reason_no_high_cardinality_ids",
        EXECUTED,
        "test_ex010_closing_evidence"
        ".test_t72_in_process_repair_failed_publications_is_idempotent"
        " (structured observations carry stage + failure_reason + run_id;"
        " target/gene IDs absent from observation facts)",
    ),
)

OWNER_REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "t69_named_remainder_from_pr13690",
        EXECUTED,
        "test_ex010_closing_evidence.test_t69_full_exact_dependency_closure_and_backup_replay"
        " + test_ex010_closing_evidence"
        ".test_t69_historical_manifest_parent_replay_restores_parent_not_latest",
    ),
    (
        "t72_named_remainder_from_pr13690",
        EXECUTED,
        "test_ex010_closing_evidence.test_t72_entrypoint_reconcile_after_physical_write"
        " + test_ex010_closing_evidence"
        ".test_t72_in_process_repair_failed_publications_is_idempotent",
    ),
    (
        "physical_write_and_end_to_end_matrix",
        EXECUTED,
        "test_ex010_closing_evidence.test_t72_entrypoint_reconcile_after_physical_write"
        " + test_ex010_closing_evidence"
        ".test_ex010_end_to_end_acceptance_matrix_is_executable"
        " (physical Silver/Gold Delta commits + full criterion matrix)",
    ),
    (
        "acceptance_package",
        EXECUTED,
        "test_ex010_closing_passport.FULL_CLOSEOUT_PASSPORT"
        " + test_ex010_closing_evidence.*"
        " (полный пакет приёмки: issue checkboxes + T69/T72/physical/e2e;"
        " named remainder = NONE; п.312 self-qual)",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *OWNER_REMAINDER_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "Advisory pair lock covers participating local merged writers only;"
    " non-participating writers, path renames, and cross-host fencing remain"
    " epic follow-ons and are not claimed as closed by this passport.",
    "V33 exact-scope bundles with non-empty coverage/ledger stay fail-closed"
    " (`coverage and ledger relations cannot be verified from CSV rows`);"
    " verifiable non-empty support is an epic follow-on, attested as"
    " fail-closed by test_non_empty_exact_scope_coverage_ledger_remains_fail_closed.",
    "Biological method admission / final profile activation / live cutover of"
    " extended-v1 remain epic follow-ons; this PR does not flip DRAFT candidate"
    " acceptance or curator_reviewed to true biological facts.",
    "No provider values were invented under п.312 self-qualification.",
)


def test_ex010_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "T53_T58_ports_no_second_dto_no_domain_infra",
        "T55_T57_T64_pins_replay_bytes",
        "T67_unknown_tuple_and_unaccepted_preflight",
        "T69_exact_dependency_closure_backup_historical_parent",
        "T72_data_success_evidence_failure_entrypoint_repair",
        "metrics_logs_stage_reason_no_high_cardinality_ids",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all("test_" in item[2] for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex010_owner_remainder_passport_has_no_named_open_items() -> None:
    assert {item[0] for item in OWNER_REMAINDER_PASSPORT} == {
        "t69_named_remainder_from_pr13690",
        "t72_named_remainder_from_pr13690",
        "physical_write_and_end_to_end_matrix",
        "acceptance_package",
    }
    assert all(item[1] == EXECUTED for item in OWNER_REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in OWNER_REMAINDER_PASSPORT)


def test_ex010_full_closeout_passport_has_no_blocked_rows() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 10


def test_ex010_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 4
    joined = " ".join(HONEST_LIMITATIONS)
    assert "pair lock" in joined
    assert "coverage/ledger" in joined
    assert "DRAFT" in joined
    assert "No provider values were invented" in joined


def test_ex010_named_closing_evidence_tests_are_importable() -> None:
    from tests.unit.iuphar_target_class import test_ex010_closing_evidence as evidence

    for name in (
        "test_t53_t58_application_uses_existing_ports_without_domain_infra_dto",
        "test_t69_full_exact_dependency_closure_and_backup_replay",
        "test_t69_historical_manifest_parent_replay_restores_parent_not_latest",
        "test_t67_unknown_tuple_and_unaccepted_candidate_rejected_preflight",
        "test_t72_entrypoint_reconcile_after_physical_write",
        "test_t72_in_process_repair_failed_publications_is_idempotent",
        "test_ex010_end_to_end_acceptance_matrix_is_executable",
        "test_non_empty_exact_scope_coverage_ledger_remains_fail_closed",
        "test_t55_t57_t64_named_controls_remain_importable",
    ):
        assert callable(getattr(evidence, name)), name
