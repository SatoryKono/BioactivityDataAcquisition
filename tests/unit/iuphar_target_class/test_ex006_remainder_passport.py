"""EX-006 remainder passport for #13519 after increment PR #13641.

Disposition of every owner-listed remainder criterion. Executable matcher
coverage for EX-006-owned IDs lives in ``test_extended_text_matching.py`` and
``test_extended_identity_inputs.py``. Foreign-owned IDs are recorded as blockers
with owning issues; this PR does **not** absorb EX-007 runtime index work
(``_channels`` / ``_shortlist``) or production admission owned by EX-013/015.
"""

from __future__ import annotations

from typing import Final

import pytest

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
# (criterion_id, disposition, evidence)

EXECUTED = "EXECUTED"
BLOCKED = "BLOCKED"

REMAINDER_PASSPORT: Final[tuple[Disposition, ...]] = (
    # --- T11–T16: namespace / version / isoform / multiplicity / scope ---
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
    # --- T34–T35: origin multiplicity / escaped delimiters ---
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
    # --- T36–T51: family graph / type pairs — EX-007 (#13520) ---
    *(
        (
            f"T{index}",
            BLOCKED,
            "EX-007 #13520 family/type graph and source-verified candidate profile"
            " (acceptance T36–T52); EX-006 matcher has no family channel",
        )
        for index in range(36, 52)
    ),
    # --- T53–T60: runtime bindings / CV / seal / replay — EX-010/013 ---
    *(
        (
            f"T{index}",
            BLOCKED,
            "EX-010 #13523 composition/runtime pins/replay + EX-013 #13526"
            " independent acceptance; not EX-006 matcher scope",
        )
        for index in range(53, 61)
    ),
    # --- T62–T73: index parity / annotation / validators / profile ---
    *(
        (
            f"T{index}",
            BLOCKED,
            "EX-007 #13520 (T61/T62/T73 indexes/annotation/family assertion)"
            " and/or EX-013 #13526 / EX-008 serialization remainders;"
            " not absorbed into EX-006 matching resolver",
        )
        for index in range(62, 74)
    ),
    # --- T76–T79: remaining EX-007/013 admission surface ---
    *(
        (
            f"T{index}",
            BLOCKED,
            "EX-007 #13520 / EX-013 #13526 production admission surface;"
            " matcher unit success is not method admission",
        )
        for index in range(76, 80)
    ),
    # --- R1–R6 + production admission ---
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
        "EX-007 #13520 reference relationships / unresolved alternatives;"
        " production qualification EX-013 #13526",
    ),
    (
        "R5",
        BLOCKED,
        "EX-007 #13520 atomic family name+id pair; production admission EX-013 #13526",
    ),
    (
        "R6",
        BLOCKED,
        "EX-007 #13520 atomic type name+index pair; production admission EX-013 #13526",
    ),
    (
        "production_admission_R1_R6",
        BLOCKED,
        "EX-013 #13526 independent acceptance + EX-015 activation;"
        " EX-006 closes matcher R1–R3 evidence only",
    ),
    (
        "runtime_index_channels_shortlist",
        BLOCKED,
        "EX-007 #13520 owns runtime `_channels` / `_shortlist` index expansion;"
        " this PR does not absorb or re-claim that surface",
    ),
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
