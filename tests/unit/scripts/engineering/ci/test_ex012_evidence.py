"""Independent negative controls for the bounded JUnit execution receipt."""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from scripts.engineering.ci import ex012_evidence as evidence

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
SHA = "a" * 40


@pytest.fixture
def small_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        evidence,
        "MATRIX",
        {
            f"T{number:02d}": (
                "example oracle",
                (
                    "tests/example.py::test_case[first]",
                    "tests/example.py::test_case[second]",
                ),
            )
            for number in range(1, 81)
        }
        | {
            "self-review-ledger": (
                "self-review package was validated",
                ("tests/example.py::test_self_review_ledger",),
            )
        },
    )


def _report(
    path: Path,
    *,
    head: str = SHA,
    tested: str = SHA,
    outcome: str = "success",
    generation: str = "success",
    checkout: str = "success",
    baseline: Path = evidence.BASELINE_PATH,
) -> dict:
    return evidence.build_report(
        path,
        head_sha=head,
        tested_sha=tested,
        run_id="123",
        attempt="2",
        pytest_outcome=outcome,
        generation_outcome=generation,
        checkout_outcome=checkout,
        baseline=baseline,
    )


def _write_xml(path: Path, *cases: str) -> None:
    path.write_text(
        "<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>",
        encoding="utf-8",
    )


def _case(name: str, body: str = "") -> str:
    return f'<testcase classname="tests.example" name="test_case[{name}]">{body}</testcase>'


@pytest.mark.usefixtures("small_matrix")
def test_junit_pass_requires_every_exact_parameter_and_matching_sha(
    tmp_path: Path,
) -> None:
    path = tmp_path / "report.xml"
    ledger_case = '<testcase classname="tests.example" name="test_self_review_ledger"/>'
    _write_xml(path, _case("first"), _case("second"), ledger_case)
    report = _report(path)
    assert report["status"] == "PASS"
    assert report["full_ex012_qualification"] == ("CLAIM_SCOPED_SELF_REVIEW_COMPLETE")
    assert report["unmapped_t_ids"] == []
    assert report["head_sha"] == report["tested_sha"] == SHA
    assert report["junit_sha256"] and len(report["junit_sha256"]) == 64
    assert report["traceability_baseline_sha256"] == evidence.BASELINE_SHA256
    assert [case["status"] for case in report["criteria"][0]["cases"]] == [
        "PASS",
        "PASS",
    ]
    assert _report(path, tested="b" * 40)["status"] == "NOT_PASS"
    assert _report(path, head="fake", tested="fake")["status"] == "NOT_PASS"
    assert _report(path, outcome="failure")["status"] == "NOT_PASS"
    assert _report(path, generation="failure")["status"] == "NOT_PASS"
    assert _report(path, checkout="failure")["status"] == "NOT_PASS"
    failed = _report(path, outcome="failure")
    assert failed["full_ex012_qualification"] == "NOT_ESTABLISHED"


@pytest.mark.usefixtures("small_matrix")
@pytest.mark.parametrize("ledger_body", [None, "<failure />", "<skipped />"])
def test_self_review_requires_passing_ledger_cases(
    tmp_path: Path, ledger_body: str | None
) -> None:
    path = tmp_path / "report.xml"
    cases = [_case("first"), _case("second")]
    if ledger_body is not None:
        cases.append(
            '<testcase classname="tests.example" name="test_self_review_ledger">'
            f"{ledger_body}</testcase>"
        )
    _write_xml(path, *cases)
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["full_ex012_qualification"] == "NOT_ESTABLISHED"


@pytest.mark.usefixtures("small_matrix")
def test_missing_tid_or_empty_mapping_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "report.xml"
    _write_xml(path, _case("first"), _case("second"))

    oracle, nodes = evidence.MATRIX.pop("T42")
    missing = _report(path)
    assert missing["unmapped_t_ids"] == ["T42"]
    assert missing["status"] == "NOT_PASS"

    evidence.MATRIX["T42"] = (oracle, ())
    empty_cases = _report(path)
    assert empty_cases["status"] == "NOT_PASS"
    assert (
        next(row for row in empty_cases["criteria"] if row["id"] == "T42")["status"]
        == "NOT_PASS"
    )

    evidence.MATRIX["T42"] = ("", nodes)
    empty_oracle = _report(path)
    assert empty_oracle["status"] == "NOT_PASS"


