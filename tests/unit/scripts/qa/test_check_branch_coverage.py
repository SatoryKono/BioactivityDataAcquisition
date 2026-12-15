# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.engineering.qa.check_branch_coverage import (
    evaluate_branch_coverage,
    main,
)

pytestmark = pytest.mark.unit


def _write_coverage_xml(
    path: Path,
    *,
    branches_valid: int,
    branches_covered: int,
    lines_valid: int = 10,
    lines_covered: int = 10,
) -> None:
    path.write_text(
        (
            '<?xml version="1.0" ?>\n'
            '<coverage version="7.14.1" '
            f'lines-valid="{lines_valid}" lines-covered="{lines_covered}" line-rate="1" '
            f'branches-valid="{branches_valid}" '
            f'branches-covered="{branches_covered}" '
            'branch-rate="0.0" complexity="0" />\n'
        ),
        encoding="utf-8",
    )


def test_branch_coverage_passes_at_threshold_using_counts(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    _write_coverage_xml(coverage_xml, branches_valid=20_256, branches_covered=17_218)

    result = evaluate_branch_coverage(
        coverage_xml,
        min_percent=85,
        repo_root=tmp_path,
    )

    assert result.status == "pass"
    assert result.branch_rate_percent == 85.002
    assert result.required_branch_covered == 17_218
    assert result.threshold_margin == 0


def test_branch_coverage_fails_below_threshold(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    _write_coverage_xml(coverage_xml, branches_valid=100, branches_covered=84)

    result = evaluate_branch_coverage(
        coverage_xml,
        min_percent=85,
        repo_root=tmp_path,
    )

    assert result.status == "fail"
    assert result.branch_rate_percent == 84.0
    assert result.required_branch_covered == 85
    assert result.threshold_margin == -1


def test_branch_coverage_rejects_missing_branch_measurement(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    _write_coverage_xml(coverage_xml, branches_valid=0, branches_covered=0)

    with pytest.raises(ValueError, match="does not contain branch measurement"):
        evaluate_branch_coverage(coverage_xml, repo_root=tmp_path)


def test_branch_coverage_cli_writes_json_evidence(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    json_out = tmp_path / "evidence.json"
    _write_coverage_xml(coverage_xml, branches_valid=10, branches_covered=9)

    rc = main(
        [
            "--coverage-xml",
            str(coverage_xml),
            "--min-percent",
            "85",
            "--json-out",
            str(json_out),
        ]
    )

    assert rc == 0
    assert '"branch_rate_percent": 90.0' in json_out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("lines", "branches", "line_exit", "branch_exit"),
    [(84, 90, 1, 0), (90, 84, 0, 1), (85, 85, 0, 0)],
)
def test_metrics_enforce_independent_thresholds(
    tmp_path: Path, lines: int, branches: int, line_exit: int, branch_exit: int
) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    json_out = tmp_path / "line-evidence.json"
    _write_coverage_xml(
        coverage_xml,
        lines_valid=100,
        lines_covered=lines,
        branches_valid=100,
        branches_covered=branches,
    )
    base_args = ["--coverage-xml", str(coverage_xml), "--min-percent", "85"]

    assert (
        main([*base_args, "--metric", "line", "--json-out", str(json_out)]) == line_exit
    )
    assert main(base_args) == branch_exit

    evidence = json.loads(json_out.read_text(encoding="utf-8"))
    assert evidence["line_covered"] == lines
    assert evidence["required_line_covered"] == 85
    assert evidence["threshold_margin"] == lines - 85


def test_line_gate_rejects_missing_counts_without_using_rate(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    coverage_xml.write_text(
        '<coverage line-rate="1" branches-covered="9" branches-valid="10"/>',
        encoding="utf-8",
    )
    base_args = ["--coverage-xml", str(coverage_xml)]

    assert main([*base_args, "--metric", "line"]) == 2
    assert main(base_args) == 0


def test_line_gate_does_not_round_up_to_a_pass(tmp_path: Path) -> None:
    coverage_xml = tmp_path / "coverage.xml"
    _write_coverage_xml(
        coverage_xml,
        lines_valid=1_000_000,
        lines_covered=849_999,
        branches_valid=100,
        branches_covered=100,
    )

    assert main(["--coverage-xml", str(coverage_xml), "--metric", "line"]) == 1
