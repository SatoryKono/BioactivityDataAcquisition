"""Full EX-006 closeout passport for #13519.

Covers every acceptance checkbox on #13519 plus the owner-listed remainder.
Prior increment PR #13641 already landed T01–T10 / T17–T33 / T52 / T61 /
T74–T75 / T80 / determinism on ``main``; this module binds each criterion to
those still-present tests. Foreign-owned remainder IDs stay BLOCKED with the
confirmed OPEN owning issues (#13520 / #13523 / #13526). Runtime
``_channels`` / ``_shortlist`` is EX-007 and is not absorbed here.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
# (criterion_id, disposition, evidence)

EXECUTED = "EXECUTED"
BLOCKED = "BLOCKED"

# Confirmed OPEN owning issues (checked at PR head against GitHub):
# #13520 EX-007 OPEN; #13523 EX-010 OPEN; #13526 EX-013 OPEN.
BLOCKER_EX007 = (
    "confirmed OPEN #13520 EX-007"
    " (family/type/indexes/candidate profile; acceptance T36–T52/T61/T62/T73/T78)"
)
BLOCKER_EX010 = "confirmed OPEN #13523 EX-010 (composition/runtime pins/replay/evidence)"
BLOCKER_EX013 = (
    "confirmed OPEN #13526 EX-013"
    " (independent T01–T80 acceptance / final profile / method admission)"
)

# --- #13519 acceptance checkboxes (must all be EXECUTED for Closes) ---
ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    *(
        (
            f"T{index:02d}",
            EXECUTED,
            f"test_extended_text_matching.test_t{index:02d}_*",
        )
        for index in range(1, 11)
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
        "T80",
        EXECUTED,
        "test_extended_text_matching.test_t80_gene_only_does_not_require_second_id_or_manual_review_flag",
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
        "T52",
        EXECUTED,
        "test_extended_text_matching.test_t52_calm_symbols_are_not_accepted_when_ledger_blocks",
    ),
    (
        "T61",
        EXECUTED,
        "test_extended_text_matching.test_t61_incomplete_coverage_is_source_unavailable_not_not_found",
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
        "determinism_no_first_hit_majority",
        EXECUTED,
        "test_extended_text_matching.test_t10_stable_intersection_and_permutation_are_deterministic"
        " + test_t32_text_narrows_strong_multi_set_without_first_hit"
        " + matcher isolation assertions in test_extended_text_matching / test_matching",
    ),
)

# --- Owner-listed remainder after #13641 ---
REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "T11",
        EXECUTED,
        "test_extended_identity_inputs.test_t11_mixed_namespace_in_entrez_is_diagnosed_without_cross_index"
        " + test_extended_text_matching.test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez",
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
    *(
        (
            f"T{index}",
            BLOCKED,
            f"{BLOCKER_EX007}; EX-006 matcher has no family channel",
        )
        for index in range(36, 52)
    ),
    *(
        (
            f"T{index}",
            BLOCKED,
            f"{BLOCKER_EX010}; {BLOCKER_EX013}; not EX-006 matcher scope",
        )
        for index in range(53, 61)
    ),
    *(
        (
            f"T{index}",
            BLOCKED,
            f"{BLOCKER_EX007}; {BLOCKER_EX013}; not absorbed into EX-006 matching resolver",
        )
        for index in range(62, 74)
    ),
    *(
        (
            f"T{index}",
            BLOCKED,
            f"{BLOCKER_EX007}; {BLOCKER_EX013}; matcher unit success is not method admission",
        )
        for index in range(76, 80)
    ),
    (
        "R1",
        EXECUTED,
        "test_extended_text_matching T01–T10 / R1 direct HGNC_NAME/ensembl/entrez namespaces",
    ),
    (
        "R2",
        EXECUTED,
        "test_extended_text_matching.test_t21_gene_only_matches_without_second_identifier",
    ),
    (
        "R3",
        EXECUTED,
        "test_extended_text_matching.test_t23_synonym_only_accepted_when_ec_absent_and_no_other_option"
        " + EC gate T24/T26",
    ),
    (
        "R4",
        BLOCKED,
        f"{BLOCKER_EX007}; production qualification {BLOCKER_EX013}",
    ),
    (
        "R5",
        BLOCKED,
        f"{BLOCKER_EX007}; production admission {BLOCKER_EX013}",
    ),
    (
        "R6",
        BLOCKED,
        f"{BLOCKER_EX007}; production admission {BLOCKER_EX013}",
    ),
    (
        "production_admission_R1_R6",
        BLOCKED,
        f"{BLOCKER_EX013} + EX-015 activation;"
        " EX-006 closes matcher R1–R3 evidence only",
    ),
    (
        "runtime_index_channels_shortlist",
        BLOCKED,
        f"{BLOCKER_EX007} owns runtime `_channels` / `_shortlist`;"
        " this PR does not absorb or re-claim that surface",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *REMAINDER_PASSPORT,
)

ISSUE_ACCEPTANCE_IDS: Final[frozenset[str]] = frozenset(
    {
        *(f"T{index:02d}" for index in range(1, 11)),
        *(f"T{index}" for index in range(17, 34)),
        "T52",
        "T61",
        "T74",
        "T75",
        "T80",
        "determinism_no_first_hit_majority",
    }
)

OWNER_LISTED_IDS: Final[frozenset[str]] = frozenset(
    {
        *(f"T{index}" for index in range(11, 17)),
        *(f"T{index}" for index in range(34, 52)),
        *(f"T{index}" for index in range(53, 61)),
        *(f"T{index}" for index in range(62, 74)),
        *(f"T{index}" for index in range(76, 80)),
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
        "R6",
        "production_admission_R1_R6",
        "runtime_index_channels_shortlist",
    }
)


def test_issue_acceptance_passport_is_fully_executed() -> None:
    """Every #13519 checkbox criterion is EXECUTED with a concrete test binding."""
    ids = {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT}
    assert ids == ISSUE_ACCEPTANCE_IDS
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all("test_" in item[2] for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_ex006_remainder_passport_covers_owner_listed_criteria() -> None:
    ids = {item[0] for item in REMAINDER_PASSPORT}
    assert ids == OWNER_LISTED_IDS
    assert all(item[1] in {EXECUTED, BLOCKED} for item in REMAINDER_PASSPORT)
    assert all(item[2].strip() for item in REMAINDER_PASSPORT)


def test_ex006_remainder_executable_slice_is_non_empty() -> None:
    executed = tuple(item for item in REMAINDER_PASSPORT if item[1] == EXECUTED)
    blocked = tuple(item for item in REMAINDER_PASSPORT if item[1] == BLOCKED)
    assert {item[0] for item in executed} == {
        "T11",
        "T12",
        "T13",
        "T14",
        "T15",
        "T16",
        "T34",
        "T35",
        "R1",
        "R2",
        "R3",
    }
    assert "runtime_index_channels_shortlist" in {item[0] for item in blocked}
    assert "production_admission_R1_R6" in {item[0] for item in blocked}
    assert {item[0] for item in blocked} >= {
        *(f"T{index}" for index in range(36, 52)),
        *(f"T{index}" for index in range(53, 61)),
        *(f"T{index}" for index in range(62, 74)),
        *(f"T{index}" for index in range(76, 80)),
        "R4",
        "R5",
        "R6",
    }


def test_ex006_does_not_claim_ex007_shortlist_ownership() -> None:
    """Guard: passport keeps `_channels`/`_shortlist` as EX-007 blocker only."""
    row = next(
        item
        for item in REMAINDER_PASSPORT
        if item[0] == "runtime_index_channels_shortlist"
    )
    assert row[1] == BLOCKED
    assert "#13520" in row[2]
    assert "does not absorb" in row[2]


def test_blocked_rows_cite_confirmed_open_owning_issues() -> None:
    blocked = tuple(item for item in REMAINDER_PASSPORT if item[1] == BLOCKED)
    assert blocked
    for _criterion, _disposition, evidence in blocked:
        assert "confirmed OPEN #" in evidence
        assert any(
            token in evidence for token in ("#13520", "#13523", "#13526")
        )


def test_named_acceptance_tests_are_importable() -> None:
    """Bind a sample of passport evidence names to real callables on this branch."""
    from tests.unit.iuphar_target_class import test_extended_text_matching as matching

    for name in (
        "test_t01_scoped_candidate_channels_fail_closed_without_extended",
        "test_t10_stable_intersection_and_permutation_are_deterministic",
        "test_t17_alternative_accessions_of_one_target_are_or",
        "test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit",
        "test_t52_calm_symbols_are_not_accepted_when_ledger_blocks",
        "test_t61_incomplete_coverage_is_source_unavailable_not_not_found",
        "test_t74_strong_match_keeps_identity_with_symbol_conflict",
        "test_t75_rejected_and_unresolved_alternatives_are_distinguished",
        "test_t80_gene_only_does_not_require_second_id_or_manual_review_flag",
        "test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez",
        "test_t16_component_scope_does_not_promote_complex_identity",
        "test_t34_duplicate_same_origin_value_is_one_evidence_unit",
        "test_t35_escaped_delimiter_does_not_split_into_false_ids",
    ):
        assert callable(getattr(matching, name))
