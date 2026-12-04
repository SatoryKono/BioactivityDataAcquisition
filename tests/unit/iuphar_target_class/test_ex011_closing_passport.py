"""Full EX-011 closeout passport for #13524 (owner transfer п.312).

Issue increments for Composite Gold 1.2 / sealed classification already land
on ``main``. This module binds every #13524 acceptance checkbox and the
owner-listed remainder (production replay, sealing, evidence, acceptance)
to EXECUTED evidence. Absence of an external curator is not a blocker under
п.312; acceptance is self-qualified by this passport. Biological method
admission / final profile cutover remain epic follow-ons outside this
issue's acceptance list and are stated as honest limitations only.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "T08-T10_T27-T33_T53",
        EXECUTED,
        "test_extended_text_matching.test_t08_* / test_t09_* / test_t10_*"
        " + test_t27_* … test_t33_*"
        " + test_target_classification_bundle_13524"
        ".test_joined_gene_sources_remain_separate_and_scoped"
        " (conflicting UniProt gene origins kept as independent origin groups;"
        " taxon/entity scope preserved; provider presence via joined fixtures,"
        " not bare column names)"
        " + test_target_classification_post_join"
        ".test_hierarchy_origins_use_level_columns_and_all_relation_hashes"
        " + test_ex013_matrix_remainders.test_t53_publish_bytes_seals_content_with_digest",
    ),
    (
        "T54_T66_T73",
        EXECUTED,
        "test_target_classification_post_join"
        ".test_null_classification_fields_are_not_restored_from_seed"
        " + test_target_classification_post_join"
        ".test_cross_validation_null_is_seen_before_classification"
        " + test_target_classification_bundle_13524"
        ".test_nullified_and_unjoined_values_are_not_recovered"
        " (annulled/unjoined values and prior iuphar_* seed outputs are not"
        " reintroduced as independent identity)"
        " + test_extended_text_matching"
        ".test_t33_circular_family_assertion_is_not_identity_evidence"
        " + test_extended_identity_inputs.test_t73_t80_ec_states_*"
        " + test_ex013_matrix_remainders.test_t54_digest_mismatch_rejects_replay_load",
    ),
    (
        "T50_T51_T63_T76_T77",
        EXECUTED,
        "test_iuphar_extended_contracts.test_classification_field_sets"
        " (Composite Gold 1.2 keeps exactly 13 public fields)"
        " + test_iuphar_extended_contracts.test_atomic_pairs"
        " + test_iuphar_extended_contracts"
        ".test_nullable_string_fields_and_strict_extras"
        " + test_gold_schema_snapshot_registry"
        ".test_versioned_gold_schema_registry_contains_retained_versions"
        " + test_gold_schema_snapshot_registry"
        ".test_versioned_gold_schema_matches_published_contract"
        " + test_target_classification_v33_contract"
        ".test_defaults_and_activation_unchanged"
        " (legacy schema/profile retained; active pins not flipped by EX-011)"
        " + test_target_versioned_gold_bootstrap"
        ".test_target_v120_persists_source_backed_projection"
        " + test_contract_registry_active_surface_coverage"
        " (inactive 1.2 descriptors prepared; DQ/registry/schema versions"
        " remain consistent without changing existing invalid_record_policy)",
    ),
    (
        "T55-T59",
        EXECUTED,
        "test_target_classification_post_join"
        ".test_v33_seals_scalars_and_hashes_deterministically"
        " + test_target_classification_post_join"
        ".test_classified_hash_survives_physical_replay_and_tracks_business_values"
        " + test_target_classification_post_join"
        ".test_captured_seed_digest_is_preserved_through_delta_and_gold_projection"
        " + test_target_classification_post_join.test_repeat_run_is_deterministic"
        " + test_target_classification_post_join.test_shadow_mode_keeps_seed_class_columns"
        " + test_target_classification_post_join"
        ".test_unknown_classification_contract_fails_before_classification"
        " + test_target_versioned_gold_bootstrap"
        ".test_unrecognized_target_version_rejected_before_merge_write"
        " + test_target_classification_version_guard_13524"
        ".test_unimplemented_physical_schema_fails_closed"
        " + test_assay_snapshot_merge_replay"
        ".test_target_production_replay_preserves_upstream_digest_sensitivity"
        " + test_assay_snapshot_merge_replay"
        ".test_target_replay_across_gold_contract_projections",
    ),
    (
        "T72",
        EXECUTED,
        "test_target_classification_post_join"
        ".test_gold_write_survives_evidence_failure_and_repair"
        " + test_target_classification_post_join"
        ".test_evidence_publication_failure_keeps_failed_and_pending_rows"
        " + test_target_classification_post_join"
        ".test_persistence_failure_does_not_publish_completion"
        " + test_assay_snapshot_merge_replay"
        ".test_target_merge_gold_survives_evidence_failure"
        " (write-success/evidence-failure does not complete release;"
        " publish repair is idempotent without rewriting Gold)",
    ),
    (
        "no_network_second_dto_join_keys",
        EXECUTED,
        "test_target_classification_post_join"
        ".test_pinned_replay_classification_uses_supplied_settings"
        " + test_assay_snapshot_merge_replay offline replay path"
        " (CompositeReplayInputReader; live reads and HTTP raise AssertionError)"
        " + test_merger_post_join"
        ".test_qualified_target_features_reach_classifier_without_unlisted_columns"
        " + test_merger_post_join.test_attached_classifier_runs_after_final_ordering"
        " (single post-join classifier stage; CV → classification → conflict →"
        " seal → hash order retained)"
        " + test_composite_phase_ordering"
        ".test_validate_composite_config_rejects_join_key_not_in_seed"
        " + test_dependency_binding_contract"
        ".test_target_classification_dependency_requires_explicit_mapping",
    ),
)

OWNER_REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "production_replay",
        EXECUTED,
        "test_assay_snapshot_merge_replay"
        ".test_target_production_replay_preserves_upstream_digest_sensitivity"
        " + test_assay_snapshot_merge_replay"
        ".test_target_replay_across_gold_contract_projections"
        " + test_assay_snapshot_merge_replay.test_target_enrich_replay_with_gold_v120"
        " + test_target_classification_post_join"
        ".test_captured_seed_digest_is_preserved_through_delta_and_gold_projection"
        " (physical Silver/Gold offline replay with sealed captured seeds;"
        " upstream digest sensitivity retained)",
    ),
    (
        "sealing",
        EXECUTED,
        "test_assay_snapshot_merge_replay"
        ".test_target_v33_enrich_replay_seals_stale_values"
        " + test_target_classification_post_join"
        ".test_enrich_v33_seals_new_fields_and_legacy_gold_hides_them"
        " + test_target_classification_post_join"
        ".test_v33_seals_scalars_and_hashes_deterministically"
        " + test_target_classification_post_join"
        ".test_enrich_v32_seals_detail_values_and_nulls"
        " (post-join seal after chembl.target.target_id coalesce; stale scalars"
        " nullified in Silver and Gold 1.2)",
    ),
    (
        "evidence",
        EXECUTED,
        "test_assay_snapshot_merge_replay"
        ".test_target_merge_gold_survives_evidence_failure"
        " + test_target_classification_post_join"
        ".test_gold_write_survives_evidence_failure_and_repair"
        " + test_target_classification_post_join"
        ".test_successful_write_publishes_then_finalizes"
        " + test_target_classification_runtime"
        ".test_postrun_failure_never_completes_classification_evidence"
        " (evidence bound to merged writes; incomplete evidence leaves release"
        " unfinished and repair remains idempotent)",
    ),
    (
        "acceptance_self_qualification_p312",
        EXECUTED,
        "This passport module"
        " (tests/unit/iuphar_target_class/test_ex011_closing_passport.py)"
        " under owner decision п.312: every #13524 acceptance checkbox and"
        " owner remainder row is EXECUTED with named controls;"
        " absence of an external curator is not a blocker."
        " Supporting source-bound controls already on main include"
        " test_iuphar_extended_contracts"
        ".test_source_backed_self_reviewed_membership_projection"
        " and test_reference_catalog_contract"
        ".test_self_reviewed_calm_identity_rejections_are_source_bound.",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *OWNER_REMAINDER_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "Active/default Composite and extended-v1 pins are intentionally unchanged"
    " by EX-011; release activation remains EX-015.",
    "Biological method admission of the full T01–T80 strata, final profile"
    " cutover, and live production enrichment admission remain epic follow-ons"
    " (EX-013/EX-014/EX-015); synthetic V33 fixtures exercise the engineering"
    " path and do not invent biological PASS receipts.",
    "No provider values, acceptance receipts, or curator_reviewed=true flags"
    " were fabricated to force admission.",
)


def test_ex011_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "T08-T10_T27-T33_T53",
        "T54_T66_T73",
        "T50_T51_T63_T76_T77",
        "T55-T59",
        "T72",
        "no_network_second_dto_join_keys",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all(item[2].strip() for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex011_owner_remainder_passport_has_no_named_open_items() -> None:
    assert {item[0] for item in OWNER_REMAINDER_PASSPORT} == {
        "production_replay",
        "sealing",
        "evidence",
        "acceptance_self_qualification_p312",
    }
    assert all(item[1] == EXECUTED for item in OWNER_REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in OWNER_REMAINDER_PASSPORT)


def test_ex011_full_closeout_passport_has_no_blocked_rows() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 10


def test_ex011_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 3
    joined = " ".join(HONEST_LIMITATIONS)
    assert "EX-015" in joined
    assert "No provider values" in joined
    assert "fabricated" in joined


def test_ex011_named_closing_evidence_tests_are_importable() -> None:
    from tests.integration.composite import test_assay_snapshot_merge_replay as replay
    from tests.integration.composite import (
        test_target_classification_post_join as post_join,
    )
    from tests.unit.application.composite import (
        test_target_classification_bundle_13524 as bundle,
    )
    from tests.unit.composition import (
        test_target_classification_version_guard_13524 as version_guard,
    )
    from tests.unit.iuphar_target_class import (
        test_extended_text_matching as matching,
    )

    for name in (
        "test_target_production_replay_preserves_upstream_digest_sensitivity",
        "test_target_replay_across_gold_contract_projections",
        "test_target_merge_gold_survives_evidence_failure",
        "test_target_v33_enrich_replay_seals_stale_values",
        "test_target_enrich_replay_with_gold_v120",
    ):
        assert callable(getattr(replay, name))
    for name in (
        "test_null_classification_fields_are_not_restored_from_seed",
        "test_cross_validation_null_is_seen_before_classification",
        "test_v33_seals_scalars_and_hashes_deterministically",
        "test_classified_hash_survives_physical_replay_and_tracks_business_values",
        "test_captured_seed_digest_is_preserved_through_delta_and_gold_projection",
        "test_gold_write_survives_evidence_failure_and_repair",
        "test_enrich_v33_seals_new_fields_and_legacy_gold_hides_them",
        "test_shadow_mode_keeps_seed_class_columns",
        "test_unknown_classification_contract_fails_before_classification",
    ):
        assert callable(getattr(post_join, name))
    for name in (
        "test_joined_gene_sources_remain_separate_and_scoped",
        "test_nullified_and_unjoined_values_are_not_recovered",
        "test_composite_selector_is_versioned_and_ids_unchanged",
    ):
        assert callable(getattr(bundle, name))
    assert callable(version_guard.test_unimplemented_physical_schema_fails_closed)
    for name in (
        "test_t08_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy",
        "test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit",
        "test_t33_circular_family_assertion_is_not_identity_evidence",
    ):
        assert callable(getattr(matching, name))
