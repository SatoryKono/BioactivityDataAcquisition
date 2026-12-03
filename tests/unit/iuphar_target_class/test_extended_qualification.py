"""Synthetic contract tests only: no scientific review or admission evidence."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from iuphar_target_class.extended_qualification import (
    Observation,
    ReportedCount,
    _within_error_limit,
    clopper_pearson_upper,
    evaluate_executed_qualification,
    evaluate_qualification,
    prepare_qualification,
)
from iuphar_target_class.identifier_roles import (
    EXTENDED_POLICY_CAPABILITIES,
    EXTENDED_POLICY_VERSION,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_DRAFT_POLICY = _ROOT / "configs/reference/iuphar/extended-v1/admission-policy.json"


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _write(path: Path, document: object) -> str:
    raw = json.dumps(document, sort_keys=True).encode()
    path.write_bytes(raw)
    return _digest(raw)


def _expected() -> dict[str, object]:
    return {
        "match_status": "not_found",
        "matched_target_id": None,
        "iuphar_class": None,
        "iuphar_annotation_status": "unavailable",
        "decision_status": "not_matched",
        "iuphar_family_name": None,
        "iuphar_family_id": None,
        "family_scope": None,
        "iuphar_type_name": None,
        "iuphar_type_index": None,
        "type_scope": None,
        "accepted_annotation_ids": [],
        "match_methods": [],
    }


@dataclass
class Synthetic:
    root: Path
    policy: dict
    plan: dict
    observations: list[Observation]
    counts: list[ReportedCount]

    def prepare(self):
        policy_path = self.root / "policy.json"
        plan_path = self.root / "plan.json"
        policy_sha = _write(policy_path, self.policy)
        self.plan["policy_sha256"] = policy_sha
        plan_sha = _write(plan_path, self.plan)
        return prepare_qualification(
            plan_path, plan_sha, policy_path=policy_path, policy_sha256=policy_sha
        )


def _synthetic(root: Path, support: int = 2) -> Synthetic:
    source = b"Synthetic test only: this is not biological evidence."
    (root / "synthetic-proof.txt").write_bytes(source)
    ref = {"path": "synthetic-proof.txt", "sha256": _digest(source)}
    capabilities = sorted(EXTENDED_POLICY_CAPABILITIES)
    methods = [f"synthetic-{name}" for name in capabilities]
    policy = {
        "schema": "bioetl_iuphar_admission_policy",
        "schema_version": 1,
        "status": "APPROVED",  # A fixture label, not real approval.
        "reviewer": "synthetic reviewer",
        "limits": {"max_records": 100, "max_candidates": 5},
        "methods": [
            {
                "name": name,
                "scopes": ["synthetic-scope"],
                "max_error": 0.01,
                "confidence": 0.95,
                "min_support": 300,
                "statistical_method": "one-sided Clopper-Pearson upper confidence bound",
            }
            for name in methods
        ],
    }
    strata = [
        {
            "stratum_id": f"stratum-{index}",
            "method": method,
            "scope": "synthetic-scope",
            "capabilities": [capabilities[index]],
            "source_references": [copy.deepcopy(ref)],
        }
        for index, method in enumerate(methods)
    ]
    cases = []
    observations = []
    for index, method in enumerate(methods):
        for number in range(support):
            case_id = f"case-{index}-{number}"
            expected = _expected()
            cases.append(
                {
                    "case_id": case_id,
                    "independence_id": f"unit-{index}-{number}",
                    "stratum_id": f"stratum-{index}",
                    "expected": expected,
                    "source_references": [copy.deepcopy(ref)],
                }
            )
            observations.append(
                Observation(case_id, method, "synthetic-scope", copy.deepcopy(expected))
            )
    excluded = {
        "case_id": "excluded-1",
        "rule_id": "synthetic-rule",
        "reason": "synthetic exclusion reason",
        "source_references": [copy.deepcopy(ref)],
    }
    plan = {
        "artifact": "bioetl_iuphar_extended_qualification_plan",
        "schema_version": 1,
        "policy_sha256": "filled at prepare",
        "matching_policy_version": EXTENDED_POLICY_VERSION,
        "snapshot_id": "synthetic-fixture",
        "snapshot_manifest_sha256": "a" * 64,
        "stage0_manifest_sha256": "b" * 64,
        "reviewer": "synthetic reviewer",
        "approval_reference": "synthetic approval, not real",
        "sampling_design": "synthetic sample, not real",
        "independence_rationale": "synthetic units, not real",
        "limitations": ["software fixture only"],
        "protocol_references": [copy.deepcopy(ref)],
        "multiplicity": "bonferroni",
        "error_definition": "any_expected_field_mismatch",
        "denominator_definition": "all_nonexcluded_cases_per_stratum",
        "universe_case_ids": [case["case_id"] for case in cases] + ["excluded-1"],
        "strata": strata,
        "exclusion_rules": [
            {
                "rule_id": "synthetic-rule",
                "reason": "synthetic rule reason",
                "source_references": [copy.deepcopy(ref)],
            }
        ],
        "exclusions": [excluded],
        "cases": cases,
    }
    return Synthetic(
        root,
        policy,
        plan,
        observations,
        [ReportedCount(f"stratum-{i}", 0, support) for i in range(len(methods))],
    )


def test_executed_batch_counts_are_derived_without_granting_admission(
    tmp_path: Path,
) -> None:
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import RawTargetRow, RunProvenance
    from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
    from iuphar_target_class.reference_annotations import ExactScopeReference
    from iuphar_target_class.reference_catalog import Limits, ReferenceCatalog

    data = _synthetic(tmp_path)
    expected = {
        **_expected(),
        "match_status": "matched",
        "matched_target_id": "1",
        "iuphar_annotation_status": "not_available",
        "decision_status": "unresolved",
        "match_methods": ["explicit_target_id"],
    }
    for case in data.plan["cases"]:
        case["expected"] = expected.copy()
    data.plan["cases"][0]["expected"] = {
        **_expected(),
        "match_status": None,
        "iuphar_annotation_status": None,
        "decision_status": None,
        "input_validation_status": "invalid_input",
    }
    plan = data.prepare()
    reference = ExactScopeReference(
        "synthetic-fixture",
        "synthetic",
        ReferenceCatalog((), (), (), (), (), (), Limits(100, 5)),
        (),
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="synthetic-fixture",
        mapping_version="synthetic",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P12345",), None, None, "9606", ("Example",), ()),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    provenance = RunProvenance(
        "synthetic-fixture",
        "n",
        "r",
        "3.3.0",
        "frozen",
        "frozen",
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    rows = tuple(
        RawTargetRow(
            case_id,
            {"target_id": "1", "organism": "9606"},
            "small_molecule" if case_id == "case-0-0" else "protein",
        )
        for case_id in data.plan["universe_case_ids"]
    )
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id="actual",
        extended_reference=reference,
    )
    kwargs = {
        "snapshot_manifest_sha256": "a" * 64,
        "stage0_manifest_sha256": "b" * 64,
        "provenance": provenance,
        "run_id": "actual",
    }
    result = evaluate_executed_qualification(plan, batch, **kwargs)
    assert [(item.errors, item.denominator) for item in result.strata] == [(0, 2)] * 4
    assert not result.statistical_checks_passed
    assert not result.production_admission
    assert not result.biological_accuracy_accepted

    first = batch.rows[0]
    changed = replace(first, result=replace(first.result, matched_target_id="wrong"))
    changed_batch = replace(batch, rows=(changed, *batch.rows[1:]))
    result = evaluate_executed_qualification(plan, changed_batch, **kwargs)
    assert result.strata[0].errors == 1
    with pytest.raises(ValueError, match="frozen execution pins"):
        evaluate_executed_qualification(
            plan, batch, **{**kwargs, "stage0_manifest_sha256": "c" * 64}
        )
    with pytest.raises(ValueError, match="case universe"):
        evaluate_executed_qualification(
            plan, replace(batch, rows=batch.rows[:-1]), **kwargs
        )
    with pytest.raises(ValueError, match="another run"):
        evaluate_executed_qualification(plan, batch, **{**kwargs, "run_id": "other"})


def test_synthetic_full_support_is_not_admission(tmp_path: Path) -> None:
    data = _synthetic(tmp_path, support=440)
    plan = data.prepare()
    result = evaluate_qualification(plan, data.observations, data.counts)
    assert result.statistical_checks_passed
    assert result.production_admission is False
    assert result.biological_accuracy_accepted is False
    assert result.plan_sha256 == plan.plan_sha256
    assert result.per_stratum_alpha == pytest.approx(0.0125)
    assert set(plan.excluded_ids) == {"excluded-1"}
    assert all(s.denominator == 440 and s.errors == 0 for s in result.strata)
    assert all(s.upper_bound < 0.01 for s in result.strata)
    assert {
        cap for s in result.strata for cap in s.capabilities
    } == EXTENDED_POLICY_CAPABILITIES


@pytest.mark.parametrize("support", [2, 299, 300, 436])
def test_insufficient_support_or_multiplicity_is_not_success(
    tmp_path: Path, support: int
) -> None:
    data = _synthetic(tmp_path, support=support)
    result = evaluate_qualification(data.prepare(), data.observations, data.counts)
    assert result.statistical_checks_passed is False
    assert all(s.sufficient_support == (support >= 300) for s in result.strata)
    assert all(s.upper_bound > 0.01 for s in result.strata)


def test_first_four_strata_zero_error_support_that_meets_bound(tmp_path: Path) -> None:
    data = _synthetic(tmp_path, support=437)
    result = evaluate_qualification(data.prepare(), data.observations, data.counts)
    assert all(s.within_error_limit for s in result.strata)
    assert result.statistical_checks_passed
    assert not result.production_admission


def test_mismatches_are_errors_and_reported_counts_are_verified(tmp_path: Path) -> None:
    data = _synthetic(tmp_path, support=440)
    plan = data.prepare()
    changed = dict(
        data.observations[0].values, match_status="matched", matched_target_id="x"
    )
    data.observations[0] = replace(data.observations[0], values=changed)
    with pytest.raises(ValueError, match="numerator/denominator"):
        evaluate_qualification(plan, data.observations, data.counts)
    data.counts[0] = ReportedCount("stratum-0", 1, 440)
    result = evaluate_qualification(plan, data.observations, data.counts)
    assert result.strata[0].errors == 1  # Two field mismatches are one case error.
    assert result.strata[0].upper_bound > 0.01
    assert not result.statistical_checks_passed


@pytest.mark.parametrize(
    "mode", ["missing", "duplicate", "excluded", "scope", "method", "fields"]
)
def test_observation_contract_rejects_bad_execution(tmp_path: Path, mode: str) -> None:
    data = _synthetic(tmp_path)
    plan = data.prepare()
    observations = data.observations[:]
    if mode == "missing":
        observations.pop()
    elif mode == "duplicate":
        observations.append(observations[0])
    elif mode == "excluded":
        observations.append(replace(observations[0], case_id="excluded-1"))
    elif mode == "scope":
        observations[0] = replace(observations[0], scope="different-scope")
    elif mode == "method":
        observations[0] = replace(observations[0], method="different-method")
    else:
        observations[0] = replace(observations[0], values={})
    with pytest.raises(ValueError):
        evaluate_qualification(plan, observations, data.counts)


@pytest.mark.parametrize(
    "mode",
    ["wrong_denominator", "wrong_errors", "duplicate", "missing", "extra", "bool"],
)
def test_reported_counts_cannot_rewrite_row_counts(tmp_path: Path, mode: str) -> None:
    data = _synthetic(tmp_path)
    plan = data.prepare()
    counts = data.counts[:]
    if mode == "wrong_denominator":
        counts[0] = replace(counts[0], denominator=3)
    elif mode == "wrong_errors":
        counts[0] = replace(counts[0], errors=1)
    elif mode == "duplicate":
        counts.append(counts[0])
    elif mode == "missing":
        counts.pop()
    elif mode == "extra":
        counts.append(ReportedCount("extra", 0, 0))
    else:
        counts[0] = replace(counts[0], errors=False)
    with pytest.raises(ValueError):
        evaluate_qualification(plan, data.observations, counts)


@pytest.mark.parametrize(
    "mode",
    [
        "missing",
        "duplicate_case",
        "duplicate_universe",
        "duplicate_unit",
        "overlap",
        "unknown_stratum",
    ],
)
def test_plan_partitions_every_considered_identity(tmp_path: Path, mode: str) -> None:
    data = _synthetic(tmp_path)
    if mode == "missing":
        data.plan["universe_case_ids"].append("missing-case")
    elif mode == "duplicate_case":
        data.plan["cases"].append(copy.deepcopy(data.plan["cases"][0]))
    elif mode == "duplicate_universe":
        data.plan["universe_case_ids"].append(data.plan["universe_case_ids"][0])
    elif mode == "duplicate_unit":
        data.plan["cases"][1]["independence_id"] = data.plan["cases"][0][
            "independence_id"
        ]
    elif mode == "overlap":
        data.plan["exclusions"][0]["case_id"] = data.plan["cases"][0]["case_id"]
    else:
        data.plan["cases"][0]["stratum_id"] = "unknown"
    with pytest.raises(ValueError):
        data.prepare()


@pytest.mark.parametrize(
    "mode",
    [
        "unknown_scope",
        "omitted_stratum",
        "duplicate_stratum",
        "missing_capability",
        "unknown_capability",
        "duplicate_capability",
        "missing_stratum_proof",
    ],
)
def test_strata_and_capabilities_must_match_policy(tmp_path: Path, mode: str) -> None:
    data = _synthetic(tmp_path)
    if mode == "unknown_scope":
        data.plan["strata"][0]["scope"] = "other"
    elif mode == "omitted_stratum":
        data.plan["strata"].pop()
    elif mode == "duplicate_stratum":
        data.plan["strata"].append(copy.deepcopy(data.plan["strata"][0]))
    elif mode == "missing_capability":
        data.plan["strata"][0]["capabilities"] = data.plan["strata"][1]["capabilities"]
    elif mode == "unknown_capability":
        data.plan["strata"][0]["capabilities"] = ["unknown"]
    elif mode == "missing_stratum_proof":
        data.plan["strata"][0]["source_references"] = []
    else:
        data.plan["strata"][0]["capabilities"] *= 2
    with pytest.raises(ValueError):
        data.prepare()


@pytest.mark.parametrize("mode", ["undefined", "no_reason", "no_proof", "duplicate"])
def test_exclusions_require_frozen_rules_reasons_and_sources(
    tmp_path: Path, mode: str
) -> None:
    data = _synthetic(tmp_path)
    if mode == "undefined":
        data.plan["exclusions"][0]["rule_id"] = "unknown"
    elif mode == "no_reason":
        data.plan["exclusions"][0]["reason"] = " "
    elif mode == "no_proof":
        data.plan["exclusion_rules"][0]["source_references"] = []
    else:
        data.plan["exclusions"].append(copy.deepcopy(data.plan["exclusions"][0]))
    with pytest.raises(ValueError):
        data.prepare()


@pytest.mark.parametrize(
    "mode", ["hash", "traversal", "missing", "expected", "malformed_pair"]
)
def test_case_expectations_and_source_references_are_checked(
    tmp_path: Path, mode: str
) -> None:
    data = _synthetic(tmp_path)
    case = data.plan["cases"][0]
    if mode == "hash":
        case["source_references"][0]["sha256"] = "0" * 64
    elif mode == "traversal":
        case["source_references"][0]["path"] = "../outside"
    elif mode == "missing":
        case["source_references"] = []
    elif mode == "expected":
        del case["expected"]["match_status"]
    else:
        case["expected"]["iuphar_family_name"] = "unpaired"
    with pytest.raises(ValueError):
        data.prepare()


@pytest.mark.parametrize(
    "field,value",
    [
        ("min_support", 299),
        ("max_error", 0.02),
        ("confidence", 0.9),
        ("statistical_method", "normal approximation"),
    ],
)
def test_policy_thresholds_cannot_be_weakened(
    tmp_path: Path, field: str, value: object
) -> None:
    data = _synthetic(tmp_path)
    data.policy["methods"][0][field] = value
    with pytest.raises(ValueError, match="approved support"):
        data.prepare()


@pytest.mark.parametrize("key,value", [("max_records", 101), ("max_candidates", 6)])
def test_policy_resource_limits_cannot_be_weakened(
    tmp_path: Path, key: str, value: int
) -> None:
    data = _synthetic(tmp_path)
    data.policy["limits"][key] = value
    with pytest.raises(ValueError, match="invalid policy limits"):
        data.prepare()


@pytest.mark.parametrize(
    "limit,accepted",
    [(b"0.009999999999999999999", True), (b"0.010000000000000000001", False)],
)
def test_policy_decimal_threshold_is_not_rounded(
    tmp_path: Path, limit: bytes, accepted: bool
) -> None:
    data = _synthetic(tmp_path)
    raw = (
        json.dumps(data.policy, sort_keys=True)
        .encode()
        .replace(b'"max_error": 0.01', b'"max_error": ' + limit, 1)
    )
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(raw)
    data.plan["policy_sha256"] = _digest(raw)
    plan_path = tmp_path / "plan.json"
    plan_sha = _write(plan_path, data.plan)
    if not accepted:
        with pytest.raises(ValueError, match="approved support"):
            prepare_qualification(
                plan_path, plan_sha, policy_path=policy_path, policy_sha256=_digest(raw)
            )
    else:
        plan = prepare_qualification(
            plan_path, plan_sha, policy_path=policy_path, policy_sha256=_digest(raw)
        )
        assert plan.strata[0].max_error == Decimal(limit.decode())


def test_real_draft_policy_and_missing_plan_fail_closed(tmp_path: Path) -> None:
    raw = _DRAFT_POLICY.read_bytes()
    with pytest.raises(ValueError, match="DRAFT"):
        prepare_qualification(
            tmp_path / "nonexistent-plan.json",
            "0" * 64,
            policy_path=_DRAFT_POLICY,
            policy_sha256=_digest(raw),
        )


@pytest.mark.parametrize("target", ["source", "policy", "plan", "prepared"])
def test_mutated_inputs_or_prepared_state_are_rejected(
    tmp_path: Path, target: str
) -> None:
    data = _synthetic(tmp_path)
    plan = data.prepare()
    if target == "source":
        (tmp_path / "synthetic-proof.txt").write_bytes(b"tampered")
    elif target == "policy":
        (tmp_path / "policy.json").write_bytes(b"tampered")
    elif target == "plan":
        (tmp_path / "plan.json").write_bytes(b"tampered")
    else:
        plan = replace(plan, cases=())
    with pytest.raises(ValueError):
        evaluate_qualification(plan, data.observations, data.counts)


def test_clopper_pearson_limits_and_exact_binomial_inversion() -> None:
    assert clopper_pearson_upper(0, 300, 0.05) == pytest.approx(0.00993608, abs=1e-8)
    assert clopper_pearson_upper(0, 1, 0.05) == pytest.approx(0.95)
    assert clopper_pearson_upper(1, 1, 0.05) == 1
    for errors, total, alpha in [(1, 10, 0.05), (2, 300, 0.0125), (99, 100, 0.05)]:
        p = clopper_pearson_upper(errors, total, alpha)
        cdf = math.fsum(
            math.comb(total, k) * p**k * (1 - p) ** (total - k)
            for k in range(errors + 1)
        )
        assert cdf == pytest.approx(alpha, rel=2e-11, abs=1e-14)
    assert clopper_pearson_upper(0, 300, 0.0125) > clopper_pearson_upper(0, 300, 0.05)
    assert clopper_pearson_upper(2, 440, 0.0125) > clopper_pearson_upper(1, 440, 0.0125)


def test_exact_threshold_comparison_includes_equality() -> None:
    assert _within_error_limit(0, 1, 1, Decimal("0.95"))
    assert not _within_error_limit(0, 1, 1, Decimal("0.94999999999999999999"))
    assert _within_error_limit(0, 1, 1, Decimal("0.95000000000000000001"))


def test_exact_threshold_comparison_agrees_with_independent_rational_sum() -> None:
    for limit in (Decimal("0.01"), Decimal("0.2"), Decimal("0.8")):
        p = Fraction(limit)
        for total in range(1, 16):
            for errors in range(total + 1):
                cdf = sum(
                    math.comb(total, k) * p**k * (1 - p) ** (total - k)
                    for k in range(errors + 1)
                )
                for families in (1, 2, 4):
                    assert _within_error_limit(errors, total, families, limit) == (
                        cdf <= Fraction(1, 20 * families)
                    )


@pytest.mark.parametrize(
    "errors,total,alpha",
    [
        (-1, 1, 0.05),
        (2, 1, 0.05),
        (0, 0, 0.05),
        (True, 10, 0.05),
        (0, 10, 0),
        (0, 10, float("nan")),
        (0, 10, 1),
    ],
)
def test_clopper_pearson_rejects_invalid_counts(
    errors: int, total: int, alpha: float
) -> None:
    with pytest.raises(ValueError):
        clopper_pearson_upper(errors, total, alpha)
