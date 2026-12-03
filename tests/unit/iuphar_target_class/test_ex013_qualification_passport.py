"""EX-013 engineering passport for named T01–T80 bindings (#13526).

``EXECUTED`` here means a concrete pytest node exists and is importable on this
branch. It is **not** biological PASS, method admission, or authorization to
emit a final profile / acceptance receipt.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
# (criterion_id, disposition, evidence)

EXECUTED = "EXECUTED"

FULL_MATRIX_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "T01",
        EXECUTED,
        "test_extended_text_matching.test_t01_scoped_candidate_channels_fail_closed_without_extended",
    ),
    (
        "T02",
        EXECUTED,
        "test_extended_text_matching.test_t02_namespaces_are_not_interchangeable",
    ),
    (
        "T03",
        EXECUTED,
        "test_extended_text_matching.test_t03_hgnc_symbol_requires_human_taxon",
    ),
    (
        "T04",
        EXECUTED,
        "test_extended_text_matching.test_t04_extended_primary_uniprot_accessions_are_independent_channels",
    ),
    (
        "T05",
        EXECUTED,
        "test_extended_text_matching.test_t05_extended_gene_id_conflict_is_not_hidden_by_explicit_target",
    ),
    (
        "T06",
        EXECUTED,
        "test_extended_text_matching.test_t06_legacy_hgnc_names_fail_closed_even_with_explicit_target",
    ),
    (
        "T07",
        EXECUTED,
        "test_extended_text_matching.test_t07_extended_conflicting_uniprot_is_not_hidden_by_species_filter",
    ),
    (
        "T08",
        EXECUTED,
        "test_extended_text_matching.test_t08_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy",
    ),
    (
        "T09",
        EXECUTED,
        "test_extended_text_matching.test_t09_extended_hgnc_name_unify_approved_and_hgnc_name_fields",
    ),
    (
        "T10",
        EXECUTED,
        "test_extended_text_matching.test_t10_stable_intersection_and_permutation_are_deterministic",
    ),
    (
        "T11",
        EXECUTED,
        "test_extended_text_matching.test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez",
    ),
    (
        "T12",
        EXECUTED,
        "test_extended_text_matching.test_t12_ensembl_version_is_stripped_before_match_key",
    ),
    (
        "T13",
        EXECUTED,
        "test_extended_text_matching.test_t13_uniprot_isoform_does_not_silently_equal_base_accession",
    ),
    (
        "T14",
        EXECUTED,
        "test_extended_text_matching.test_t14_alias_multiplicity_within_one_target_is_or",
    ),
    (
        "T15",
        EXECUTED,
        "test_extended_text_matching.test_t15_independent_required_channels_remain_and",
    ),
    (
        "T16",
        EXECUTED,
        "test_extended_text_matching.test_t16_component_scope_does_not_promote_complex_identity",
    ),
    (
        "T17",
        EXECUTED,
        "test_extended_text_matching.test_t17_alternative_accessions_of_one_target_are_or",
    ),
    (
        "T18",
        EXECUTED,
        "test_extended_text_matching.test_t18_component_ids_do_not_identify_the_complex",
    ),
    (
        "T19",
        EXECUTED,
        "test_extended_text_matching.test_t19_disjoint_stable_sets_are_identity_conflict",
    ),
    (
        "T20",
        EXECUTED,
        "test_extended_text_matching.test_t20_empty_index_hit_is_not_identity_conflict",
    ),
    (
        "T21",
        EXECUTED,
        "test_extended_text_matching.test_t21_gene_only_matches_without_second_identifier",
    ),
    (
        "T22",
        EXECUTED,
        "test_extended_text_matching.test_t22_valid_ec_does_not_block_gene_only",
    ),
    (
        "T23",
        EXECUTED,
        "test_extended_text_matching.test_t23_synonym_only_accepted_when_ec_absent_and_no_other_option",
    ),
    (
        "T24",
        EXECUTED,
        "test_extended_text_matching.test_t24_synonym_blocked_when_use_synonyms_false_valid_ec",
    ),
    (
        "T25",
        EXECUTED,
        "test_extended_text_matching.test_t25_exact_name_alone_is_admissible_text_match",
    ),
    (
        "T26",
        EXECUTED,
        "test_extended_text_matching.test_t26_unavailable_ec_is_not_absent_for_synonym_gate",
    ),
    (
        "T27",
        EXECUTED,
        "test_extended_text_matching.test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit",
    ),
    (
        "T28",
        EXECUTED,
        "test_extended_text_matching.test_t28_independent_text_conflict_is_not_hidden_by_channel_order",
    ),
    (
        "T29",
        EXECUTED,
        "test_extended_text_matching.test_t29_strong_set_is_not_replaced_by_foreign_text_candidate",
    ),
    (
        "T30",
        EXECUTED,
        "test_extended_text_matching.test_t30_unresolved_exclusion_blocks_unique_match",
    ),
    (
        "T31",
        EXECUTED,
        "test_extended_text_matching.test_t31_rejected_with_proof_alternative_does_not_block",
    ),
    (
        "T32",
        EXECUTED,
        "test_extended_text_matching.test_t32_text_narrows_strong_multi_set_without_first_hit",
    ),
    (
        "T33",
        EXECUTED,
        "test_extended_text_matching.test_t33_circular_family_assertion_is_not_identity_evidence",
    ),
    (
        "T34",
        EXECUTED,
        "test_extended_text_matching.test_t34_duplicate_same_origin_value_is_one_evidence_unit",
    ),
    (
        "T35",
        EXECUTED,
        "test_extended_text_matching.test_t35_escaped_delimiter_does_not_split_into_false_ids",
    ),
    (
        "T36",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t36_source_backed_membership_projects_family_id",
    ),
    (
        "T37",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t37_incomparable_memberships_yield_no_family_consensus",
    ),
    (
        "T38",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t38_cyclic_family_graph_fails_closed",
    ),
    (
        "T39",
        EXECUTED,
        "tests.contract.test_iuphar_extended_contracts.test_partial_annotation_requires_a_matched_target"
        " + tests.contract.test_iuphar_extended_contracts."
        "test_reference_projection_accepts_reference_and_rejects_invented_pair",
    ),
    (
        "T40",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t40_hyphenated_synthetic_family_keys_remain_source_distinct",
    ),
    (
        "T41",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t41_kinases_homonym_keeps_distinct_family_ids",
    ),
    (
        "T42",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t42_type_pair_is_target_specific_for_shared_index",
    ),
    (
        "T43",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t43_family_membership_does_not_override_target_type",
    ),
    (
        "T44",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t44_egfr_source_padded_family_needs_explicit_unpadded_path",
    ),
    (
        "T45",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t45_transitive_membership_prefers_child_family",
    ),
    (
        "T46",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t46_shared_ancestor_does_not_resolve_sibling_families",
    ),
    (
        "T47",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t47_target2435_family0104_type_mismatch_is_observable",
    ),
    (
        "T48",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t48_type_index_3_02_examples_are_retained_per_type",
    ),
    (
        "T49",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t49_type_name_and_type_index_are_retained_from_source",
    ),
    (
        "T50",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t50_egfr_source_identity_fields_remain_stable",
    ),
    (
        "T51",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t51_calm_2351_source_observations_stay_unreviewed",
    ),
    (
        "T52",
        EXECUTED,
        "test_extended_text_matching.test_t52_calm_symbols_are_not_accepted_when_ledger_blocks",
    ),
    (
        "T53",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t53_publish_bytes_seals_content_with_digest",
    ),
    (
        "T54",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t54_digest_mismatch_rejects_replay_load",
    ),
    (
        "T55",
        EXECUTED,
        "test_ex008_serialization_remainders.test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity",
    ),
    (
        "T56",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t56_quarantine_path_escape_and_overwrite_are_rejected",
    ),
    (
        "T57",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t57_failure_keeps_recovery_required_before_final_digest",
    ),
    (
        "T58",
        EXECUTED,
        "tests.contract.test_gold_schema_snapshot_registry.test_gold_schema_entity_matches_snapshot",
    ),
    (
        "T59",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t59_independent_corpus_export_metrics_are_source_bound",
    ),
    (
        "T60",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t60_prefitted_admission_policy_stays_draft_without_reviewer",
    ),
    (
        "T61",
        EXECUTED,
        "test_extended_text_matching.test_t61_incomplete_coverage_is_source_unavailable_not_not_found",
    ),
    (
        "T62",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t62_indexed_and_exhaustive_text_resolution_are_identical",
    ),
    (
        "T63",
        EXECUTED,
        "tests.contract.test_iuphar_extended_contracts.test_classification_field_sets",
    ),
    (
        "T64",
        EXECUTED,
        "test_ex008_serialization_remainders.test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines",
    ),
    (
        "T65",
        EXECUTED,
        "test_ex008_serialization_remainders.test_t65_runtime_silver_csv_arrow_to_classify_render_preserves_extended_ids",
    ),
    (
        "T66",
        EXECUTED,
        "test_extended_identity_inputs.test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors",
    ),
    (
        "T67",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t67_draft_policy_and_candidate_contract_reject_approved_promotion",
    ),
    (
        "T68",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t68_live_production_load_of_isolated_candidate_fails_closed",
    ),
    (
        "T69",
        EXECUTED,
        "tests.unit.composition.test_target_classification_runtime.test_stale_reference_pin_rejected_before_writes",
    ),
    (
        "T70",
        EXECUTED,
        "test_ex008_serialization_remainders.test_t70_publication_collision_and_digest_mismatch_fail_closed",
    ),
    (
        "T71",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t71_closed_gold_history_rejects_invented_v33_provenance",
    ),
    (
        "T72",
        EXECUTED,
        "tests.unit.infrastructure.adapters.iuphar.test_classification_evidence_boundaries"
        ".test_data_success_evidence_failure_keeps_recovery_required_across_restart",
    ),
    (
        "T73",
        EXECUTED,
        "test_extended_identity_inputs.test_t73_t80_ec_states_and_gene_name_without_second_id",
    ),
    (
        "T74",
        EXECUTED,
        "test_extended_text_matching.test_t74_strong_match_keeps_identity_with_symbol_conflict",
    ),
    (
        "T75",
        EXECUTED,
        "test_extended_text_matching.test_t75_rejected_and_unresolved_alternatives_are_distinguished",
    ),
    (
        "T76",
        EXECUTED,
        "tests.contract.test_gold_schema_snapshot_registry.test_versioned_gold_schema_registry_contains_retained_versions",
    ),
    (
        "T77",
        EXECUTED,
        "tests.contract.test_iuphar_extended_contracts.test_classification_field_sets",
    ),
    (
        "T78",
        EXECUTED,
        "tests.contract.test_iuphar_extended_contracts.test_partial_annotation_requires_a_matched_target"
        " + tests.contract.test_iuphar_extended_contracts."
        "test_reference_projection_accepts_reference_and_rejects_invented_pair",
    ),
    (
        "T79",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t79_independent_label_method_scope_candidates_remain_draft",
    ),
    (
        "T80",
        EXECUTED,
        "test_extended_text_matching.test_t80_gene_only_does_not_require_second_id_or_manual_review_flag",
    ),
)

MATRIX_IDS: Final[frozenset[str]] = frozenset(f"T{index:02d}" for index in range(1, 81))

REMAINDER_GAP_IDS: Final[frozenset[str]] = frozenset(
    {
        "T36",
        "T37",
        "T38",
        "T40",
        "T41",
        "T42",
        "T43",
        "T44",
        "T45",
        "T46",
        "T47",
        "T48",
        "T49",
        "T50",
        "T51",
        "T53",
        "T54",
        "T56",
        "T57",
        "T59",
        "T60",
        "T62",
        "T67",
        "T68",
        "T71",
        "T79",
    }
)


def _passport_callable_refs(evidence: str) -> tuple[str, ...]:
    """Split compound passport evidence into individually resolvable refs."""
    parts = [part.strip() for part in evidence.split(" + ")]
    return tuple(part for part in parts if part)


def _resolve_passport_callable(reference: str) -> object:
    module_name, _, attribute = reference.rpartition(".")
    assert module_name and attribute, reference
    if module_name.startswith("tests."):
        module = __import__(module_name, fromlist=[attribute])
    else:
        package = "tests.unit.iuphar_target_class"
        module = __import__(f"{package}.{module_name}", fromlist=[attribute])
    target = getattr(module, attribute)
    assert callable(target), reference
    return target


def test_ex013_full_matrix_passport_covers_t01_t80_all_executed() -> None:
    ids = {item[0] for item in FULL_MATRIX_PASSPORT}
    assert ids == MATRIX_IDS
    assert len(FULL_MATRIX_PASSPORT) == 80
    assert all(item[1] == EXECUTED for item in FULL_MATRIX_PASSPORT)
    assert all(item[2].strip() for item in FULL_MATRIX_PASSPORT)
    for criterion, disposition, evidence in FULL_MATRIX_PASSPORT:
        assert disposition == EXECUTED
        refs = _passport_callable_refs(evidence)
        assert refs, criterion
        if criterion in {"T39", "T78"}:
            assert len(refs) == 2, criterion
        for reference in refs:
            _resolve_passport_callable(reference)


def test_ex013_passport_does_not_claim_biological_pass_receipt() -> None:
    blob = " ".join(evidence for _cid, _disp, evidence in FULL_MATRIX_PASSPORT)
    assert "biological PASS" not in blob
    assert "acceptance receipt" not in blob.lower()
    # Read this module's docstring in-process; do not self-import (SCC ratchet).
    doc = __doc__ or ""
    assert "biological PASS" in doc
    assert "not" in doc.lower()


def test_ex013_remainder_gap_bindings_are_importable() -> None:
    from tests.unit.iuphar_target_class import (
        test_ex013_matrix_remainders as remainders,
    )

    for criterion, disposition, evidence in FULL_MATRIX_PASSPORT:
        if criterion not in REMAINDER_GAP_IDS:
            continue
        assert disposition == EXECUTED
        name = evidence.rsplit(".", 1)[-1]
        assert name.startswith("test_t")
        assert callable(getattr(remainders, name))


def test_ex013_named_sample_bindings_from_prior_slices_are_importable() -> None:
    from tests.unit.iuphar_target_class import test_extended_text_matching as matching
    from tests.unit.iuphar_target_class import (
        test_ex008_serialization_remainders as ex008,
    )

    for name in (
        "test_t01_scoped_candidate_channels_fail_closed_without_extended",
        "test_t52_calm_symbols_are_not_accepted_when_ledger_blocks",
        "test_t61_incomplete_coverage_is_source_unavailable_not_not_found",
        "test_t80_gene_only_does_not_require_second_id_or_manual_review_flag",
    ):
        assert callable(getattr(matching, name))
    for name in (
        "test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity",
        "test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines",
        "test_t70_publication_collision_and_digest_mismatch_fail_closed",
    ):
        assert callable(getattr(ex008, name))
