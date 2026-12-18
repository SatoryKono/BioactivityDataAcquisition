#!/usr/bin/env python3
"""Check Grafana dashboard performance budgets (epic #6570 / #6571)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

DEFAULT_BUDGETS = Path("docs/03-guides/dashboards/contracts/performance-budgets.yaml")
DEFAULT_DASHBOARDS = Path("grafana/dashboards")
DEFAULT_ADAPTIVE_DASHBOARDS = Path("grafana/dashboards-adaptive")
DASHBOARD_JSON_GLOB = "bioetl-*.json"


def _iter_root_first_screen(
    payload: dict[str, Any], *, y_max: int
) -> list[dict[str, Any]]:
    """Return non-row root panels with y < y_max (not inside collapsed rows)."""
    out: list[dict[str, Any]] = []
    for panel in payload.get("panels") or []:
        if not isinstance(panel, dict):
            continue
        if panel.get("type") == "row":
            continue
        y = int((panel.get("gridPos") or {}).get("y", 999))
        if y < y_max:
            out.append(panel)
    return out


def _panel_exprs(panel: dict[str, Any]) -> list[str]:
    from scripts.engineering.qa.dashboard_data_bearing import iter_promql_expressions

    return [expr for _mechanism, expr in iter_promql_expressions(panel)]


def _is_ops_http_panel(panel: dict[str, Any]) -> bool:
    from scripts.engineering.qa.dashboard_data_bearing import extract_query_bindings

    # Reused dashboard results do not issue another HTTP request.
    return any(binding.ops_http for binding in extract_query_bindings(panel))


def _expr_has_range_ref(expr: str) -> bool:
    return (
        "$__range" in expr
        or "${__range_s}" in expr
        or "${__range}" in expr
        or "[$__range]" in expr
        or "range_s" in expr
    )


def _count_dual_status_pairs(status_exprs: dict[str, str]) -> int:
    dual_pairs = 0
    titles = list(status_exprs)
    for i, left in enumerate(titles):
        for right in titles[i + 1 :]:
            if status_exprs[left] == status_exprs[right] and status_exprs[left]:
                dual_pairs += 1
    return dual_pairs


def _parse_refresh_seconds(refresh: str) -> int | None:
    if refresh.endswith("s") and refresh[:-1].isdigit():
        return int(refresh[:-1])
    if refresh.endswith("m") and refresh[:-1].isdigit():
        return int(refresh[:-1]) * 60
    return None


def _count_nav_targets(payload: dict[str, Any]) -> int:
    for panel in payload.get("panels") or []:
        if not isinstance(panel, dict) or panel.get("id") != 1000:
            continue
        content = str((panel.get("options") or {}).get("content") or "")
        return content.count('href="/d/')
    return 0


def _is_status_panel_title(title: str) -> bool:
    lowered = title.lower()
    return lowered == "status" or "status" in lowered


def _score_panel_exprs(
    exprs: list[str],
    *,
    title: str,
    range_refs: int,
    max_expr: int,
    max_expr_title: str,
    status_exprs: dict[str, str],
) -> tuple[int, int, str]:
    for expr in exprs:
        if _expr_has_range_ref(expr):
            range_refs += 1
        if len(expr) > max_expr:
            max_expr = len(expr)
            max_expr_title = title
        if _is_status_panel_title(title):
            status_exprs[title] = expr
    return range_refs, max_expr, max_expr_title


def _accumulate_first_screen_metrics(
    first: list[dict[str, Any]],
) -> tuple[int, int, int, int, str, int]:
    promql = 0
    range_refs = 0
    max_expr = 0
    max_expr_title = ""
    http = 0
    status_exprs: dict[str, str] = {}
    for panel in first:
        if _is_ops_http_panel(panel):
            http += 1
        exprs = _panel_exprs(panel)
        promql += len(exprs)
        title = str(panel.get("title") or "")
        range_refs, max_expr, max_expr_title = _score_panel_exprs(
            exprs,
            title=title,
            range_refs=range_refs,
            max_expr=max_expr,
            max_expr_title=max_expr_title,
            status_exprs=status_exprs,
        )
    return (
        promql,
        range_refs,
        max_expr,
        http,
        max_expr_title,
        _count_dual_status_pairs(status_exprs),
    )


def _measure_dashboard(path: Path, *, y_max: int) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    first = _iter_root_first_screen(payload, y_max=y_max)
    promql, range_refs, max_expr, http, max_expr_title, dual_pairs = (
        _accumulate_first_screen_metrics(first)
    )
    refresh = str(payload.get("refresh") or "")

    return {
        "uid": payload.get("uid") or path.stem,
        "title": payload.get("title"),
        "path": str(path).replace("\\", "/"),
        "refresh": refresh,
        "refresh_seconds": _parse_refresh_seconds(refresh),
        "first_load_promql": promql,
        "first_paint_ops_http": http,
        "first_screen_range_refs": range_refs,
        "max_first_screen_expr_chars": max_expr,
        "max_first_screen_expr_panel": max_expr_title,
        "dual_status_pairs": dual_pairs,
        "nav_targets": _count_nav_targets(payload),
    }


def _duplicate_primary_uids(primary: list[str]) -> list[str]:
    """Return sorted unique UIDs that appear more than once in ``primary``."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for uid in primary:
        if uid in seen:
            duplicates.add(uid)
        else:
            seen.add(uid)
    return sorted(duplicates)


