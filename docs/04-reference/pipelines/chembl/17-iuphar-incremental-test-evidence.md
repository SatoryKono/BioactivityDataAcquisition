# IUPHAR extended: incremental T01–T80 test evidence

This is an engineering evidence index for #13518, not the original test
matrix. The source definitions and independent biological acceptance for the
entire T01–T80 matrix are **NOT_PROVEN** here. A named unit test demonstrates
only the assertions in that test against its fixtures; its name does not prove
that the original criterion, production profile, or biological accuracy is
accepted. No issue status or historical `EXECUTED` label is treated as a
current test run.

The repository's EX-006 passport is
`tests/unit/iuphar_target_class/test_ex006_remainder_passport.py`; its
dispositions describe that increment's scope, not the full acceptance matrix.
The baseline and release boundaries are described in
`docs/04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md`.

## Direct named matcher evidence

Each entry below is a pytest node formed by appending `::` and the listed name
to `tests/unit/iuphar_target_class/test_extended_text_matching.py`. The IDs
are those in the test names and EX-006 passport, not an independently verified
mapping to the original acceptance text.

| ID | Test name |
| --- | --- |
| T01 | `test_t01_scoped_candidate_channels_fail_closed_without_extended` |
| T02 | `test_t02_namespaces_are_not_interchangeable` |
| T03 | `test_t03_hgnc_symbol_requires_human_taxon` |
| T04 | `test_t04_extended_primary_uniprot_accessions_are_independent_channels` |
| T05 | `test_t05_extended_gene_id_conflict_is_not_hidden_by_explicit_target` |
| T06 | `test_t06_legacy_hgnc_names_fail_closed_even_with_explicit_target` |
| T07 | `test_t07_extended_conflicting_uniprot_is_not_hidden_by_species_filter` |
| T08 | `test_t08_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy` |
| T09 | `test_t09_extended_hgnc_name_unify_approved_and_hgnc_name_fields` |
| T10 | `test_t10_stable_intersection_and_permutation_are_deterministic` |
| T11 | `test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez` |
| T12 | `test_t12_ensembl_version_is_stripped_before_match_key` |
| T13 | `test_t13_uniprot_isoform_does_not_silently_equal_base_accession` |
| T14 | `test_t14_alias_multiplicity_within_one_target_is_or` |
| T15 | `test_t15_independent_required_channels_remain_and` |
| T16 | `test_t16_component_scope_does_not_promote_complex_identity` |
| T17 | `test_t17_alternative_accessions_of_one_target_are_or` |
| T18 | `test_t18_component_ids_do_not_identify_the_complex` |
| T19 | `test_t19_disjoint_stable_sets_are_identity_conflict` |
| T20 | `test_t20_empty_index_hit_is_not_identity_conflict` |
| T21 | `test_t21_gene_only_matches_without_second_identifier` |
| T22 | `test_t22_valid_ec_does_not_block_gene_only` |
| T23 | `test_t23_synonym_only_accepted_when_ec_absent_and_no_other_option` |
| T24 | `test_t24_synonym_blocked_when_use_synonyms_false_valid_ec` |
| T25 | `test_t25_exact_name_alone_is_admissible_text_match` |
| T26 | `test_t26_unavailable_ec_is_not_absent_for_synonym_gate` |
| T27 | `test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit` |
| T28 | `test_t28_independent_text_conflict_is_not_hidden_by_channel_order` |
| T29 | `test_t29_strong_set_is_not_replaced_by_foreign_text_candidate` |
| T30 | `test_t30_unresolved_exclusion_blocks_unique_match` |
| T31 | `test_t31_rejected_with_proof_alternative_does_not_block` |
| T32 | `test_t32_text_narrows_strong_multi_set_without_first_hit` |
| T33 | `test_t33_circular_family_assertion_is_not_identity_evidence` |
| T34 | `test_t34_duplicate_same_origin_value_is_one_evidence_unit` |
| T35 | `test_t35_escaped_delimiter_does_not_split_into_false_ids` |
| T52 | `test_t52_calm_symbols_are_not_accepted_when_ledger_blocks` |
| T61 | `test_t61_incomplete_coverage_is_source_unavailable_not_not_found` |
| T74 | `test_t74_strong_match_keeps_identity_with_symbol_conflict` |
| T75 | `test_t75_rejected_and_unresolved_alternatives_are_distinguished` |
| T80 | `test_t80_gene_only_does_not_require_second_id_or_manual_review_flag` |

## Other direct engineering evidence

These node IDs are additional evidence of the named behavior, not proof that
the corresponding complete original criterion is satisfied:

| ID | Pytest node |
| --- | --- |
| T11 | `tests/unit/iuphar_target_class/test_extended_identity_inputs.py::test_t11_mixed_namespace_in_entrez_is_diagnosed_without_cross_index` |
| T27, T34, T35 | `tests/unit/iuphar_target_class/test_extended_identity_inputs.py::test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters` |
| T55 | `tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py::test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity` |
| T64 | `tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py::test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines` |
| T64, T66 | `tests/unit/iuphar_target_class/test_extended_identity_inputs.py::test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors` |
| T65 | `tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py::test_t65_runtime_silver_csv_arrow_to_classify_render_preserves_extended_ids` |
| T70 | `tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py::test_t70_publication_collision_and_digest_mismatch_fail_closed` |
| T73, T80 | `tests/unit/iuphar_target_class/test_extended_identity_inputs.py::test_t73_t80_ec_states_and_gene_name_without_second_id` |

## Unmapped criteria and limits

**NOT_PROVEN**: T36–T51, T53–T54, T56–T60, T62–T63, T67–T69,
T71–T72 and T76–T79 have no direct named mapping established in this
increment. This is not a claim that tests do not exist elsewhere. For every
ID, including those with named engineering evidence, original-matrix coverage,
independent T01–T80 acceptance, final profile qualification, method admission
and biological acceptance remain **NOT_PROVEN**. Historical EX-006 blockers
are evidence of that passport's declared boundaries, not a live issue-status
check. Further mapping requires criterion text and direct assertions; retain
partial evidence and do not infer success from names alone.
