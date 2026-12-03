"""Validate a frozen V33 qualification experiment, not production admission.

``prepare_qualification`` must be called before classifier execution, using
externally pinned policy and plan bytes. ``evaluate_qualification`` consumes
the producer's actual row projections and independently reported counts. The
caller must authenticate the pins and prove their pre-run existence, the
population, sampling/independence, adjudications, execution and output binding;
hashes and this validator alone prove none of those things. In particular, its
result is deliberately not an acceptance receipt and releases no capabilities.
The method/scope on an observation and a stratum's capability mapping are
producer/reviewer declarations: equality and source hashes do not prove that
the stated method actually ran or that the mapping is scientifically valid.

The plan declares every policy method/scope, a disjoint case partition, fixed
expectations and exclusion rules. Each stratum maps to one or more capabilities.
Every expected-field mismatch counts as one case error. Excluded cases are not
in the denominator. Bonferroni covers *all* declared strata, including those
that fail or have inadequate support; no post-run selection is permitted.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, cast

from .identifier_roles import EXTENDED_POLICY_CAPABILITIES, EXTENDED_POLICY_VERSION
from .models import EXTENDED_RESULT_FIELDS
from .reference_coverage import EXTENDED_REFERENCE_FIELDS, REQUIRED_REFERENCE_FIELDS
from .stage0.io import sha256_file

if TYPE_CHECKING:
    from .models import RunProvenance
    from .pipeline import BatchResult

_METHOD = "one-sided clopper-pearson upper confidence bound"
_DENOMINATOR = "all_nonexcluded_cases_per_stratum"
_ERROR = "any_expected_field_mismatch"
_REQUIRED_EXPECTED = (
    REQUIRED_REFERENCE_FIELDS | EXTENDED_RESULT_FIELDS | {"match_methods"}
)


@dataclass(frozen=True, slots=True)
class Observation:
    """Producer-projected classifier output for one previously frozen case."""

    case_id: str
    method: str
    scope: str
    values: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ReportedCount:
    """Producer's independent assertion, checked against row-derived counts."""

    stratum_id: str
    errors: int
    denominator: int


@dataclass(frozen=True, slots=True)
class _Stratum:
    stratum_id: str
    method: str
    scope: str
    capabilities: tuple[str, ...]
    min_support: int
    max_error: Decimal


@dataclass(frozen=True, slots=True)
class _Case:
    case_id: str
    stratum_id: str
    expected_json: bytes


@dataclass(frozen=True, slots=True)
class PreparedQualification:
    """Validated frozen inputs; this is neither a review nor an admission."""

    plan_path: Path
    plan_sha256: str
    policy_path: Path
    policy_sha256: str
    snapshot_id: str
    snapshot_manifest_sha256: str
    stage0_manifest_sha256: str
    strata: tuple[_Stratum, ...]
    cases: tuple[_Case, ...]
    excluded_ids: tuple[str, ...]
    source_references: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class StratumEvaluation:
    """Case-derived counts and the simultaneous one-sided upper bound."""

    stratum_id: str
    method: str
    scope: str
    capabilities: tuple[str, ...]
    errors: int
    denominator: int
    upper_bound: float
    sufficient_support: bool
    within_error_limit: bool


@dataclass(frozen=True, slots=True)
class QualificationEvaluation:
    """Bounded numerical check, never an acceptance or activation receipt."""

    plan_sha256: str
    policy_sha256: str
    familywise_confidence: float
    per_stratum_alpha: float
    strata: tuple[StratumEvaluation, ...]
    statistical_checks_passed: bool
    production_admission: bool = False
    biological_accuracy_accepted: bool = False


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "[...]" in value:
        raise ValueError(f"{label} must be explicit nonblank text")
    return value


def _identifier(value: object, label: str) -> str:
    text = _text(value, label)
    if text != text.strip() or "draft" in text.lower() or "unapproved" in text.lower():
        raise ValueError(f"{label} must not be a placeholder")
    return text


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise ValueError(f"{label} must be an object")
    return cast("Mapping[str, object]", value)