def _check_primary_portfolio_equality(
    *,
    by_uid: dict[str, dict[str, Any]],
    primary: list[str],
) -> list[str]:
    """Require declared ``primary_uids`` to equal the shipped portfolio set.

    Equality is dynamic: the portfolio is whatever ``bioetl-*.json`` UIDs are
    present under the dashboards directory at check time. Numeric ceilings
    (``max_primary_dashboard_count``) and ``expr_length_exceptions`` stay
    separate.
    """
    violations: list[str] = []
    duplicates = _duplicate_primary_uids(primary)
    if duplicates:
        violations.append(f"primary_uids has duplicate uid(s): {duplicates}")

    primary_set = set(primary)
    portfolio = set(by_uid)
    missing = sorted(portfolio - primary_set)
    extra = sorted(primary_set - portfolio)
    if missing:
        violations.append(f"primary_uids missing shipped portfolio uid(s): {missing}")
    if extra:
        violations.append(
            f"primary_uids has extra uid(s) not in shipped portfolio: {extra}"
        )
    return violations


def _check_primary_and_retired(
    *,
    by_uid: dict[str, dict[str, Any]],
    primary: list[str],
    retired: set[str],
    budgets: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Primary/portfolio equality, count ceiling, and retired-UID warnings."""
    violations: list[str] = []
    warnings: list[str] = []
    violations.extend(_check_primary_portfolio_equality(by_uid=by_uid, primary=primary))
    primary_count = len(set(primary) & set(by_uid))
    max_primary = int(budgets.get("max_primary_dashboard_count", 5))
    if primary_count > max_primary:
        violations.append(
            f"primary dashboard count {primary_count} > budget {max_primary}"
        )
    # Retired UIDs must not remain as shipped files once phase 4 deletes them.
    for uid in sorted(retired):
        if uid in by_uid:
            warnings.append(
                f"retired uid still shipped as JSON: {uid} (delete in phase #6576)"
            )
    return violations, warnings


def _check_first_load_promql(
    *,
    measurements: list[dict[str, Any]],
    by_uid: dict[str, dict[str, Any]],
    budgets: dict[str, Any],
) -> list[str]:
    """Worst and overview first-load PromQL budget violations."""
    violations: list[str] = []
    worst = max((m["first_load_promql"] for m in measurements), default=0)
    if worst > int(budgets.get("worst_first_load_promql", 6)):
        violations.append(
            f"worst first-load PromQL {worst} > budget "
            f"{budgets.get('worst_first_load_promql')}"
        )
    overview = by_uid.get("bioetl-overview-v2")
    if overview and overview["first_load_promql"] > int(
        budgets.get("overview_first_load_promql", 5)
    ):
        violations.append(
            "overview first-load PromQL "
            f"{overview['first_load_promql']} > budget "
            f"{budgets.get('overview_first_load_promql')}"
        )
    return violations


def _check_expr_and_http_budgets(
    *,
    measurements: list[dict[str, Any]],
    budgets: dict[str, Any],
    exceptions: set[str],
) -> list[str]:
    """HTTP panel, expression-length, and $__range ref budget violations."""
    violations: list[str] = []
    # Count HTTP only on primary/remaining shipped.
    total_http = sum(m["first_paint_ops_http"] for m in measurements)
    if total_http > int(budgets.get("first_paint_ops_http_panels", 0)):
        violations.append(
            f"first-paint Ops HTTP panels {total_http} > budget "
            f"{budgets.get('first_paint_ops_http_panels')}"
        )
    max_expr = max((m["max_first_screen_expr_chars"] for m in measurements), default=0)
    expr_limit = int(budgets.get("max_first_screen_expr_chars", 200))
    if max_expr > expr_limit:
        offenders = [
            f"{m['uid']}:{m['max_first_screen_expr_panel']}={m['max_first_screen_expr_chars']}"
            for m in measurements
            if m["max_first_screen_expr_chars"] > expr_limit
            and m["uid"] not in exceptions
        ]
        if offenders:
            violations.append(
                "max first-screen expr chars "
                f"{max_expr} > budget {budgets.get('max_first_screen_expr_chars')}; "
                f"offenders={offenders}"
            )
    total_range = sum(m["first_screen_range_refs"] for m in measurements)
    if total_range > int(budgets.get("first_screen_range_refs", 0)):
        violations.append(
            f"first-screen $__range refs {total_range} > budget "
            f"{budgets.get('first_screen_range_refs')}"
        )
    return violations


def _check_refresh_dual_nav_budgets(
    *,
    measurements: list[dict[str, Any]],
    budgets: dict[str, Any],
    retired: set[str],
) -> list[str]:
    """Refresh interval, dual-status, and nav-target budget violations."""
    violations: list[str] = []
    refresh_budget = int(budgets.get("refresh_seconds", 60))
    for m in measurements:
        rs = m.get("refresh_seconds")
        if rs is None or rs != refresh_budget:
            violations.append(
                f"{m['uid']} refresh={m.get('refresh')!r} expected {refresh_budget}s"
            )
    dual = sum(m["dual_status_pairs"] for m in measurements)
    if dual > int(budgets.get("dual_status_identical_pairs", 0)):
        violations.append(
            f"dual Status identical pairs {dual} > budget "
            f"{budgets.get('dual_status_identical_pairs')}"
        )
    nav_budget = int(budgets.get("max_nav_targets_per_dashboard", 4))
    for m in measurements:
        if m["uid"] in retired:
            continue
        if m["nav_targets"] > nav_budget:
            violations.append(
                f"{m['uid']} nav targets {m['nav_targets']} > budget {nav_budget}"
            )
    return violations


def evaluate(
    budgets_path: Path,
    dashboards_dir: Path,
) -> tuple[list[str], list[str], dict[str, Any]]:
    from scripts.engineering.common.repo_paths import REPO_ROOT, resolve_cli_path

    safe_budgets = resolve_cli_path(budgets_path, root=REPO_ROOT)
    safe_dashboards = resolve_cli_path(dashboards_dir, root=REPO_ROOT)
    budgets = yaml.safe_load(
        safe_budgets.read_text(
            encoding="utf-8"
        )  # NOSONAR - confined by resolve_cli_path
    )
    y_max = int(budgets.get("first_screen_y_max", 28))
    b = budgets.get("budgets") or {}
    primary = list(budgets.get("primary_uids") or [])
    retired = set(budgets.get("retired_uids") or [])
    exceptions = set(budgets.get("expr_length_exceptions") or [])

    measurements: list[dict[str, Any]] = []
    for path in sorted(safe_dashboards.glob(DASHBOARD_JSON_GLOB)):
        measurements.append(_measure_dashboard(path, y_max=y_max))

    by_uid = {m["uid"]: m for m in measurements}
    violations: list[str] = []
    warnings: list[str] = []

    primary_violations, retired_warnings = _check_primary_and_retired(
        by_uid=by_uid, primary=primary, retired=retired, budgets=b
    )
    violations.extend(primary_violations)
    warnings.extend(retired_warnings)
    violations.extend(
        _check_first_load_promql(measurements=measurements, by_uid=by_uid, budgets=b)
    )
    violations.extend(
        _check_expr_and_http_budgets(
            measurements=measurements, budgets=b, exceptions=exceptions
        )
    )
    violations.extend(
        _check_refresh_dual_nav_budgets(
            measurements=measurements, budgets=b, retired=retired
        )
    )

    report = {
        "budgets": b,
        "mode": budgets.get("mode", "warn"),
        "measurements": measurements,
        "violations": violations,
        "warnings": warnings,
    }
    return violations, warnings, report


def compare_request_counts(
    native_dir: Path,
    adaptive_dir: Path,
    *,
    y_max: int,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Compare first-load PromQL/HTTP counts; never raise a published budget."""
    from scripts.engineering.common.repo_paths import REPO_ROOT, resolve_cli_path

    rows: list[dict[str, Any]] = []
    violations: list[str] = []
    safe_native = resolve_cli_path(native_dir, root=REPO_ROOT)
    safe_adaptive = resolve_cli_path(adaptive_dir, root=REPO_ROOT)
    native = {
        path.stem: _measure_dashboard(path, y_max=y_max)
        for path in sorted(safe_native.glob(DASHBOARD_JSON_GLOB))
    }
    adaptive = {
        path.stem: _measure_dashboard(path, y_max=y_max)
        for path in sorted(safe_adaptive.glob(DASHBOARD_JSON_GLOB))
    }
    for uid in sorted(set(native) | set(adaptive)):
        left, right = native.get(uid), adaptive.get(uid)
        if left is None or right is None:
            violations.append(f"{uid}: missing Native or Adaptive measurement")
            continue
        row = {
            "uid": uid,
            "native_promql": left["first_load_promql"],
            "adaptive_promql": right["first_load_promql"],
            "native_http": left["first_paint_ops_http"],
            "adaptive_http": right["first_paint_ops_http"],
            "native_refresh": left["refresh"],
            "adaptive_refresh": right["refresh"],
        }
        rows.append(row)
        if left["refresh_seconds"] != right["refresh_seconds"]:
            violations.append(
                f"{uid}: refresh {left['refresh']!r} != Adaptive {right['refresh']!r}"
            )
    return violations, rows


def _parse_budget_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--budgets",
        type=Path,
        default=DEFAULT_BUDGETS,
        help="Path to performance-budgets.yaml",
    )
    parser.add_argument(
        "--dashboards",
        type=Path,
        default=DEFAULT_DASHBOARDS,
        help="Dashboards directory",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable report on stdout",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail even when budget mode is warn",
    )
    parser.add_argument(
        "--adaptive-dashboards",
        type=Path,
        default=DEFAULT_ADAPTIVE_DASHBOARDS,
        help="Adaptive dashboards directory used for request-count comparison",
    )
    parser.add_argument(
        "--compare-profiles",
        action="store_true",
        help="Compare Native/Adaptive request counts and refresh without relaxing budgets",
    )
    return parser.parse_args(argv)


