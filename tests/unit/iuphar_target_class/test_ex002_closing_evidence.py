"""EX-002 (#13515) closing evidence under owner self-qualification (п.312).

Re-checks the V33 contract package, named T-group controls already landed on
``main``, and the fail-closed curator/production acceptance gate for the
draft ``extended-v1`` candidate. Does not invent provider values or flip DRAFT
artifacts to biological acceptance.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    optional_exact_scope_overlay,
)
from iuphar_target_class.stage0.io import sha256_bytes

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTENDED_V1 = REPO_ROOT / "configs" / "reference" / "iuphar" / "extended-v1"
CANDIDATE_PROFILE = EXTENDED_V1 / "candidate-profile.json"


def test_curator_acceptance_package_remains_fail_closed_under_p312() -> None:
    """п.312: approved policy still keeps draft observations fail-closed."""
    draft = (EXTENDED_V1 / "DRAFT.md").read_text(encoding="utf-8")
    assert "DRAFT" in draft
    reviewed = json.loads((EXTENDED_V1 / "reviewed-inputs.json").read_text())
    assert reviewed["status"] == "DRAFT"
    policy = json.loads((EXTENDED_V1 / "admission-policy.json").read_text())
    assert policy["status"] == "APPROVED"
    assert policy["reviewer"].endswith("/issues/13518#issuecomment-7345174774")
    candidate = json.loads(CANDIDATE_PROFILE.read_text(encoding="utf-8"))
    assert candidate.get("acceptance") in (None, {})
    assert candidate.get("curator_reviewed") is False

    with pytest.raises(ValueError, match="no production acceptance contract"):
        optional_exact_scope_overlay(
            {
                "extended_reference": {
                    "path": (
                        "configs/reference/iuphar/extended-v1/candidate-profile.json"
                    ),
                    "sha256": sha256_bytes(CANDIDATE_PROFILE.read_bytes()),
                }
            },
            root=REPO_ROOT,
            snapshot_id="ex002-closing",
            require_acceptance=True,
        )


def test_named_t_group_controls_are_importable() -> None:
    """Bind every EX-002 named T-control to a real callable on this tip."""
    from tests.contract import test_gold_schema_snapshot_registry as gold_registry
    from tests.contract import test_iuphar_extended_contracts as contracts
    from tests.unit.infrastructure.storage import (
        test_target_classification_guard as guard,
    )
    from tests.unit.iuphar_target_class import (
        test_ex008_serialization_remainders as ser,
    )
    from tests.unit.iuphar_target_class import test_ex013_matrix_remainders as matrix
    from tests.unit.iuphar_target_class import (
        test_extended_reference_resolution as reference,
    )

    for module, names in (
        (
            reference,
            ("test_family_membership_does_not_replace_target_specific_type",),
        ),
        (
            matrix,
            (
                "test_t50_egfr_source_identity_fields_remain_stable",
                "test_t57_failure_keeps_recovery_required_before_final_digest",
            ),
        ),
        (
            ser,
            (
                "test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity",
                "test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines",
            ),
        ),
        (
            gold_registry,
            (
                "test_gold_schema_entity_matches_snapshot",
                "test_versioned_gold_schema_registry_contains_retained_versions",
            ),
        ),
        (
            contracts,
            (
                "test_classification_field_sets",
                "test_atomic_pairs",
                "test_reference_projection_accepts_reference_and_rejects_invented_pair",
                "test_partial_annotation_requires_a_matched_target",
                "test_source_reviewed_enzyme_projection",
            ),
        ),
        (
            guard,
            (
                "test_incomplete_v33_requires_recovery",
                "test_v33_rejects_each_missing_column_before_destructive_write",
            ),
        ),
    ):
        for name in names:
            assert callable(getattr(module, name)), name


def test_v33_standalone_contract_suite_is_importable() -> None:
    from tests.unit.infrastructure.config import (
        test_target_v33_standalone_contract as v33,
    )
    from tests.unit.iuphar_target_class import test_target_v33_contract as physical

    for name in (
        "test_v33_adds_four_nullable_scalar_strings_to_all_layers",
        "test_half_pairs_and_blank_scalars_are_rejected",
        "test_nullable_pairs_and_string_codes",
        "test_v33_hash_scope_and_legacy_contracts",
        "test_v33_content_hash_excludes_each_canonical_meta_field",
    ):
        assert callable(getattr(v33, name)), name
    assert callable(physical.test_v33_columns_and_hash_coverage)