def _list(value: object, label: str, *, nonempty: bool = False) -> list[object]:
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(
            f"{label} must be an explicit {'nonempty ' if nonempty else ''}list"
        )
    return value


def _strings(value: object, label: str, *, nonempty: bool = False) -> tuple[str, ...]:
    result = tuple(
        _identifier(item, label) for item in _list(value, label, nonempty=nonempty)
    )
    if len(result) != len(set(result)):
        raise ValueError(f"duplicate {label}")
    return result


def _sha(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected a lowercase SHA-256 pin")
    return value


def _object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_pinned(path: Path, digest: str) -> Mapping[str, object]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _sha(digest):
        raise ValueError("pinned document digest mismatch")
    try:
        document = json.loads(
            raw,
            object_pairs_hook=_object_pairs,
            parse_float=Decimal,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid pinned JSON document") from exc
    return _mapping(document, "pinned document")


def _source_refs(value: object) -> tuple[tuple[str, str], ...]:
    refs = []
    for item in _list(value, "source references", nonempty=True):
        ref = _mapping(item, "source reference")
        if set(ref) != {"path", "sha256"}:
            raise ValueError("source reference needs path and SHA-256")
        name = _text(ref["path"], "source path")
        path = Path(name)
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {".", ".."} for part in path.parts)
            or any(part.lower().startswith(".env") for part in path.parts)
        ):
            raise ValueError("source path must be confined to the plan root")
        refs.append((name, _sha(ref["sha256"])))
    if len(refs) != len(set(refs)):
        raise ValueError("duplicate source reference")
    return tuple(refs)


def _verify_sources(root: Path, refs: Sequence[tuple[str, str]]) -> None:
    for name, digest in set(refs):
        if sha256_file(root / name, root=root) != digest:
            raise ValueError(f"source digest mismatch: {name}")


def _policy_strata(
    policy: Mapping[str, object],
) -> dict[tuple[str, str], tuple[int, Decimal]]:
    if (
        set(policy)
        != {"schema", "schema_version", "status", "reviewer", "methods", "limits"}
        or policy.get("schema") != "bioetl_iuphar_admission_policy"
        or type(policy.get("schema_version")) is not int
        or policy.get("schema_version") != 1
        or policy.get("status") != "APPROVED"
    ):
        raise ValueError(
            "an approved, versioned policy is required; DRAFT is not admission"
        )
    _identifier(policy.get("reviewer"), "policy reviewer")
    limits = _mapping(policy.get("limits"), "policy limits")
    ceilings = {"max_records": 100, "max_candidates": 5}
    if set(limits) != set(ceilings) or any(
        not isinstance(value, int)
        or isinstance(value, bool)
        or not 1 <= value <= ceilings[key]
        for key, value in limits.items()
    ):
        raise ValueError("invalid policy limits")
    strata: dict[tuple[str, str], tuple[int, Decimal]] = {}
    names: set[str] = set()
    for raw in _list(policy.get("methods"), "policy methods", nonempty=True):
        method = _mapping(raw, "policy method")
        if set(method) != {
            "name",
            "scopes",
            "min_support",
            "max_error",
            "confidence",
            "statistical_method",
        }:
            raise ValueError("invalid policy method fields")
        name = _identifier(method.get("name"), "policy method")
        if name in names:
            raise ValueError("duplicate policy method")
        names.add(name)
        support = method.get("min_support")
        error = method.get("max_error")
        confidence = method.get("confidence")
        if (
            type(support) is not int
            or support < 300
            or not isinstance(error, (int, Decimal))
            or isinstance(error, bool)
            or not 0 < error <= Decimal("0.01")
            or not isinstance(confidence, (int, Decimal))
            or isinstance(confidence, bool)
            or confidence != Decimal("0.95")
            or not isinstance(method.get("statistical_method"), str)
            or cast("str", method["statistical_method"]).casefold() != _METHOD
        ):
            raise ValueError(
                "policy must use the approved support, error and CP bounds"
            )
        for scope in _strings(method.get("scopes"), "policy scope", nonempty=True):
            strata[name, scope] = (support, Decimal(error))
    return strata


