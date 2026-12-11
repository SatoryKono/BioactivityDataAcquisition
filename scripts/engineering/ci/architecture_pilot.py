"""Build duration-balanced Architecture pilot groups and check exact JUnit parity."""

from __future__ import annotations

import argparse
import json
import math
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import Element

from scripts.engineering.common.repo_paths import read_bytes_confined

_ARCHITECTURE = "tests/architecture/"
_JUNIT_STATUS = frozenset({"failure", "error", "skipped"})
_JUNIT_PARALLEL = "junit_parallel.xml"
_JUNIT_SERIAL = "junit_serial.xml"
_EVIDENCE_ROOT_NAME = "pilot-evidence"
_EVIDENCE_ROLES = frozenset({"baseline", "shard-0", "shard-1"})
_EVIDENCE_NAMES = frozenset({_JUNIT_PARALLEL, _JUNIT_SERIAL})
_EVIDENCE_FILES = (
    ("baseline", _JUNIT_PARALLEL),
    ("baseline", _JUNIT_SERIAL),
    ("shard-0", _JUNIT_PARALLEL),
    ("shard-1", _JUNIT_PARALLEL),
    ("shard-0", _JUNIT_SERIAL),
)
Case = tuple[str, str]
Report = dict[Case, str]


def _architecture_path(path: str) -> bool:
    parts = path.split("/")
    return (
        path.startswith(_ARCHITECTURE)
        and all(part and part not in {".", ".."} for part in parts)
        and "\\" not in path
        and Path(path).name.startswith("test_")
        and path.endswith(".py")
    )


def partition_modules(
    paths: list[str], weights: dict[str, float], *, count: int = 2
) -> list[list[str]]:
    """Assign every module once, preserving modules and defaulting unseen costs."""
    if count not in {2, 3} or len(paths) < count:
        raise ValueError("Architecture pilot requires two or three nonempty groups")
    if len(set(paths)) != len(paths) or not all(map(_architecture_path, paths)):
        raise ValueError("Expected unique Architecture test paths")
    if any(not math.isfinite(weight) or weight <= 0 for weight in weights.values()):
        raise ValueError("Weights must be finite and positive")
    groups: list[list[str]] = [[] for _ in range(count)]
    totals = [0.0] * count
    ranked = sorted(paths, key=lambda path: (-weights.get(path, 1.0), path))
    for path in ranked:
        index = min(range(count), key=lambda i: (totals[i], i))
        groups[index].append(path)
        totals[index] += weights.get(path, 1.0)
    return [sorted(group) for group in groups]


def _junit_suites(root: Element, *, source: str) -> list[Element]:
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    if root.tag not in {"testsuite", "testsuites"} or not suites:
        raise ValueError(f"No JUnit test suites: {source}")
    return suites


def _case_outcome(case: Element, report: Report, *, source: str) -> tuple[Case, str]:
    key = (case.get("classname", ""), case.get("name", ""))
    if not all(key) or key in report:
        raise ValueError(f"Missing or duplicate case in {source}: {key}")
    outcomes = [child.tag for child in case if child.tag in _JUNIT_STATUS]
    if len(outcomes) > 1:
        raise ValueError(f"Ambiguous case in {source}: {key}")
    return key, outcomes[0] if outcomes else "passed"


def _validate_suite_totals(
    suite: Element, cases: list[Element], counts: Counter[str], *, source: str
) -> None:
    expected = {
        "tests": len(cases),
        "skipped": counts["skipped"],
        "errors": counts["error"],
        "failures": counts["failure"],
    }
    if any(suite.get(field) != str(value) for field, value in expected.items()):
        raise ValueError(f"JUnit totals do not match case evidence: {source}")


def _require_successful_report(report: Report, *, source: str) -> Report:
    if not report or {"failure", "error"} & set(report.values()):
        raise ValueError(f"JUnit report empty or unsuccessful: {source}")
    return report


def parse_junit(payload: bytes, *, source: str) -> Report:
    """Parse outcomes only; fail if the evidence is incomplete or ambiguous."""
    root = ET.fromstring(payload)
    report: Report = {}
    for suite in _junit_suites(root, source=source):
        cases = suite.findall("testcase")
        counts: Counter[str] = Counter()
        for case in cases:
            key, outcome = _case_outcome(case, report, source=source)
            counts[outcome] += 1
            report[key] = outcome
        _validate_suite_totals(suite, cases, counts, source=source)
    return _require_successful_report(report, source=source)


def read_evidence(role: str, name: str, *, root: Path) -> Report:
    """Read one fixed pilot artifact under the evidence root."""
    if role not in _EVIDENCE_ROLES or name not in _EVIDENCE_NAMES:
        raise ValueError(f"Unsupported Architecture evidence path: {role}/{name}")
    relative = f"{role}/{name}"
    payload = read_bytes_confined(relative, root=root)
    return parse_junit(payload, source=relative)


def require_parity(
    parallel: Report, serial: Report, shard_reports: list[Report], split_serial: Report
) -> None:
    """Reject missing or repeated cases, outcome drift, and moved serial tests."""
    if len(shard_reports) not in {2, 3} or any(not report for report in shard_reports):
        raise ValueError("Expected all two or three nonempty Architecture groups")
    if parallel.keys() & serial.keys() or serial != split_serial or not serial:
        raise ValueError("Architecture serial evidence is missing, moved or different")
    observed: Report = {}
    for shard in shard_reports:
        if duplicates := observed.keys() & shard.keys():
            raise ValueError(f"Duplicate shard evidence: {sorted(duplicates)[:3]}")
        observed.update(shard)
    if parallel != observed:
        missing = parallel.keys() - observed.keys()
        extra = observed.keys() - parallel.keys()
        changed = {
            key
            for key in observed.keys() & parallel.keys()
            if observed[key] != parallel[key]
        }
        raise ValueError(
            f"Architecture parity failed: missing={len(missing)}, "
            f"extra={len(extra)}, changed={len(changed)}"
        )


def main() -> None:
    """Expose narrowly scoped commands for the manual experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    part = sub.add_parser("partition")
    part.add_argument("--count", type=int, default=2)
    part.add_argument("modules", nargs="+")
    sub.add_parser("parity")
    args = parser.parse_args()
    if args.command == "partition":
        weights_file = Path(__file__).with_name("architecture_pilot_weights.json")
        weights = json.loads(weights_file.read_text(encoding="utf-8"))
        print(json.dumps(partition_modules(args.modules, weights, count=args.count)))
        return
    evidence_root = (Path.cwd() / _EVIDENCE_ROOT_NAME).resolve(strict=True)
    if evidence_root.name != _EVIDENCE_ROOT_NAME:
        raise ValueError("Architecture evidence must use the fixed pilot-evidence root")
    reports = [
        read_evidence(role, name, root=evidence_root) for role, name in _EVIDENCE_FILES
    ]
    parallel, serial, first, second, split_serial = reports
    require_parity(parallel, serial, [first, second], split_serial)
    print(
        f"Exact Architecture parity: {len(parallel)} parallel + {len(serial)} serial cases"
    )


if __name__ == "__main__":
    main()