def _append_profile_comparison(
    report: dict[str, Any],
    violations: list[str],
    *,
    budgets_path: Path,
    dashboards: Path,
    adaptive_dashboards: Path,
) -> None:
    budgets = yaml.safe_load(
        budgets_path.read_text(  # NOSONAR - confined by resolve_cli_path
            encoding="utf-8"
        )
    )
    y_max = int((budgets or {}).get("first_screen_y_max", 28))
    profile_violations, comparisons = compare_request_counts(
        dashboards,
        adaptive_dashboards,
        y_max=y_max,
    )
    report["profile_comparisons"] = comparisons
    violations.extend(profile_violations)
    report["violations"] = violations


def _print_budget_report(
    report: dict[str, Any],
    warnings: list[str],
    violations: list[str],
    *,
    as_json: bool,
) -> None:
    if as_json:
        json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return
    for measurement in report["measurements"]:
        print(
            f"{measurement['uid']}: promql={measurement['first_load_promql']} "
            f"http={measurement['first_paint_ops_http']} "
            f"range={measurement['first_screen_range_refs']} "
            f"max_expr={measurement['max_first_screen_expr_chars']} "
            f"refresh={measurement['refresh']} dual={measurement['dual_status_pairs']} "
            f"nav={measurement['nav_targets']}"
        )
    for warning in warnings:
        print(f"WARN: {warning}")
    for violation in violations:
        print(f"FAIL: {violation}")
    if not violations:
        print("OK: all performance budgets within limits")


def main(argv: list[str] | None = None) -> int:
    from scripts.engineering.common.repo_paths import REPO_ROOT, resolve_cli_path

    args = _parse_budget_args(argv)
    budgets_path = resolve_cli_path(args.budgets, root=REPO_ROOT)
    dashboards = resolve_cli_path(args.dashboards, root=REPO_ROOT)
    adaptive_dashboards = resolve_cli_path(args.adaptive_dashboards, root=REPO_ROOT)
    violations, warnings, report = evaluate(budgets_path, dashboards)
    if args.compare_profiles:
        _append_profile_comparison(
            report,
            violations,
            budgets_path=budgets_path,
            dashboards=dashboards,
            adaptive_dashboards=adaptive_dashboards,
        )
    _print_budget_report(report, warnings, violations, as_json=bool(args.json))
    mode = str(report.get("mode") or "warn")
    if violations and (mode == "error" or args.strict):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