@pytest.mark.usefixtures("small_matrix")
def test_missing_or_changed_traceability_baseline_fails_closed(tmp_path: Path) -> None:
    junit = tmp_path / "report.xml"
    _write_xml(junit, _case("first"), _case("second"))
    baseline = tmp_path / "baseline.csv"
    missing = _report(junit, baseline=baseline)
    assert missing["status"] == "NOT_PASS"
    assert missing["traceability_baseline_sha256"] is None
    assert any("unreadable traceability baseline" in p for p in missing["problems"])

    baseline.write_bytes(evidence.BASELINE_PATH.read_bytes() + b"\n")
    changed = _report(junit, baseline=baseline)
    assert changed["status"] == "NOT_PASS"
    assert changed["traceability_baseline_sha256"] != evidence.BASELINE_SHA256
    assert "traceability baseline changed; review the matrix" in changed["problems"]


@pytest.mark.usefixtures("small_matrix")
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<failure message='assertion' />", "FAIL"),
        ("<error message='setup' />", "ERROR"),
        ("<skipped message='skip' />", "SKIPPED"),
        ("<skipped type='pytest.xfail' message='expected failure' />", "XFAIL"),
        (
            "<properties><property name='ex012_unexpected_pass' value='reason' /></properties>",
            "XPASS",
        ),
    ],
)
def test_non_pass_outcomes_never_become_pass(
    tmp_path: Path, body: str, expected: str
) -> None:
    path = tmp_path / "report.xml"
    _write_xml(path, _case("first", body), _case("second"))
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["criteria"][0]["status"] == "NOT_PASS"
    assert report["criteria"][0]["cases"][0]["status"] == expected


@pytest.mark.usefixtures("small_matrix")
def test_absence_duplicates_and_unreviewed_parameters_fail_closed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "report.xml"
    _write_xml(path, _case("first"))
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["criteria"][0]["cases"][1]["status"] == "MISSING"

    _write_xml(path, _case("first"), _case("first", "<error />"), _case("second"))
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["criteria"][0]["cases"][0]["status"] == "DUPLICATE"
    assert report["criteria"][0]["cases"][0]["observed"] == ["PASS", "ERROR"]

    _write_xml(path, _case("first"), _case("second"), _case("third"))
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["unexpected_cases"] == ["tests.example::test_case[third]"]

    _write_xml(
        path,
        _case("first"),
        _case("second"),
        '<testcase classname="pytest" name="internal"><error /></testcase>',
    )
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert report["unexpected_failures"] == ["pytest::internal"]


@pytest.mark.usefixtures("small_matrix")
@pytest.mark.parametrize(
    "payload", [None, "", "<testsuites>", "<not-junit/>", "<testsuites/>"]
)
def test_missing_or_invalid_junit_is_not_a_receipt(
    tmp_path: Path, payload: str | None
) -> None:
    path = tmp_path / "report.xml"
    if payload is not None:
        path.write_text(payload, encoding="utf-8")
    report = _report(path)
    assert report["status"] == "NOT_PASS"
    assert [case["status"] for case in report["criteria"][0]["cases"]] == [
        "MISSING",
        "MISSING",
    ]