def _plan_strata(
    value: object,
    policy: Mapping[tuple[str, str], tuple[int, Decimal]],
    refs: list[tuple[str, str]],
) -> tuple[_Stratum, ...]:
    result = []
    ids: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    capabilities: set[str] = set()
    for raw in _list(value, "strata", nonempty=True):
        item = _mapping(raw, "stratum")
        key = (
            _identifier(item.get("method"), "method"),
            _identifier(item.get("scope"), "scope"),
        )
        stratum_id = _identifier(item.get("stratum_id"), "stratum ID")
        caps = _strings(item.get("capabilities"), "capabilities", nonempty=True)
        if stratum_id in ids or key in pairs or key not in policy:
            raise ValueError("duplicate or unapproved method/scope stratum")
        if not set(caps) <= EXTENDED_POLICY_CAPABILITIES:
            raise ValueError("unknown extended capability")
        refs.extend(_source_refs(item.get("source_references")))
        ids.add(stratum_id)
        pairs.add(key)
        capabilities.update(caps)
        support, error = policy[key]
        result.append(_Stratum(stratum_id, *key, caps, support, error))
    if pairs != set(policy) or capabilities != EXTENDED_POLICY_CAPABILITIES:
        raise ValueError("all policy strata and extended capabilities must be declared")
    return tuple(result)


def _expected_bytes(value: object) -> bytes:
    expected = _mapping(value, "expected outcomes")
    if not _REQUIRED_EXPECTED <= set(expected) <= EXTENDED_REFERENCE_FIELDS:
        raise ValueError(
            "case needs all required V33 expected fields and no unsupported fields"
        )
    for field in ("match_status", "iuphar_annotation_status", "decision_status"):
        if expected[field] is not None:
            _identifier(expected[field], field)
    for field in set(expected) - {
        "accepted_annotation_ids",
        "match_methods",
        "conflict_codes",
    }:
        if expected[field] is not None and not isinstance(expected[field], str):
            raise ValueError(f"{field} must be a string or null")
    annotations = _strings(expected["accepted_annotation_ids"], "annotation IDs")
    _strings(expected["match_methods"], "match methods")
    if "conflict_codes" in expected:
        _strings(expected["conflict_codes"], "conflict codes")
    populated = []
    for fields in (
        ("iuphar_family_name", "iuphar_family_id", "family_scope"),
        ("iuphar_type_name", "iuphar_type_index", "type_scope"),
    ):
        values = [expected[field] for field in fields]
        if any(value is not None for value in values):
            for item in values:
                _identifier(item, "annotation pair and scope")
            populated.append(True)
        else:
            populated.append(False)
    if bool(annotations) != any(populated) or (
        any(populated) and expected["match_status"] != "matched"
    ):
        raise ValueError("annotation IDs, scopes and match status are inconsistent")
    return _json_bytes(expected)


def _json_bytes(value: object) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("outcomes must contain finite JSON values") from exc


