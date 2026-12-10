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
"""Panel 9701 run_type filter: All / single / multi (#14106, R1-04 residual).

Live Grafana was not required for this closeout. Evidence is the shipped
Incident provisioning model plus Grafana Prometheus variable formatting:

- Custom ``allValue`` is substituted as-is (not escaped) when All is selected.
- Prometheus datasource multi-value formatting joins values as
  ``(a|b)`` with regex escaping; bare ``$run_type`` therefore stays valid in
  ``=~`` matchers if multi were enabled.
- Explicit ``${run_type:regex}`` is equivalent for All/single/multi under the
  same rules; it is not required while targets use Prometheus and
  ``allValue`` is ``.*``.

The historical P1 was ``run_type=~"$run_type:csv"`` (``:csv`` outside braces),
which expanded All to ``.*:csv``. That pattern must not return.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.integration._grafana_test_support import load_dashboard

pytestmark = pytest.mark.integration

_INCIDENT = Path("grafana/dashboards/bioetl-incident-v1.json")
_CSV_OUTSIDE_BRACES = re.compile(r"\$run_type:csv")
_BARE_RUN_TYPE_MATCHER = 'run_type=~"$run_type"'


def _walk(panels: list[dict]):
    for panel in panels:
        yield panel
        yield from _walk(panel.get("panels", []))


def _panel_9701() -> dict:
    dashboard = load_dashboard(_INCIDENT)
    return next(
        panel for panel in _walk(dashboard["panels"]) if panel.get("id") == 9701
    )


def _run_type_variable() -> dict:
    dashboard = load_dashboard(_INCIDENT)
    return next(
        variable
        for variable in dashboard["templating"]["list"]
        if variable.get("name") == "run_type"
    )


def _prometheus_expand_run_type(
    *,
    selection: str | tuple[str, ...],
    all_value: str = ".*",
    format_name: str = "prometheus",
) -> str:
    """Approximate Grafana expansion for a Prometheus ``=~`` matcher value.

    ``format_name``:
    - ``prometheus``: datasource-default formatting for bare ``$run_type``
    - ``regex``: explicit ``${run_type:regex}``
    """
    if selection == "All":
        # Custom allValue skips formatters other than text/percentencode.
        return all_value
    values = (selection,) if isinstance(selection, str) else selection
    if len(values) == 1 and format_name == "prometheus":
        return values[0]
    escaped = [re.escape(value) for value in values]
    joined = "|".join(escaped)
    if len(values) == 1:
        return joined
    return f"({joined})"


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        ("All", ".*"),
        ("incremental", "incremental"),
        (("incremental", "backfill"), "(incremental|backfill)"),
    ],
)
def test_reasoned_promql_run_type_expansion_matches_prometheus_rules(
    selection: str | tuple[str, ...],
    expected: str,
) -> None:
    bare = _prometheus_expand_run_type(selection=selection, format_name="prometheus")
    regex = _prometheus_expand_run_type(selection=selection, format_name="regex")
    assert bare == expected
    assert regex == expected
    formed = f'run_type=~"{bare}"'
    assert "$__all" not in formed
    assert "All" not in formed
    assert ":csv" not in formed


def test_panel_9701_targets_use_safe_bare_run_type_not_csv_suffix() -> None:
    panel = _panel_9701()
    exprs = [target["expr"] for target in panel["targets"]]
    assert exprs, "panel 9701 must keep Prometheus targets"
    for expr in exprs:
        assert _BARE_RUN_TYPE_MATCHER in expr, expr
        assert _CSV_OUTSIDE_BRACES.search(expr) is None, expr
        assert "${run_type:csv}" not in expr
        # Literal All / $__all must not be baked into provisioning exprs.
        assert "$__all" not in expr
        assert 'run_type=~"All"' not in expr


def test_incident_run_type_variable_all_single_contract() -> None:
    variable = _run_type_variable()
    assert variable["includeAll"] is True
    assert variable["allValue"] == ".*"
    assert variable["multi"] is False
    assert variable["current"]["text"] == "All"
    assert variable["current"]["value"] == "$__all"
    # Multi (2+) is not a shipped UI mode; Prometheus formatting would still
    # keep bare $run_type valid if multi were later enabled.
    assert (
        _prometheus_expand_run_type(
            selection=("full", "sample"), format_name="prometheus"
        )
        == "(full|sample)"
    )