def test_candidate_mapping_and_static_parameter_inventory() -> None:
    expected = {
        "T42": "test_chain_consensus_and_validator",
        "T43": "test_incomparable_and_graph_defects_fail_closed",
        "T44": "test_transitive_memberships_choose_child_but_parent_alone_does_not",
        "T45": "test_shared_ancestor_does_not_resolve_incomparable_families",
        "T46": "test_synthetic_key_is_not_published_as_official_family_id",
        "T47": "test_family_ids_are_not_implicitly_normalized_or_inferred",
        "T48": "test_family_identifier_alias_requires_explicit_provenance",
        "T49": "test_type_pair_is_target_specific_even_if_index_is_shared",
        "T50": "test_family_membership_does_not_replace_target_specific_type",
    }
    for identifier, test_name in expected.items():
        assert evidence.MATRIX[identifier][1] == (
            "tests/unit/iuphar_target_class/test_extended_reference_resolution.py::"
            + test_name,
        )
    assert len(evidence.MATRIX["T39"][1]) == 2
    t78 = evidence.MATRIX["T78"][1]
    assert len(t78) == len(set(t78)) == 50
    assert any(node.endswith("[638-Enzyme.Oxidoreductase-10090]") for node in t78)
    assert any(node.endswith("[639-Enzyme.Transferase-9606]") for node in t78)
    assert any(node.endswith("[2436-Enzyme.Transferase-10116]") for node in t78)
    assert len(evidence.MATRIX["T55"][1]) == 27
    assert len(evidence.MATRIX["T76"][1]) == 10
    assert len(evidence.MATRIX["T77"][1]) == 13
    assert len(evidence.MATRIX["additional-source-enzyme"][1]) == 2
    family_cases = evidence.MATRIX["additional-source-family"][1]
    assert len(family_cases) == len(set(family_cases)) == 13
    assert any(node.endswith("[family-101-0104]") for node in family_cases)
    assert any(node.endswith("[family-806-1054]") for node in family_cases)
    assert family_cases[-1].endswith(
        "::test_family_101_unsupported_id_rejected_in_reviewed_projection"
    )
    gold_write = evidence.MATRIX["source-backed-gold-write"][1]
    assert len(gold_write) == 2
    assert gold_write[0].endswith(
        "::test_target_v120_source_backed_classifier_projection"
    )
    assert gold_write[1].endswith(
        "::test_target_v120_persists_source_backed_projection"
    )
    ledger = evidence.MATRIX["self-review-ledger"][1]
    assert len(ledger) == 4
    assert all("test_ex012_self_review_qualification.py::" in node for node in ledger)
    assert evidence.assess_self_review_qualification() == (
        "CLAIM_SCOPED_SELF_REVIEW_COMPLETE"
    )


def test_identity_candidates_are_required_with_ec_and_origin_controls() -> None:
    for number in range(1, 36):
        identifier = f"T{number:02d}"
        oracle, nodes = evidence.MATRIX[identifier]
        assert oracle and nodes
        assert identifier in evidence._CANDIDATE_IDS
    assert len(evidence.MATRIX["T01"][1]) == 4
    assert any(
        "test_extended_ec_availability" in node for node in evidence.MATRIX["T26"][1]
    )
    assert any("test_same_origin_text" in node for node in evidence.MATRIX["T27"][1])
    assert any(
        "test_qualified_classifier_outputs" in node
        for node in evidence.MATRIX["T33"][1]
    )


def test_every_tid_has_a_bounded_candidate_or_criterion_mapping() -> None:
    identifiers = {f"T{number:02d}" for number in range(1, 81)}
    assert identifiers.issubset(evidence.MATRIX)
    assert all(
        evidence.MATRIX[identifier][0] and evidence.MATRIX[identifier][1]
        for identifier in identifiers
    )
    assert len(evidence.MATRIX["T41"][1]) == 4
    assert "T70" in evidence._CANDIDATE_IDS
    assert "T79" in evidence._CANDIDATE_IDS


def test_real_pytest_junit_distinguishes_xfail_xpass_and_errors(tmp_path: Path) -> None:
    source = tmp_path / "test_actual_junit.py"
    source.write_text(
        """import pytest

def test_pass(): pass
def test_fail(): assert False
def test_skip(): pytest.skip('skip')
@pytest.mark.xfail(reason='expected')
def test_xfail(): assert False
@pytest.mark.xfail(reason='unexpected', strict=False)
def test_xpass(): pass
@pytest.fixture
def broken(): raise RuntimeError('setup error')
def test_error(broken): pass
""",
        encoding="utf-8",
    )
    junit = tmp_path / "actual.xml"
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(source),
            "-c",
            os.devnull,
            "-o",
            "addopts=",
            "-o",
            "xfail_strict=true",
            "-p",
            "scripts.engineering.ci.ex012_evidence",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit}",
            "-q",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    cases = {
        case.get("name"): evidence._outcome(case)
        for case in ET.parse(junit).iter("testcase")
    }
    assert cases == {
        "test_pass": "PASS",
        "test_fail": "FAIL",
        "test_skip": "SKIPPED",
        "test_xfail": "XFAIL",
        "test_xpass": "XPASS",
        "test_error": "ERROR",
    }
