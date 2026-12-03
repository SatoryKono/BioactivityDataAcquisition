"""Build the bounded EX-012 execution matrix from pytest JUnit results.

The T39/T42--T50/T78 assignments are reviewer-authored candidates, not
individual oracles recovered from the grouped issue baseline. The remaining
rows are bounded checks of named criteria, not full EX-012 qualification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

CONTRACT = "tests/contract/test_iuphar_extended_contracts.py"
REGISTRY = "tests/contract/test_gold_schema_snapshot_registry.py"
REFERENCE = "tests/unit/iuphar_target_class/test_extended_reference_resolution.py"
ACTIVE = "tests/integration/config/test_contract_registry_active_surface_coverage.py"
BOOTSTRAP = "tests/integration/composite/test_target_versioned_gold_bootstrap.py"
STRICT = "tests/architecture/test_gold_strict_validation_policy.py"
BASELINE_PATH = (
    Path(__file__).resolve().parents[3]
    / "docs/01-requirements/traceability/bioetl_iuphar_test_traceability_v3_1.csv"
)
BASELINE_SHA256 = "5399328574dfe50db0aa126f937652f6325de1ce1344456868d7b4862ae10f6a"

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


# Every row records the expected behavior and the exact cases required to prove
# this bounded allocation. An upstream, wider T-ID oracle is not implied.
MATRIX: dict[str, tuple[str, tuple[str, ...]]] = {
    "T39": (
        "Both schemas reject partial/matched annotations without a target and retain a supplied string ID.",
        _parameterized(
            CONTRACT, "test_partial_annotation_requires_a_matched_target", SCHEMAS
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
    "T55": (
        "Retained Gold entity snapshots match their expected semantic schemas.",
        _parameterized(
            REGISTRY, "test_gold_schema_entity_matches_snapshot", SNAPSHOT_ENTITIES
        ),
    ),
    "T58": (
        "Runtime Gold strictness remains enabled and separate from DQ defaults; waiver governance remains explicit.",
        tuple(
            _node(STRICT, name)
            for name in (
                "test_runtime_gold_strictness_stays_separate_from_dq_strict_defaults",
                "test_composite_dq_strict_false_contracts_require_explicit_waiver_metadata",
            )
        ),
    ),
    "T63": (
        "Standalone and Composite schemas have 24 and 13 classification fields respectively.",
        (_node(CONTRACT, "test_classification_field_sets"),),
    ),
    "T76": (
        "Retained and new versioned schemas match snapshots and published version/hash contracts; removing entries fails.",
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
        "Classification fields are nullable strings with strict extras; Composite rejects standalone details.",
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
    "additional-source-enzyme": (
        "Two human proteins have source-bound identity and broad EC-class comparisons; no whole-record acceptance is implied.",
        _parameterized(
            CONTRACT,
            "test_other_enzyme_records_against_pinned_sources",
            ("1238-NT5C", "3128-ACSS2"),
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
        "A bounded self-reviewed membership projection survives a Gold 1.2 Delta write with the classifier disabled; this is not production admission.",
        (_node(BOOTSTRAP, "test_target_v120_persists_source_backed_projection"),),
    ),
}

_CANDIDATE_IDS = frozenset({"T39", *(f"T{number}" for number in range(42, 51)), "T78"})
_XPASS_PROPERTY = "ex012_unexpected_pass"
_SHA = re.compile(r"[0-9a-f]{40}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item):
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
                if all(case["status"] == "PASS" for case in cases)
                else "NOT_PASS",
                "cases": cases,
            }
        )
    return {
        "schema_version": 1,
        "scope": "bounded EX-012 execution; not full T01-T80 or production qualification",
        "full_ex012_qualification": "NOT_ESTABLISHED",
        "unmapped_t_ids": [
            f"T{number:02d}"
            for number in range(1, 81)
            if f"T{number:02d}" not in MATRIX
        ],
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
        "status": "PASS"
        if not problems and all(row["status"] == "PASS" for row in rows)
        else "NOT_PASS",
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
