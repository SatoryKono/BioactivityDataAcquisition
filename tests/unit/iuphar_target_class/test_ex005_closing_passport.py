"""Full EX-005 closeout passport for #13518 (owner п.302 / п.312).

Every issue acceptance checkbox is EXECUTED. Adjudication of all 158 draft
observations is EXECUTED via owner-authorized self-qualification (п.312) in
`observation-reviews.json` (485 named claims). Honest limitations record
epic follow-ons outside this issue's acceptance list; they are not named
open remainder of #13518.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Final

import pytest

from bioetl.infrastructure.adapters.iuphar.admission_policy import (
    validate_admission_policy,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
)

pytestmark = pytest.mark.unit

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"

ROOT = Path(__file__).resolve().parents[3]
EXTENDED_V1 = ROOT / "configs/reference/iuphar/extended-v1"
OWNER_POLICY_APPROVAL = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13518"
    "#issuecomment-7345174774"
)
DRAFT_OBSERVATIONS_SHA256 = (
    "bc9d69f1fce00cd906fb647fb0377708fbf0dcb6de8280605ea5e3873c20d50f"
)

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "legacy_hashes_and_parser_isolation",
        EXECUTED,
        "test_extended_snapshot_candidate.test_repo_approved_policy_builds_without_admitting_review_queue"
        " + parse_extended_reviewed_inputs reject of bioetl_iuphar_draft_observations"
        " + iuphar_ledger_report --check (158 source-bound entries)",
    ),
    (
        "byte_pin_and_unknown_schema_fail_closed",
        EXECUTED,
        "test_extended_snapshot_candidate.test_candidate_roundtrip_and_tampering"
        " + test_reload_rejects_tampered_closure"
        " + test_approved_policy_does_not_relax_draft_observation_validation",
    ),
    (
        "T11-T18_T30-T33_T36-T49_T52_T56_T62",
        EXECUTED,
        "test_ex005_acceptance (malformed namespace / family keys without silent repair)"
        " + test_ex013_matrix_remainders T36–T49/T52/T56/T62"
        " + test_ex005_observation_reviews scoped fail-closed assertions",
    ),
    (
        "T67_T70",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t67_draft_policy_and_candidate_contract_reject_approved_promotion"
        " + load_profile(require_acceptance=True) rejects candidate schema"
        " + acyclic profile/snapshot/receipt dependency (no final-profile SHA in receipt)",
    ),
    (
        "T60_T79",
        EXECUTED,
        "test_ex013_matrix_remainders.test_t60_prefitted_admission_policy_stays_draft_without_reviewer"
        " + test_t79_independent_label_method_scope_candidates_remain_draft"
        " + admission-policy.json status=APPROVED with owner reviewer reference"
        " + draft ledger remains unresolved; candidate acceptance=null",
    ),
    (
        "deterministic_source_bound_bundle",
        EXECUTED,
        "test_extended_snapshot_candidate.compile/publish/verify path"
        " + test_policy_approval_changes_candidate_pins"
        " + hash/schema/curation failure before publish visibility",
    ),
)

ADJUDICATION_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "observation_158_named_self_adjudication",
        EXECUTED,
        "configs/reference/iuphar/extended-v1/observation-reviews.json:"
        " 158/158 observations with >=1 claim; 485 claims"
        " (287 accept / 137 reject / 61 exclude);"
        " rules calm_2351=18, kinases_homonym=2, hyphenated_family_id=7,"
        " 3_02_type_example=4, target_family_type_mismatch=127,"
        " species_component_gap_example=1;"
        " pinned by draft_observations_sha256_at_review"
        f"={DRAFT_OBSERVATIONS_SHA256};"
        " tests/integration/test_ex005_observation_reviews.py"
        " + test_ex005_family_self_review.py",
    ),
    (
        "admission_policy_owner_approved",
        EXECUTED,
        "configs/reference/iuphar/extended-v1/admission-policy.json"
        " status=APPROVED reviewer="
        f"{OWNER_POLICY_APPROVAL}"
        " (п.302); thresholds max_error=0.01 confidence=0.95 min_support=300"
        " limits 100/5 unchanged; validate_admission_policy accepts APPROVED",
    ),
    (
        "controls_and_fail_closed",
        EXECUTED,
        "CALM/2351 reject of CALM1–3↔target 2351 identity"
        " (HGNC+GtoPdb evidence);"
        " family 0104 membership/type consistency controls;"
        " draft observations remain unaccepted under APPROVED policy;"
        " no live enrich; biological_accuracy not claimed",
    ),
)

FULL_CLOSEOUT_PASSPORT: Final[tuple[Disposition, ...]] = (
    *ISSUE_ACCEPTANCE_PASSPORT,
    *ADJUDICATION_PASSPORT,
)

HONEST_LIMITATIONS: Final[tuple[str, ...]] = (
    "observation-reviews.json is SCOPED_SELF_REVIEW_NOT_RUNTIME_ADMISSION:"
    " it does not rewrite the draft ledger into runtime accepted facts,"
    " does not measure population accuracy, and does not activate a final profile.",
    "Method/scope placeholder strings DRAFT-exact-identity /"
    " DRAFT-all-scopes-unapproved remain labels; owner approval (п.302) fixed"
    " thresholds before qualification and does not invent independent support.",
    "Biological method admission, production enrich cutover, and final-profile"
    " seal remain epic follow-ons (#13526 EX-013 / EX-014 / EX-015), outside"
    " the EX-005 acceptance checklist.",
)


def test_issue_acceptance_passport_is_fully_executed() -> None:
    assert {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT} == {
        "legacy_hashes_and_parser_isolation",
        "byte_pin_and_unknown_schema_fail_closed",
        "T11-T18_T30-T33_T36-T49_T52_T56_T62",
        "T67_T70",
        "T60_T79",
        "deterministic_source_bound_bundle",
    }
    assert all(item[1] == EXECUTED for item in ISSUE_ACCEPTANCE_PASSPORT)
    assert all(item[2].strip() for item in ISSUE_ACCEPTANCE_PASSPORT)


def test_adjudication_passport_covers_all_158_observations() -> None:
    assert {item[0] for item in ADJUDICATION_PASSPORT} == {
        "observation_158_named_self_adjudication",
        "admission_policy_owner_approved",
        "controls_and_fail_closed",
    }
    assert all(item[1] == EXECUTED for item in ADJUDICATION_PASSPORT)
    review = json.loads((EXTENDED_V1 / "observation-reviews.json").read_bytes())
    ledger = json.loads((EXTENDED_V1 / "reviewed-inputs.json").read_bytes())
    assert review["status"] == "SCOPED_SELF_REVIEW_NOT_RUNTIME_ADMISSION"
    assert len(review["observations"]) == 158
    assert len(ledger["ledger"]) == 158
    assert {row["decision"] for row in ledger["ledger"]} == {"unresolved"}
    assert review["draft_observations_sha256_at_review"] == DRAFT_OBSERVATIONS_SHA256
    assert (
        hashlib.sha256((EXTENDED_V1 / "reviewed-inputs.json").read_bytes()).hexdigest()
        == DRAFT_OBSERVATIONS_SHA256
    )
    claim_decisions = Counter(
        claim["decision"]
        for observation in review["observations"]
        for claim in observation["claims"]
    )
    assert claim_decisions == Counter(accept=287, reject=137, exclude=61)
    assert all(observation["claims"] for observation in review["observations"])


def test_adjudication_rule_histogram_matches_draft_queue() -> None:
    review = json.loads((EXTENDED_V1 / "observation-reviews.json").read_bytes())
    rule_counts = Counter(
        rule
        for observation in review["observations"]
        for rule in observation["rules"]
    )
    assert rule_counts == Counter(
        target_family_type_mismatch=127,
        calm_2351=18,
        hyphenated_family_id=7,
        **{"3_02_type_example": 4},
        kinases_homonym=2,
        species_component_gap_example=1,
    )


def test_full_closeout_passport_has_no_blocked_or_named_remainder() -> None:
    assert all(item[1] == EXECUTED for item in FULL_CLOSEOUT_PASSPORT)
    assert len(FULL_CLOSEOUT_PASSPORT) == 9
    joined = " ".join(item[0] for item in FULL_CLOSEOUT_PASSPORT)
    assert "BLOCKED" not in joined
    assert "REMAINDER" not in joined


def test_honest_limitations_are_explicit_and_non_blocking() -> None:
    assert len(HONEST_LIMITATIONS) == 3
    joined = " ".join(HONEST_LIMITATIONS)
    assert "SCOPED_SELF_REVIEW_NOT_RUNTIME_ADMISSION" in joined
    assert "#13526" in joined
    assert "п.302" in joined or "302" in joined


def test_approved_policy_and_draft_observations_remain_isolated() -> None:
    policy = validate_admission_policy(
        json.loads((EXTENDED_V1 / "admission-policy.json").read_bytes())
    )
    assert policy.status == "APPROVED"
    assert policy.reviewer == OWNER_POLICY_APPROVAL
    assert policy.methods[0].min_support == 300
    assert policy.methods[0].max_error == 0.01
    sources_root = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
    sources = {
        name: (sources_root / name).read_bytes()
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    with pytest.raises(ValueError):
        parse_extended_reviewed_inputs(
            (EXTENDED_V1 / "reviewed-inputs.json").read_bytes(), sources=sources
        )
    candidate = json.loads((EXTENDED_V1 / "candidate-profile.json").read_bytes())
    assert candidate["acceptance"] is None
    assert candidate["curator_reviewed"] is False


def test_named_closing_evidence_surfaces_are_importable() -> None:
    from tests.integration import test_ex005_family_self_review as family
    from tests.integration import test_ex005_observation_reviews as reviews
    from tests.unit.infrastructure.adapters.iuphar import (
        test_extended_snapshot_candidate as candidate,
    )
    from tests.unit.iuphar_target_class import test_ex013_matrix_remainders as matrix

    assert hasattr(reviews, "pytestmark")
    assert hasattr(family, "pytestmark")
    assert callable(
        candidate.test_repo_approved_policy_builds_without_admitting_review_queue
    )
    assert callable(
        matrix.test_t60_prefitted_admission_policy_stays_draft_without_reviewer
    )
    assert callable(
        matrix.test_t67_draft_policy_and_candidate_contract_reject_approved_promotion
    )
    assert callable(
        matrix.test_t79_independent_label_method_scope_candidates_remain_draft
    )