def prepare_qualification(
    plan_path: Path, plan_sha256: str, *, policy_path: Path, policy_sha256: str
) -> PreparedQualification:
    """Validate and freeze the pinned pre-run plan and all source-file hashes.

    The schema-1 JSON plan contains ``policy_sha256``,
    ``matching_policy_version``, ``snapshot_id``, ``snapshot_manifest_sha256``,
    ``stage0_manifest_sha256``, ``reviewer``, ``approval_reference``,
    ``sampling_design``, ``independence_rationale``, ``limitations`` and
    ``protocol_references``. Its fixed definitions are ``multiplicity`` =
    ``bonferroni``, ``error_definition`` = ``any_expected_field_mismatch``,
    and ``denominator_definition`` = ``all_nonexcluded_cases_per_stratum``.

    ``universe_case_ids`` is partitioned by ``cases`` and ``exclusions``.
    Each case has ``case_id``, unique ``independence_id``, ``stratum_id``,
    ``expected`` V33 fields, and ``source_references``. Each stratum has
    ``stratum_id``, ``method``, ``scope``, ``capabilities`` and
    ``source_references``. Each exclusion names ``case_id``, ``rule_id``,
    ``reason`` and ``source_references``; every ``exclusion_rules`` entry
    defines that rule, its reason and its own references. References have
    ``path`` and ``sha256`` and must be confined to the plan directory.

    The policy is schema 1 with APPROVED status and explicit, non-placeholder
    methods/scopes. The producer must authenticate and preserve both pins before
    execution and verify all facts described in the module-level trust boundary.
    On platforms without confined descriptor hashing, source checks fail closed.
    """
    plan_path, policy_path = plan_path.resolve(), policy_path.resolve()
    policy = _policy_strata(_read_pinned(policy_path, policy_sha256))
    plan = _read_pinned(plan_path, plan_sha256)
    if (
        plan.get("artifact") != "bioetl_iuphar_extended_qualification_plan"
        or type(plan.get("schema_version")) is not int
        or plan.get("schema_version") != 1
        or plan.get("policy_sha256") != policy_sha256
        or plan.get("matching_policy_version") != EXTENDED_POLICY_VERSION
        or plan.get("multiplicity") != "bonferroni"
        or plan.get("error_definition") != _ERROR
        or plan.get("denominator_definition") != _DENOMINATOR
    ):
        raise ValueError("missing or inconsistent frozen qualification protocol")
    snapshot_id = _identifier(plan.get("snapshot_id"), "snapshot ID")
    snapshot_sha256 = _sha(plan.get("snapshot_manifest_sha256"))
    stage0_sha256 = _sha(plan.get("stage0_manifest_sha256"))
    for name in (
        "reviewer",
        "approval_reference",
        "sampling_design",
        "independence_rationale",
    ):
        _text(plan.get(name), name)
    _strings(plan.get("limitations"), "limitations", nonempty=True)
    refs = list(_source_refs(plan.get("protocol_references")))
    strata = _plan_strata(plan.get("strata"), policy, refs)
    stratum_ids = {item.stratum_id for item in strata}
    universe = set(
        _strings(plan.get("universe_case_ids"), "universe case IDs", nonempty=True)
    )

    rules: set[str] = set()
    for raw in _list(plan.get("exclusion_rules"), "exclusion rules"):
        item = _mapping(raw, "exclusion rule")
        rule = _identifier(item.get("rule_id"), "exclusion rule")
        if rule in rules:
            raise ValueError("duplicate exclusion rule")
        rules.add(rule)
        _text(item.get("reason"), "exclusion rule reason")
        refs.extend(_source_refs(item.get("source_references")))

    excluded: set[str] = set()
    for raw in _list(plan.get("exclusions"), "exclusions"):
        item = _mapping(raw, "exclusion")
        case_id = _identifier(item.get("case_id"), "excluded case ID")
        if case_id in excluded or item.get("rule_id") not in rules:
            raise ValueError("duplicate exclusion or undefined exclusion rule")
        excluded.add(case_id)
        _text(item.get("reason"), "exclusion reason")
        refs.extend(_source_refs(item.get("source_references")))

    cases: list[_Case] = []
    included: set[str] = set()
    independence: set[str] = set()
    populated_strata: set[str] = set()
    for raw in _list(plan.get("cases"), "cases", nonempty=True):
        item = _mapping(raw, "case")
        case_id = _identifier(item.get("case_id"), "case ID")
        stratum = _identifier(item.get("stratum_id"), "stratum ID")
        unit = _identifier(item.get("independence_id"), "independence ID")
        if case_id in included or unit in independence or stratum not in stratum_ids:
            raise ValueError("duplicate case or independence ID, or unknown stratum")
        included.add(case_id)
        independence.add(unit)
        populated_strata.add(stratum)
        refs.extend(_source_refs(item.get("source_references")))
        cases.append(_Case(case_id, stratum, _expected_bytes(item.get("expected"))))
    if included & excluded or included | excluded != universe:
        raise ValueError(
            "included and excluded cases must partition the declared universe"
        )
    if populated_strata != stratum_ids:
        raise ValueError("every declared stratum requires cases")
    _verify_sources(plan_path.parent, refs)
    return PreparedQualification(
        plan_path,
        plan_sha256,
        policy_path,
        policy_sha256,
        snapshot_id,
        snapshot_sha256,
        stage0_sha256,
        strata,
        tuple(cases),
        tuple(sorted(excluded)),
        tuple(sorted(set(refs))),
    )


