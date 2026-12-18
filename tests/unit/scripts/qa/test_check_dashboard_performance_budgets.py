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
"""Unit tests for dashboard performance budget checker (#6571 / F-12)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


from pathlib import Path

import yaml

from scripts.engineering.qa.check_dashboard_performance_budgets import (
    _check_primary_and_retired,
    evaluate,
)

_SHIPPED_PRIMARY_UIDS = (
    "bioetl-control-plane-v1",
    "bioetl-overview-v2",
    "bioetl-dq-v2",
    "bioetl-run-explorer-v1",
    "bioetl-incident-v1",
)


def _by_uid(*uids: str) -> dict[str, dict[str, object]]:
    return {uid: {"uid": uid} for uid in uids}


@pytest.mark.parametrize(
    "directory", ["grafana/dashboards", "grafana/dashboards-adaptive"]
)
def test_shipped_dashboards_meet_performance_budgets(directory: str) -> None:
    budgets_path = Path("docs/03-guides/dashboards/contracts/performance-budgets.yaml")
    violations, warnings, report = evaluate(
        budgets_path,
        Path(directory),
    )
    assert not violations, "\n".join(violations)
    assert report["measurements"], "expected measurements for shipped dashboards"
    uids = {m["uid"] for m in report["measurements"]}
    assert "bioetl-overview-v2" in uids
    assert "bioetl-run-explorer-v1" in uids
    assert "bioetl-incident-v1" in uids
    assert "bioetl-workflow-overview" not in uids
    assert "bioetl-alerts-slo" not in uids

    declared = list(
        yaml.safe_load(budgets_path.read_text(encoding="utf-8"))["primary_uids"]
    )
    assert declared == list(_SHIPPED_PRIMARY_UIDS)
    assert set(declared) == uids


def test_primary_uids_equal_portfolio_when_aligned() -> None:
    violations, warnings = _check_primary_and_retired(
        by_uid=_by_uid(*_SHIPPED_PRIMARY_UIDS),
        primary=list(_SHIPPED_PRIMARY_UIDS),
        retired=set(),
        budgets={"max_primary_dashboard_count": 5},
    )
    assert violations == []
    assert warnings == []


def test_primary_uids_reports_missing_portfolio_uid() -> None:
    primary = [uid for uid in _SHIPPED_PRIMARY_UIDS if uid != "bioetl-run-explorer-v1"]
    violations, _warnings = _check_primary_and_retired(
        by_uid=_by_uid(*_SHIPPED_PRIMARY_UIDS),
        primary=primary,
        retired=set(),
        budgets={"max_primary_dashboard_count": 5},
    )
    assert any(
        "missing shipped portfolio uid(s)" in item and "bioetl-run-explorer-v1" in item
        for item in violations
    ), violations


def test_primary_uids_reports_extra_uid_not_in_portfolio() -> None:
    primary = [*_SHIPPED_PRIMARY_UIDS, "bioetl-not-shipped-v9"]
    violations, _warnings = _check_primary_and_retired(
        by_uid=_by_uid(*_SHIPPED_PRIMARY_UIDS),
        primary=primary,
        retired=set(),
        budgets={"max_primary_dashboard_count": 5},
    )
    assert any(
        "extra uid(s) not in shipped portfolio" in item
        and "bioetl-not-shipped-v9" in item
        for item in violations
    ), violations


def test_primary_uids_reports_duplicate_uid() -> None:
    primary = [*_SHIPPED_PRIMARY_UIDS, "bioetl-overview-v2"]
    violations, _warnings = _check_primary_and_retired(
        by_uid=_by_uid(*_SHIPPED_PRIMARY_UIDS),
        primary=primary,
        retired=set(),
        budgets={"max_primary_dashboard_count": 5},
    )
    assert any(
        "duplicate uid(s)" in item and "bioetl-overview-v2" in item
        for item in violations
    ), violations


def test_cli_refuses_dashboard_path_outside_repository() -> None:
    from scripts.engineering.qa.check_dashboard_performance_budgets import main

    with pytest.raises(ValueError, match="refusing path outside"):
        main(["--dashboards", "/tmp", "--strict"])


def test_profile_request_count_comparison_does_not_relax_budgets() -> None:
    from scripts.engineering.qa.check_dashboard_performance_budgets import (
        compare_request_counts,
    )

    violations, rows = compare_request_counts(
        Path("grafana/dashboards"),
        Path("grafana/dashboards-adaptive"),
        y_max=28,
    )
    assert rows
    assert not violations
    _violations, _warnings, report = evaluate(
        Path("docs/03-guides/dashboards/contracts/performance-budgets.yaml"),
        Path("grafana/dashboards"),
    )
    assert report["budgets"]["refresh_seconds"] == 60
    assert report["budgets"]["worst_first_load_promql"] == 6
