"""Build the bounded EX-012 execution matrix from pytest JUnit results.

Most T-ID assignments are reviewer-authored candidates, not individual
oracles recovered from the grouped issue baseline. Claim-scoped p.312
self-review of the 158 draft ledger observations is assessed separately
via the reference/admission package; production admission stays closed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from pluggy import Result

CONTRACT = "tests/contract/test_iuphar_extended_contracts.py"
REGISTRY = "tests/contract/test_gold_schema_snapshot_registry.py"
REFERENCE = "tests/unit/iuphar_target_class/test_extended_reference_resolution.py"
TEXT_MATCH = "tests/unit/iuphar_target_class/test_extended_text_matching.py"
INPUT_ISOLATION = "tests/unit/iuphar_target_class/test_extended_input_isolation.py"
PIPELINE_REGRESSIONS = (
    "tests/unit/iuphar_target_class/test_pipeline_extended_regressions.py"
)
HIERARCHY = "tests/unit/iuphar_target_class/test_hierarchy.py"
PIPELINE = "tests/unit/iuphar_target_class/test_pipeline.py"
CATALOG = "tests/unit/iuphar_target_class/test_reference_catalog_contract.py"
IDENTITY = "tests/unit/iuphar_target_class/test_extended_identity_inputs.py"
SERIALIZATION = "tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py"
TARGET_ADAPTER = (
    "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py"
)
CANDIDATE = (
    "tests/unit/infrastructure/adapters/iuphar/test_extended_snapshot_candidate.py"
)
FINAL_BOUNDARY = (
    "tests/unit/infrastructure/adapters/iuphar/test_snapshot_final_boundary.py"
)
REFERENCE_ACCEPTANCE = "tests/unit/iuphar_target_class/test_integration_acceptance.py"
REFERENCE_COVERAGE = "tests/unit/iuphar_target_class/test_reference_coverage_v2.py"
POST_JOIN = "tests/integration/composite/test_target_classification_post_join.py"
REPLAY = "tests/integration/composite/test_assay_snapshot_merge_replay.py"
ACTIVE = "tests/integration/config/test_contract_registry_active_surface_coverage.py"
BOOTSTRAP = "tests/integration/composite/test_target_versioned_gold_bootstrap.py"
STRICT = "tests/architecture/test_gold_strict_validation_policy.py"
BASELINE_PATH = (
    Path(__file__).resolve().parents[3]
    / "docs/01-requirements/traceability/bioetl_iuphar_test_traceability_v3_1.csv"
)
BASELINE_SHA256 = "5399328574dfe50db0aa126f937652f6325de1ce1344456868d7b4862ae10f6a"
SELF_REVIEW_CLAIMS = (
    Path(__file__).resolve().parents[3]
    / "configs/reference/iuphar/extended-v1/ex012-self-review/reviewed-claims.json"
)
SELF_REVIEW_ADMISSION = (
    Path(__file__).resolve().parents[3]
    / "configs/reference/iuphar/extended-v1/ex012-self-review/admission.json"
)
SELF_REVIEW_QUALIFICATION = (
    "tests/unit/iuphar_target_class/test_ex012_self_review_qualification.py"
)
ALLOWED_CLAIM_DECISIONS = frozenset(
    {"accepted_claim", "rejected_with_proof", "not_admitted"}
)

SCHEMAS = ("ChEMBLTargetGoldSchemaV33", "CompositeTargetGoldSchemaV120")
PAIR_FIELDS = (
    "iuphar_family_name",
    "iuphar_family_id",
    "iuphar_type_name",
    "iuphar_type_index",
)
DETAIL_FIELDS = (
    "iuphar_type_raw",
    "iuphar_source_completeness",
    "iuphar_family_ids",
    "iuphar_subclasses",
    "iuphar_family_paths",
    "local_status",
    "local_subclasses",
    "local_rule_ids",
    "effective_subclasses",
    "conflict_codes",
    "classification_evidence_refs",
)
# Fixed independently of the parametrizing fixture: a deleted case must be MISSING.
ENZYME_CASES = (
    ("638", "Oxidoreductase"),
    ("639", "Oxidoreductase"),
    ("639", "Transferase"),
    ("640", "Transferase"),
    ("641", "Transferase"),
    ("642", "Oxidoreductase"),
    ("643", "Transferase"),
    ("644", "Transferase"),
    ("645", "Transferase"),
    ("2432", "Oxidoreductase"),
    ("2433", "Oxidoreductase"),
    ("2434", "Transferase"),
    ("2435", "Transferase"),
    ("2436", "Transferase"),
)
SNAPSHOT_ENTITIES = (
    "chembl_activity",
    "chembl_assay",
    "chembl_assay_parameters",
    "chembl_cell_line",
    "chembl_compound_record",
    "chembl_molecule",
    "chembl_protein_class",
    "chembl_publication",
    "chembl_publication_similarity",
    "chembl_publication_term",
    "chembl_subcellular_fraction",
    "chembl_target",
    "chembl_target_component",
    "chembl_target_protein_classification",
    "chembl_tissue",
    "composite_activity",
    "composite_assay",
    "composite_molecule",
    "composite_publication",
    "composite_target",
    "crossref_publication",
    "openalex_publication",
    "pubchem_compound",
    "pubmed_publication",
    "semanticscholar_publication",
    "uniprot_idmapping",
    "uniprot_protein",
)


def _node(path: str, test: str) -> str:
    return f"{path}::{test}"


def _parameterized(
    path: str, test: str, parameters: tuple[str, ...]
) -> tuple[str, ...]:
    return tuple(_node(path, f"{test}[{parameter}]") for parameter in parameters)


COMPONENT_SCOPE_CASES = _parameterized(
    INPUT_ISOLATION,
    "test_component_scoped_channel_does_not_identify_complex",
    ("ensembl", "entrez", "hgnc", "gene"),
)


# Every row records the expected behavior and the exact cases required to prove
# this bounded allocation. An upstream, wider T-ID oracle is not implied.
MATRIX: dict[str, tuple[str, tuple[str, ...]]] = {
    "T01": (
        "Four scoped identifier channels fail closed without extended reference evidence.",
        _parameterized(
            TEXT_MATCH,
            "test_t01_scoped_candidate_channels_fail_closed_without_extended",
            (
                "ensembl_gene_ids-ensembl_gene-ENSG1",
                "entrez_gene_ids-entrez_gene-123",
                "approved_hgnc_symbols-hgnc_name-GENE1",
                "gene_names-gene_name-gene one",
            ),
        ),
    ),
    "T02": (
        "An Ensembl query does not match a value solely in the Entrez namespace.",
        (_node(TEXT_MATCH, "test_t02_namespaces_are_not_interchangeable"),),
    ),
    "T03": (
        "A mouse target is not a candidate for a human HGNC symbol.",
        (_node(TEXT_MATCH, "test_t03_hgnc_symbol_requires_human_taxon"),),
    ),
    "T04": (
        "Conflicting independent primary UniProt channels do not choose a target.",
        (
            _node(
                TEXT_MATCH,
                "test_t04_extended_primary_uniprot_accessions_are_independent_channels",
            ),
        ),
    ),
    "T05": (
        "An explicit target does not hide a conflicting extended gene identifier.",
        (
            _node(
                TEXT_MATCH,
                "test_t05_extended_gene_id_conflict_is_not_hidden_by_explicit_target",
            ),
        ),
    ),
    "T06": (
        "Legacy HGNC names fail closed without reference evidence, even with an explicit target.",
        (
            _node(
                TEXT_MATCH,
                "test_t06_legacy_hgnc_names_fail_closed_even_with_explicit_target",
            ),
        ),
    ),
    "T07": (
        "A conflicting UniProt identifier is not silently removed by species filtering.",
        (
            _node(
                TEXT_MATCH,
                "test_t07_extended_conflicting_uniprot_is_not_hidden_by_species_filter",
            ),
        ),
    ),
    "T08": (
        "An HGNC symbol without scoped evidence remains source-unavailable.",
        (
            _node(
                TEXT_MATCH,
                "test_t08_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy",
            ),
        ),
    ),
    "T09": (
        "Covered HGNC name and approved symbol channels resolve the same target.",
        (
            _node(
                TEXT_MATCH,
                "test_t09_extended_hgnc_name_unify_approved_and_hgnc_name_fields",
            ),
        ),
    ),
    "T10": (
        "Stable-channel intersection is independent of catalog order.",
        (
            _node(
                TEXT_MATCH,
                "test_t10_stable_intersection_and_permutation_are_deterministic",
            ),
        ),
    ),
    "T11": (
        "An Ensembl token in the Entrez channel does not match as Entrez.",
        (
            _node(
                TEXT_MATCH,
                "test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez",
            ),
        ),
    ),
    "T12": (
        "Ensembl versions are removed from the canonical match key.",
        (_node(TEXT_MATCH, "test_t12_ensembl_version_is_stripped_before_match_key"),),
    ),
    "T13": (
        "A UniProt isoform is not silently equated with its base accession.",
        (
            _node(
                TEXT_MATCH,
                "test_t13_uniprot_isoform_does_not_silently_equal_base_accession",
            ),
        ),
    ),
    "T14": (
        "Alternative aliases of a single target are OR alternatives.",
        (_node(TEXT_MATCH, "test_t14_alias_multiplicity_within_one_target_is_or"),),
    ),
    "T15": (
        "Independent required channels resolving different targets conflict.",
        (_node(TEXT_MATCH, "test_t15_independent_required_channels_remain_and"),),
    ),
    "T16": (
        "Component-scoped channels cannot identify a complex even when its target reference overlaps; single-protein controls match.",
        (
            _node(
                TEXT_MATCH, "test_t16_component_scope_does_not_promote_complex_identity"
            ),
        )
        + COMPONENT_SCOPE_CASES,
    ),
    "T17": (
        "Alternative accessions belonging to one target are OR alternatives.",
        (_node(TEXT_MATCH, "test_t17_alternative_accessions_of_one_target_are_or"),),
    ),
    "T18": (
        "A component identifier selects a distinct component; component-scoped channels do not promote an overlapping hit to whole-complex identity.",
        (_node(TEXT_MATCH, "test_t18_component_ids_do_not_identify_the_complex"),)
        + COMPONENT_SCOPE_CASES,
    ),
    "T19": (
        "Disjoint stable-identifier candidate sets produce an identity conflict.",
        (_node(TEXT_MATCH, "test_t19_disjoint_stable_sets_are_identity_conflict"),),
    ),
    "T20": (
        "An empty channel hit is distinguished from conflicting nonempty hits.",
        (_node(TEXT_MATCH, "test_t20_empty_index_hit_is_not_identity_conflict"),),
    ),
    "T21": (
        "A covered gene name can identify a target without a second identifier.",
        (_node(TEXT_MATCH, "test_t21_gene_only_matches_without_second_identifier"),),
    ),
    "T22": (
        "Gene-only matching remains possible when synonym matching is disabled.",
        (_node(TEXT_MATCH, "test_t22_valid_ec_does_not_block_gene_only"),),
    ),
    "T23": (
        "A sole synonym match needs a complete source.",
        (
            _node(
                TEXT_MATCH,
                "test_t23_synonym_only_accepted_when_ec_absent_and_no_other_option",
            ),
        ),
    ),
    "T24": (
        "A synonym cannot match when that channel is disabled.",
        (
            _node(
                TEXT_MATCH, "test_t24_synonym_blocked_when_use_synonyms_false_valid_ec"
            ),
        ),
    ),
    "T25": (
        "A ranked exact name can match only with a complete source.",
        (_node(TEXT_MATCH, "test_t25_exact_name_alone_is_admissible_text_match"),),
    ),
    "T26": (
        "The synonym flag and pipeline EC state preserve absent, invalid, unavailable and valid distinctions.",
        (_node(TEXT_MATCH, "test_t26_unavailable_ec_is_not_absent_for_synonym_gate"),)
        + _parameterized(
            PIPELINE_REGRESSIONS,
            "test_extended_ec_availability_distinguishes_invalid_from_absent",
            (
                "None-matched",
                "-matched",
                "N/A-matched",
                "invalid-matched",
                "unavailable-source_unavailable",
                "3.1.26.n2-source_unavailable",
            ),
        ),
    ),
    "T27": (
        "Same-origin text is not an independent narrowing of a strong multiset.",
        (
            _node(
                TEXT_MATCH,
                "test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit",
            ),
            _node(TEXT_MATCH, "test_same_origin_text_does_not_narrow_strong_multi_set"),
        ),
    ),
    "T28": (
        "Independent conflicting text stays ambiguous when catalog and evidence order are reversed.",
        (
            _node(
                TEXT_MATCH,
                "test_t28_independent_text_conflict_is_not_hidden_by_channel_order",
            ),
        ),
    ),
    "T29": (
        "Foreign text does not replace a strong target candidate.",
        (
            _node(
                TEXT_MATCH,
                "test_t29_strong_set_is_not_replaced_by_foreign_text_candidate",
            ),
        ),
    ),
    "T30": (
        "An unresolved alternative blocks a unique match.",
        (_node(TEXT_MATCH, "test_t30_unresolved_exclusion_blocks_unique_match"),),
    ),
    "T31": (
        "An alternative rejected with proof does not block a unique match.",
        (_node(TEXT_MATCH, "test_t31_rejected_with_proof_alternative_does_not_block"),),
    ),
    "T32": (
        "Independent text narrows a strong multi-set without first-hit ordering.",
        (
            _node(
                TEXT_MATCH, "test_t32_text_narrows_strong_multi_set_without_first_hit"
            ),
        ),
    ),
    "T33": (
        "An empty identity query cannot match and classifier output is excluded from business evidence.",
        (
            _node(
                TEXT_MATCH,
                "test_t33_circular_family_assertion_is_not_identity_evidence",
            ),
            _node(
                INPUT_ISOLATION,
                "test_qualified_classifier_outputs_are_not_business_evidence",
            ),
        ),
    ),
    "T34": (
        "Duplicating a value from the same origin does not duplicate its match method.",
        (
            _node(
                TEXT_MATCH, "test_t34_duplicate_same_origin_value_is_one_evidence_unit"
            ),
        ),
    ),
    "T35": (
        "An escaped delimiter remains part of one identifier rather than two values.",
        (
            _node(
                TEXT_MATCH, "test_t35_escaped_delimiter_does_not_split_into_false_ids"
            ),
        ),
    ),
    "T36": (
        "A synthetic hierarchy with two parents has two paths and fails when multiple parents are prohibited.",
        (
            _node(
                HIERARCHY, "test_two_parents_make_two_paths_when_the_schema_allows_them"
            ),
        ),
    ),
    "T37": (
        "The bounded self-reviewed target 1 and family 0001 projection rejects substitutions and survives a Gold write.",
        (
            _node(CONTRACT, "test_source_backed_self_reviewed_membership_projection"),
            _node(BOOTSTRAP, "test_target_v120_persists_source_backed_projection"),
        ),
    ),
    "T38": (
        "Same-class families allow partial classification; differing classes conflict, and a partial subclass survives serialization.",
        (
            _node(
                HIERARCHY,
                "test_same_class_families_stay_and_different_classes_conflict",
            ),
            _node(
                PIPELINE,
                "test_family_only_partial_serializes_confirmed_and_effective_subclasses",
            ),
        ),
    ),
    "T39": (
        "Both schemas reject partial/matched annotations without a target and retain a supplied string ID.",
        _parameterized(
            CONTRACT, "test_partial_annotation_requires_a_matched_target", SCHEMAS
        ),
    ),
    "T40": (
        "Ambiguous candidate projections require covered and exactly agreeing family and type assertions.",
        (
            _node(
                PIPELINE_REGRESSIONS,
                "test_reference_projection_requires_covered_ambiguous_candidates",
            ),
            _node(
                REFERENCE,
                "test_ambiguous_candidates_require_exact_family_and_type_consensus",
            ),
        ),
    ),
    "T41": (
        "An incomplete type assertion blocks type-name consensus.",
        _parameterized(
            REFERENCE,
            "test_incomplete_type_blocks_consensus",
            (" -3", "name- ", "-3", "name-None"),
        ),
    ),
    "T42": (
        "Compatible parent/child candidates resolve to the child and type; altered projections fail validation.",
        (_node(REFERENCE, "test_chain_consensus_and_validator"),),
    ),
    "T43": (
        "Incomparable memberships do not resolve; missing parents and cycles invalidate the graph.",
        (_node(REFERENCE, "test_incomparable_and_graph_defects_fail_closed"),),
    ),
    "T44": (
        "A supplied child wins over an ancestor; an ancestor alone does not invent a child.",
        (
            _node(
                REFERENCE,
                "test_transitive_memberships_choose_child_but_parent_alone_does_not",
            ),
        ),
    ),
    "T45": (
        "A shared ancestor does not select between incomparable siblings.",
        (
            _node(
                REFERENCE, "test_shared_ancestor_does_not_resolve_incomparable_families"
            ),
        ),
    ),
    "T46": (
        "A synthetic local family key is not published as an official family pair.",
        (
            _node(
                REFERENCE, "test_synthetic_key_is_not_published_as_official_family_id"
            ),
        ),
    ),
    "T47": (
        "Exact family IDs 104 and 0104 are not silently equated.",
        (
            _node(
                REFERENCE, "test_family_ids_are_not_implicitly_normalized_or_inferred"
            ),
        ),
    ),
    "T48": (
        "A reviewed alias enables a mapping; removing it leaves the family unresolved.",
        (
            _node(
                REFERENCE, "test_family_identifier_alias_requires_explicit_provenance"
            ),
        ),
    ),
    "T49": (
        "A shared type index does not replace the target-specific type name.",
        (
            _node(
                REFERENCE, "test_type_pair_is_target_specific_even_if_index_is_shared"
            ),
        ),
    ),
    "T50": (
        "Family membership does not substitute its label for a target-specific type.",
        (
            _node(
                REFERENCE,
                "test_family_membership_does_not_replace_target_specific_type",
            ),
        ),
    ),
    "T51": (
        "Identical synthetic family names do not equate distinct memberships.",
        (
            _node(
                REFERENCE, "test_same_family_name_does_not_resolve_distinct_memberships"
            ),
        ),
    ),
    "T52": (
        "An unresolved CALM alternative blocks matching; a bounded source review rejects CALM identity for target 2351.",
        (
            _node(
                TEXT_MATCH, "test_t52_calm_symbols_are_not_accepted_when_ledger_blocks"
            ),
            _node(
                CATALOG, "test_self_reviewed_calm_identity_rejections_are_source_bound"
            ),
        ),
    ),
    "T53": (
        "Joined EC and source provenance reach the post-join classifier input.",
        (_node(POST_JOIN, "test_joined_feature_is_used_and_survives_seed_priority"),),
    ),
    "T54": (
        "V33 sealing removes stale fields before legacy Gold projection.",
        (
            _node(
                POST_JOIN, "test_enrich_v33_seals_new_fields_and_legacy_gold_hides_them"
            ),
        ),
    ),
    "T55": (
        "Retained Gold entity snapshots match their expected semantic schemas.",
        _parameterized(
            REGISTRY, "test_gold_schema_entity_matches_snapshot", SNAPSHOT_ENTITIES
        ),
    ),
    "T56": (
        "Repeating the synthetic post-join run produces identical rows.",
        (_node(POST_JOIN, "test_repeat_run_is_deterministic"),),
    ),
    "T57": (
        "A failed persistence operation does not publish completion.",
        (_node(POST_JOIN, "test_persistence_failure_does_not_publish_completion"),),
    ),
    "T58": (
        "Gold 1.2 rejects half-pairs before a Delta write; strict defaults and DQ waiver metadata are checked separately.",
        tuple(
            _node(STRICT, name)
            for name in (
                "test_runtime_gold_strictness_stays_separate_from_dq_strict_defaults",
                "test_composite_dq_strict_false_contracts_require_explicit_waiver_metadata",
            )
        )
        + (_node(BOOTSTRAP, "test_target_v120_persists_source_backed_projection"),),
    ),
    "T59": (
        "After a real Gold write, failed evidence publication is repaired without a second Gold commit.",
        (_node(POST_JOIN, "test_gold_write_survives_evidence_failure_and_repair"),),
    ),
    "T60": (
        "Candidate limits fail closed while retaining candidates and recording a limits fingerprint.",
        (_node(CATALOG, "test_limits_preserve_candidates_and_fingerprint"),),
    ),
    "T61": (
        "Incomplete coverage remains source-unavailable, and indexed and exhaustive text searches agree for two synthetic methods.",
        (
            _node(
                TEXT_MATCH,
                "test_t61_incomplete_coverage_is_source_unavailable_not_not_found",
            ),
        )
        + _parameterized(
            TEXT_MATCH,
            "test_scoped_text_indexed_and_exhaustive",
            ("exact_name", "exact_synonym"),
        ),
    ),
    "T62": (
        "Merging reviewed annotation does not create a new identity anchor.",
        (
            _node(
                CATALOG,
                "test_projection_preserves_annotation_without_new_identity_anchor",
            ),
        ),
    ),
    "T63": (
        "Standalone and Composite schemas have 24 and 13 classification fields respectively.",
        (_node(CONTRACT, "test_classification_field_sets"),),
    ),
    "T64": (
        "Six historical output artifacts remain byte-identical to their pinned baselines.",
        (
            _node(
                SERIALIZATION,
                "test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines",
            ),
        ),
    ),
    "T65": (
        "Synthetic CSV and Arrow inputs export identical canonical bytes and retain identifiers through classification.",
        (
            _node(
                SERIALIZATION,
                "test_t65_runtime_silver_csv_arrow_to_classify_render_preserves_extended_ids",
            ),
        ),
    ),
    "T66": (
        "One synthetic legacy export repeats identically; extended Arrow/CSV agree and derived fields are rejected.",
        (
            _node(
                IDENTITY,
                "test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors",
            ),
        ),
    ),
    "T67": (
        "An unknown contract fails before classification; a synthetic unaccepted profile requires admission unless explicitly disabled.",
        (
            _node(
                POST_JOIN,
                "test_unknown_classification_contract_fails_before_classification",
            ),
            _node(
                TARGET_ADAPTER,
                "test_unaccepted_source_verified_candidate_is_shadow_only",
            ),
        ),
    ),
    "T68": (
        "The loader rejects a synthetic exact-scope overlay when acceptance is required and permits it otherwise.",
        (
            _node(
                TARGET_ADAPTER,
                "test_load_profile_rejects_exact_scope_overlay_for_production_enrich",
            ),
        ),
    ),
    "T69": (
        "Tampering with any file in a synthetic candidate closure prevents reload.",
        (_node(CANDIDATE, "test_reload_rejects_tampered_closure"),),
    ),
    "T70": (
        "A synthetic candidate/receipt/final structural boundary is hash-bound but is not production admission.",
        (
            _node(
                FINAL_BOUNDARY,
                "test_extended_final_structural_boundary_is_not_admission",
            ),
        ),
    ),
    "T71": (
        "Synthetic target replay retains the same Silver hash across Gold 1.1 and 1.2 projections.",
        (_node(REPLAY, "test_target_replay_across_gold_contract_projections"),),
    ),
    "T72": (
        "After an evidence publication failure, pending rows remain recoverable and finalization waits.",
        (
            _node(
                POST_JOIN,
                "test_evidence_publication_failure_keeps_failed_and_pending_rows",
            ),
        ),
    ),
    "T73": (
        "A prior derived family scalar is not accepted as an independent family assertion.",
        (
            _node(
                IDENTITY,
                "test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors",
            ),
        ),
    ),
    "T74": (
        "A strong identity match is retained while an independent symbol conflict is reported.",
        (
            _node(
                TEXT_MATCH, "test_t74_strong_match_keeps_identity_with_symbol_conflict"
            ),
        ),
    ),
    "T75": (
        "Rejected and unresolved ledger alternatives have different matching outcomes.",
        (
            _node(
                TEXT_MATCH,
                "test_t75_rejected_and_unresolved_alternatives_are_distinguished",
            ),
        ),
    ),
    "T76": (
        "New versioned schemas match snapshots; retained 3.1 and 3.2 hashes match pre-EX-012 pins and removed entries fail.",
        (
            _node(
                REGISTRY,
                "test_versioned_gold_schema_registry_contains_retained_versions",
            ),
            _node(REGISTRY, "test_iuphar_extended_snapshot_matches_versioned_models"),
        )
        + _parameterized(
            REGISTRY,
            "test_extended_snapshot_rejects_missing_fixture_entry",
            ("chembl_target@3.3.0", "composite_target@1.2.0"),
        )
        + _parameterized(
            REGISTRY,
            "test_extended_snapshot_rejects_removed_registry_entry",
            ("chembl_target-3.3.0", "composite_target-1.2.0"),
        )
        + _parameterized(
            REGISTRY,
            "test_versioned_gold_schema_matches_published_contract",
            (
                "chembl_target-3.1.0",
                "chembl_target-3.2.0",
                "chembl_target-3.3.0",
                "composite_target-1.2.0",
            ),
        ),
    ),
    "T77": (
        "Both schemas require physical classification columns with nullable strings; strict extras and Composite details are rejected.",
        _parameterized(
            CONTRACT,
            "test_nullable_string_fields_and_strict_extras",
            (
                "ChEMBLTargetGoldSchemaV33-fields0",
                "CompositeTargetGoldSchemaV120-fields1",
            ),
        )
        + _parameterized(
            CONTRACT, "test_composite_rejects_standalone_detail_fields", DETAIL_FIELDS
        ),
    ),
    "T78": (
        "Both schemas reject half pairs and preserve string codes; the bounded source reference rejects unsupported type or taxon substitutions.",
        _parameterized(
            CONTRACT,
            "test_atomic_pairs",
            tuple(f"{field}-{schema}" for field in PAIR_FIELDS for schema in SCHEMAS),
        )
        + _parameterized(
            CONTRACT,
            "test_source_reviewed_enzyme_projection",
            tuple(
                f"{target}-Enzyme.{kind}-{taxon}"
                for target, kind in ENZYME_CASES
                for taxon in ("9606", "10090", "10116")
            ),
        ),
    ),
    "T79": (
        "Mutating each expected scalar, scope or method in a synthetic reference case is detected; bounded coverage does not claim biological accuracy.",
        (
            _node(
                REFERENCE_ACCEPTANCE,
                "test_extended_reference_checks_result_fields_and_row_methods",
            ),
            _node(
                REFERENCE_COVERAGE,
                "test_bounded_scope_declares_every_category_without_accepting_accuracy",
            ),
        ),
    ),
    "T80": (
        "Gene-only matching needs no second identifier; EC absent, present and unavailable inputs remain distinct.",
        (
            _node(
                TEXT_MATCH,
                "test_t80_gene_only_does_not_require_second_id_or_manual_review_flag",
            ),
            _node(IDENTITY, "test_t73_t80_ec_states_and_gene_name_without_second_id"),
        ),
    ),
    "additional-source-enzyme": (
        "Two human proteins have source-bound identity and broad EC-class comparisons; no whole-record acceptance is implied.",
        _parameterized(
            CONTRACT,
            "test_other_enzyme_records_against_pinned_sources",
            ("1238-NT5C", "3128-ACSS2"),
        ),
    ),
    "additional-source-family": (
        "Twelve family rows are bound to the ledger and pinned graph; unsupported exact IDs and a scoped projection are rejected without whole-row admission.",
        _parameterized(
            CONTRACT,
            "test_selected_family_rows_against_ledger_and_pinned_closure",
            (
                "family-101-0104",
                "family-128-0139",
                "family-229-0241",
                "family-518-0690-1",
                "family-519-0690-2",
                "family-520-0690-3",
                "family-521-0690-4",
                "family-522-0690-5",
                "family-523-0690-6",
                "family-529-0698",
                "family-645-0864-1",
                "family-806-1054",
            ),
        )
        + (
            _node(
                CONTRACT,
                "test_family_101_unsupported_id_rejected_in_reviewed_projection",
            ),
        ),
    ),
    "inactive-versions": (
        "Prepared extended contracts do not activate the registry or DQ defaults.",
        _parameterized(
            ACTIVE,
            "test_prepared_extended_contract_does_not_activate_registry_or_dq",
            (
                "chembl.target-chembl_target-3.0.0-3.3.0",
                "composite.target-composite_target-1.1.0-1.2.0",
            ),
        ),
    ),
    "synthetic-gold-write": (
        "Configured default and versioned Composite targets survive replay and a synthetic Gold write; the classifier is disabled.",
        _parameterized(
            BOOTSTRAP,
            "test_target_version_survives_replay_and_selects_gold_write",
            ("None", "1.1.0", "1.2.0"),
        ),
    ),
    "source-backed-gold-write": (
        "The classifier kernel resolves a bounded self-reviewed membership before a Gold 1.2 Delta write; the Composite classifier stage is bypassed and this is not production admission.",
        (
            _node(BOOTSTRAP, "test_target_v120_source_backed_classifier_projection"),
            _node(BOOTSTRAP, "test_target_v120_persists_source_backed_projection"),
        ),
    ),
    "self-review-ledger": (
        "Owner-authorized p.312 claim-scoped self-review covers all 158 draft ledger observations and keeps production admission closed.",
        (
            _node(
                SELF_REVIEW_QUALIFICATION,
                "test_self_review_claims_cover_all_158_draft_records",
            ),
            _node(
                SELF_REVIEW_QUALIFICATION,
                "test_self_review_admission_keeps_production_closed",
            ),
            _node(
                SELF_REVIEW_QUALIFICATION,
                "test_self_review_package_bytes_are_canonical",
            ),
            _node(
                SELF_REVIEW_QUALIFICATION,
                "test_removing_one_claim_is_detectable",
            ),
        ),
    ),
}


def assess_self_review_qualification(
    *,
    claims_path: Path = SELF_REVIEW_CLAIMS,
    admission_path: Path = SELF_REVIEW_ADMISSION,
) -> str:
    """Return claim-scoped completion status; production admission stays separate."""
    try:
        claims = json.loads(claims_path.read_text(encoding="utf-8"))
        admission = json.loads(admission_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "NOT_ESTABLISHED"
    records = claims.get("records")
    if (
        claims.get("artifact") != "bioetl_iuphar_ex012_self_review_claims"
        or claims.get("record_count") != 158
        or not isinstance(records, list)
        or len(records) != 158
        or len({row.get("record_sha256") for row in records}) != 158
        or any(row.get("decision") not in ALLOWED_CLAIM_DECISIONS for row in records)
        or admission.get("artifact") != "bioetl_iuphar_ex012_self_review_admission"
        or admission.get("production_admission") != "NOT_ADMITTED"
        or admission.get("reference_package", {}).get("claims_record_count") != 158
    ):
        return "NOT_ESTABLISHED"
    return "CLAIM_SCOPED_SELF_REVIEW_COMPLETE"


_CANDIDATE_IDS = frozenset(
    {
        *(f"T{number:02d}" for number in range(1, 53)),
        "T53",
        "T54",
        "T56",
        "T57",
        "T59",
        "T60",
        "T61",
        "T62",
        *(f"T{number}" for number in range(64, 76)),
        "T78",
        "T79",
        "T80",
    }
)
_XPASS_PROPERTY = "ex012_unexpected_pass"
_SHA = re.compile(r"[0-9a-f]{40}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, Result[pytest.TestReport], None]:
    """Make non-strict XPASS visible in JUnit, which otherwise reports PASS."""
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" and report.passed and hasattr(report, "wasxfail"):
        item.user_properties.append((_XPASS_PROPERTY, str(report.wasxfail)))


def targets() -> list[str]:
    """Return test functions, not parameter IDs, so removed cases stay visible."""
    return sorted(
        {node.split("[", 1)[0] for _, nodes in MATRIX.values() for node in nodes}
    )


def _case_key(node: str) -> tuple[str, str]:
    path, name = node.split("::", 1)
    return path.removesuffix(".py").replace("/", "."), name


def _outcome(case: ET.Element) -> str:
    if case.find("error") is not None:
        return "ERROR"
    if case.find("failure") is not None:
        return "FAIL"
    skipped = case.find("skipped")
    if skipped is not None:
        return "XFAIL" if skipped.get("type") == "pytest.xfail" else "SKIPPED"
    if any(
        prop.get("name") == _XPASS_PROPERTY
        for prop in case.findall("./properties/property")
    ):
        return "XPASS"
    return "PASS"


def build_report(
    junit: Path,
    *,
    head_sha: str,
    tested_sha: str,
    run_id: str,
    attempt: str,
    pytest_outcome: str,
    generation_outcome: str,
    checkout_outcome: str,
    baseline: Path = BASELINE_PATH,
) -> dict[str, Any]:
    """Fail closed on baseline drift, absent cases and identity mismatch."""
    problems: list[str] = []
    if not _SHA.fullmatch(head_sha) or head_sha != tested_sha:
        problems.append("PR head and tested checkout SHA do not match")
    if not run_id or not attempt:
        problems.append("run identity is missing")
    if pytest_outcome != "success":
        problems.append("pytest invocation did not succeed")
    if generation_outcome != "success":
        problems.append("Gold contract generation check did not succeed")
    if checkout_outcome != "success":
        problems.append("tested checkout was not verified unchanged")
    baseline_digest = None
    try:
        baseline_digest = hashlib.sha256(baseline.read_bytes()).hexdigest()
        if baseline_digest != BASELINE_SHA256:
            problems.append("traceability baseline changed; review the matrix")
    except OSError as exc:
        problems.append(f"unreadable traceability baseline: {exc}")

    unmapped_t_ids = [
        f"T{number:02d}" for number in range(1, 81) if f"T{number:02d}" not in MATRIX
    ]
    if unmapped_t_ids:
        problems.append("required T-ID mappings are missing")

    observed: dict[tuple[str, str], list[str]] = {}
    digest = None
    try:
        data = junit.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        root = ET.fromstring(data)
        if root.tag not in {"testsuites", "testsuite"}:
            raise ValueError("not a JUnit testsuites or testsuite root")
        for case in root.iter("testcase"):
            key = (case.get("classname", ""), case.get("name", ""))
            observed.setdefault(key, []).append(_outcome(case))
    except (OSError, ET.ParseError, ValueError) as exc:
        problems.append(f"unreadable JUnit: {exc}")

    rows = []
    expected_keys = {_case_key(node) for _, nodes in MATRIX.values() for node in nodes}
    expected_functions = {(cls, name.split("[", 1)[0]) for cls, name in expected_keys}
    unexpected = sorted(
        f"{cls}::{name}"
        for cls, name in observed
        if (cls, name.split("[", 1)[0]) in expected_functions
        and (cls, name) not in expected_keys
    )
    if unexpected:
        problems.append("unexpected parameters of a required test; review the matrix")
    unexpected_failures = sorted(
        f"{cls}::{name}"
        for (cls, name), outcomes in observed.items()
        if (cls, name) not in expected_keys
        and any(status != "PASS" for status in outcomes)
    )
    if unexpected_failures:
        problems.append("JUnit contains failures outside the expected cases")
    for criterion, (oracle, nodes) in MATRIX.items():
        if not oracle.strip() or not nodes:
            problems.append(f"empty oracle or case list for {criterion}")
        cases = []
        for node in nodes:
            outcomes = observed.get(_case_key(node), [])
            status = (
                outcomes[0]
                if len(outcomes) == 1
                else ("MISSING" if not outcomes else "DUPLICATE")
            )
            cases.append({"node": node, "status": status, "observed": outcomes})
        rows.append(
            {
                "id": criterion,
                "oracle_source": "reviewer-authored candidate"
                if criterion in _CANDIDATE_IDS
                else "bounded criterion mapping",
                "oracle": oracle,
                "status": "PASS"
                if oracle.strip()
                and nodes
                and all(case["status"] == "PASS" for case in cases)
                else "NOT_PASS",
                "cases": cases,
            }
        )
    report_passed = not problems and all(row["status"] == "PASS" for row in rows)
    qualification = (
        assess_self_review_qualification()
        if report_passed and any(row["id"] == "self-review-ledger" for row in rows)
        else "NOT_ESTABLISHED"
    )
    return {
        "schema_version": 1,
        "scope": (
            "bounded candidate T01-T80 engineering execution plus claim-scoped "
            "p.312 self-review of 158 draft observations; production admission "
            "remains NOT_ADMITTED under EX-012 inactive-default criterion"
        ),
        "full_ex012_qualification": qualification,
        "unmapped_t_ids": unmapped_t_ids,
        "head_sha": head_sha,
        "tested_sha": tested_sha,
        "run_id": run_id,
        "run_attempt": attempt,
        "pytest_outcome": pytest_outcome,
        "generation_outcome": generation_outcome,
        "checkout_outcome": checkout_outcome,
        "traceability_baseline_sha256": baseline_digest,
        "junit_sha256": digest,
        "problems": problems,
        "unexpected_cases": unexpected,
        "unexpected_failures": unexpected_failures,
        "status": "PASS" if report_passed else "NOT_PASS",
        "criteria": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("targets")
    verify = subcommands.add_parser("verify")
    verify.add_argument("--junit", type=Path, required=True)
    verify.add_argument("--output", type=Path, required=True)
    verify.add_argument("--head-sha", required=True)
    verify.add_argument("--tested-sha", required=True)
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--attempt", required=True)
    verify.add_argument("--pytest-outcome", required=True)
    verify.add_argument("--generation-outcome", required=True)
    verify.add_argument("--checkout-outcome", required=True)
    args = parser.parse_args()
    if args.command == "targets":
        print("\n".join(targets()))
        return 0
    report = build_report(
        args.junit,
        head_sha=args.head_sha,
        tested_sha=args.tested_sha,
        run_id=args.run_id,
        attempt=args.attempt,
        pytest_outcome=args.pytest_outcome,
        generation_outcome=args.generation_outcome,
        checkout_outcome=args.checkout_outcome,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"EX-012 matrix: {report['status']}; {args.output}")
    for row in report["criteria"]:
        print(f"  {row['id']}: {row['status']} ({len(row['cases'])} cases)")
    for problem in report["problems"]:
        print(f"::error::{problem}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