def clopper_pearson_upper(errors: int, denominator: int, alpha: float) -> float:
    """One-sided exact binomial upper limit, inverted with stable log sums.

    This assumes independent Bernoulli cases with a common error probability;
    neither the calculation nor distinct case IDs establish that assumption.
    """
    if (
        type(errors) is not int
        or type(denominator) is not int
        or denominator <= 0
        or not 0 <= errors <= denominator
        or type(alpha) not in {int, float}
        or not 0 < alpha < 1
    ):
        raise ValueError("invalid binomial counts or one-sided alpha")
    if errors == denominator:
        return 1.0
    if errors == 0:
        return -math.expm1(math.log(alpha) / denominator)
    log_alpha = math.log(alpha)
    lo, hi = 0.0, 1.0
    for _ in range(64):
        mid = (lo + hi) / 2
        if mid in (lo, hi):
            break
        log_p, log_q = math.log(mid), math.log1p(-mid)
        term = denominator * log_q
        terms = [term]
        for k in range(errors):
            term += math.log(denominator - k) - math.log(k + 1) + log_p - log_q
            terms.append(term)
        largest = max(terms)
        log_cdf = largest + math.log(math.fsum(math.exp(t - largest) for t in terms))
        if log_cdf > log_alpha:
            lo = mid
        else:
            hi = mid
    return min(1.0, math.nextafter(hi, 1.0))


def _within_error_limit(errors: int, total: int, families: int, limit: Decimal) -> bool:
    """Compare the binomial tail at the limit exactly, including equality.

    CP upper <= limit iff P(X <= errors | p=limit) <= 0.05/families.
    Integer arithmetic avoids making a statistical decision from a rounded bound.
    """
    probability = Fraction(limit)
    a, d = int(probability.numerator), int(probability.denominator)
    b = d - a
    term = b**total
    cumulative = term
    for k in range(errors):
        term = term * (total - k) * a // ((k + 1) * b)
        cumulative += term
    return bool(cumulative * (20 * families) <= d**total)


def evaluate_qualification(
    plan: PreparedQualification,
    observations: Sequence[Observation],
    reported_counts: Sequence[ReportedCount],
) -> QualificationEvaluation:
    """Compare executed projections and verify counts; return no admission."""
    reloaded = prepare_qualification(
        plan.plan_path,
        plan.plan_sha256,
        policy_path=plan.policy_path,
        policy_sha256=plan.policy_sha256,
    )
    if reloaded != plan:
        raise ValueError("prepared plan differs from the pinned documents")
    strata = {item.stratum_id: item for item in plan.strata}
    cases = {item.case_id: item for item in plan.cases}
    counts = {key: [0, 0] for key in strata}
    seen: set[str] = set()
    for observation in observations:
        if not isinstance(observation, Observation) or observation.case_id in seen:
            raise ValueError("duplicate or invalid observation")
        case = cases.get(observation.case_id)
        if case is None:
            raise ValueError("observation is not an included case")
        seen.add(observation.case_id)
        stratum = strata[case.stratum_id]
        if (observation.method, observation.scope) != (stratum.method, stratum.scope):
            raise ValueError("observation method/scope differs from frozen stratum")
        expected = json.loads(case.expected_json)
        if not isinstance(observation.values, Mapping) or not set(expected) <= set(
            observation.values
        ):
            raise ValueError("observation is missing expected fields")
        actual = {key: observation.values[key] for key in expected}
        counts[case.stratum_id][0] += _json_bytes(actual) != case.expected_json
        counts[case.stratum_id][1] += 1
    if seen != set(cases):
        raise ValueError("observations must cover every included case exactly once")
    reported: dict[str, tuple[int, int]] = {}
    for reported_count in reported_counts:
        if (
            not isinstance(reported_count, ReportedCount)
            or reported_count.stratum_id in reported
            or type(reported_count.errors) is not int
            or type(reported_count.denominator) is not int
        ):
            raise ValueError("duplicate or invalid reported count")
        reported[reported_count.stratum_id] = (
            reported_count.errors,
            reported_count.denominator,
        )
    if reported != {key: tuple(value) for key, value in counts.items()}:
        raise ValueError("reported numerator/denominator differs from executed cases")
    alpha = 0.05 / len(strata)
    evaluations = []
    for stratum in plan.strata:
        errors, denominator = counts[stratum.stratum_id]
        upper = clopper_pearson_upper(errors, denominator, alpha)
        evaluations.append(
            StratumEvaluation(
                stratum.stratum_id,
                stratum.method,
                stratum.scope,
                stratum.capabilities,
                errors,
                denominator,
                upper,
                denominator >= stratum.min_support,
                _within_error_limit(
                    errors, denominator, len(strata), stratum.max_error
                ),
            )
        )
    return QualificationEvaluation(
        plan.plan_sha256,
        plan.policy_sha256,
        0.95,
        alpha,
        tuple(evaluations),
        all(
            item.sufficient_support and item.within_error_limit for item in evaluations
        ),
    )


