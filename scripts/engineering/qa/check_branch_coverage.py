"""Enforce a repo-wide coverage threshold from Cobertura XML counts."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_COVERAGE_XML = PROJECT_ROOT / "reports" / "coverage" / "coverage.xml"
DEFAULT_MIN_PERCENT = 85.0


@dataclass(frozen=True, slots=True)
class BranchCoverageResult:
    """Branch coverage gate evaluation result."""

    status: str
    coverage_xml: str
    branch_rate_percent: float
    branch_covered: int
    branch_total: int
    required_branch_covered: int
    threshold_percent: float
    threshold_margin: int


@dataclass(frozen=True, slots=True)
class _CoverageResult:
    status: str
    coverage_xml: str
    rate_percent: float
    covered: int
    total: int
    required: int
    threshold_percent: float
    threshold_margin: int


def _parse_non_negative_int(value: str | None, *, field: str) -> int:
    if value is None:
        raise ValueError(f"coverage XML is missing {field!r}")
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"coverage XML has invalid {field!r}: {value!r}") from exc
    if parsed < 0:
        raise ValueError(f"coverage XML has negative {field!r}: {parsed}")
    return parsed


def _evaluate_coverage(
    coverage_xml: Path,
    *,
    metric: Literal["line", "branch"],
    min_percent: float,
    repo_root: Path,
) -> _CoverageResult:
    if not coverage_xml.exists():
        raise FileNotFoundError(f"missing coverage XML: {coverage_xml}")
    if not 0 <= min_percent <= 100:
        raise ValueError("--min-percent must be between 0 and 100")

    root = ElementTree.parse(coverage_xml).getroot()
    prefix = "lines" if metric == "line" else "branches"
    total_field = f"{prefix}-valid"
    covered_field = f"{prefix}-covered"
    total = _parse_non_negative_int(root.attrib.get(total_field), field=total_field)
    covered = _parse_non_negative_int(
        root.attrib.get(covered_field), field=covered_field
    )
    if covered > total:
        raise ValueError(f"coverage XML has {covered_field} greater than {total_field}")
    if total == 0:
        raise ValueError(f"coverage XML does not contain {metric} measurement data")

    required = math.ceil(total * Fraction(str(min_percent)) / 100)
    margin = covered - required
    try:
        display_path = coverage_xml.resolve().relative_to(repo_root.resolve())
    except ValueError:
        display_path = coverage_xml

    return _CoverageResult(
        status="pass" if margin >= 0 else "fail",
        coverage_xml=str(display_path).replace("\\", "/"),
        rate_percent=round((covered / total) * 100.0, 3),
        covered=covered,
        total=total,
        required=required,
        threshold_percent=float(min_percent),
        threshold_margin=margin,
    )


def evaluate_branch_coverage(
    coverage_xml: Path,
    *,
    min_percent: float = DEFAULT_MIN_PERCENT,
    repo_root: Path = PROJECT_ROOT,
) -> BranchCoverageResult:
    """Evaluate branch coverage against ``min_percent`` using branch counts."""
    result = _evaluate_coverage(
        coverage_xml, metric="branch", min_percent=min_percent, repo_root=repo_root
    )
    return BranchCoverageResult(
        status=result.status,
        coverage_xml=result.coverage_xml,
        branch_rate_percent=result.rate_percent,
        branch_covered=result.covered,
        branch_total=result.total,
        required_branch_covered=result.required,
        threshold_percent=result.threshold_percent,
        threshold_margin=result.threshold_margin,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Enforce line or branch coverage from Cobertura XML."
    )
    parser.add_argument(
        "--coverage-xml",
        type=Path,
        default=DEFAULT_COVERAGE_XML,
        help="Cobertura coverage XML to inspect.",
    )
    parser.add_argument(
        "--metric",
        choices=("branch", "line"),
        default="branch",
        help="Coverage metric to check (default: branch).",
    )
    parser.add_argument(
        "--min-percent",
        type=float,
        default=DEFAULT_MIN_PERCENT,
        help="Minimum percent for the selected coverage metric.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional JSON evidence artifact path.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        result = _evaluate_coverage(
            args.coverage_xml,
            metric=args.metric,
            min_percent=args.min_percent,
            repo_root=PROJECT_ROOT,
        )
    except (FileNotFoundError, OSError, ElementTree.ParseError, ValueError) as exc:
        print(f"[{args.metric}-coverage] error: {exc}")
        return 2

    payload = {
        "status": result.status,
        "coverage_xml": result.coverage_xml,
        f"{args.metric}_rate_percent": result.rate_percent,
        f"{args.metric}_covered": result.covered,
        f"{args.metric}_total": result.total,
        f"required_{args.metric}_covered": result.required,
        "threshold_percent": result.threshold_percent,
        "threshold_margin": result.threshold_margin,
    }
    rendered = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(rendered, encoding="utf-8")

    print(
        f"[{args.metric}-coverage] "
        f"{result.status}: {result.rate_percent:.3f}% "
        f"({result.covered}/{result.total}); "
        f"threshold={result.threshold_percent:g}%; "
        f"margin={result.threshold_margin}"
    )
    return 0 if result.status == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