def evaluate_executed_qualification(
    plan: PreparedQualification,
    batch: BatchResult,
    *,
    snapshot_manifest_sha256: str,
    stage0_manifest_sha256: str,
    provenance: RunProvenance,
    run_id: str,
) -> QualificationEvaluation:
    """Derive diagnostic counts from a complete executed batch, not a receipt.

    The producer must call this on its own verified execution, not a supplied
    batch; the declared method/scope and source adjudications still require
    separate validation and do not become admission merely by matching bytes.
    """
    if (
        batch.status != "processed"
        or snapshot_manifest_sha256 != plan.snapshot_manifest_sha256
        or stage0_manifest_sha256 != plan.stage0_manifest_sha256
        or provenance.snapshot_id != plan.snapshot_id
        or provenance.matching_policy_version != EXTENDED_POLICY_VERSION
        or not run_id
    ):
        raise ValueError("qualification batch differs from frozen execution pins")
    rows = {row.result.input_row_id: row for row in batch.rows}
    expected_ids = {case.case_id for case in plan.cases} | set(plan.excluded_ids)
    if len(rows) != len(batch.rows) or set(rows) != expected_ids:
        raise ValueError("qualification batch differs from the frozen case universe")
    if any(
        row.result.provenance != provenance
        or row.result.snapshot_id != plan.snapshot_id
        or row.evidence.run_id != run_id
        for row in batch.rows
    ):
        raise ValueError("qualification batch contains another run or provenance")
    strata = {item.stratum_id: item for item in plan.strata}
    counts = {item.stratum_id: [0, 0] for item in plan.strata}
    observations: list[Observation] = []
    for case in plan.cases:
        row = rows[case.case_id]
        expected = json.loads(case.expected_json)
        values = {
            field: row.match_methods
            if field == "match_methods"
            else getattr(row.result, field)
            for field in expected
        }
        stratum = strata[case.stratum_id]
        observations.append(
            Observation(case.case_id, stratum.method, stratum.scope, values)
        )
        counts[case.stratum_id][0] += _json_bytes(values) != case.expected_json
        counts[case.stratum_id][1] += 1
    reported = [
        ReportedCount(stratum_id, errors, denominator)
        for stratum_id, (errors, denominator) in counts.items()
    ]
    return evaluate_qualification(plan, observations, reported)


__all__ = [
    "Observation",
    "PreparedQualification",
    "QualificationEvaluation",
    "ReportedCount",
    "StratumEvaluation",
    "clopper_pearson_upper",
    "evaluate_executed_qualification",
    "evaluate_qualification",
    "prepare_qualification",
]
