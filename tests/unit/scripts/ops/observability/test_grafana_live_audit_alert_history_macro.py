from __future__ import annotations

import pytest

from scripts.ops.observability.grafana import audit_live_grafana_panels as audit_subject

pytestmark = pytest.mark.unit


def test_alert_history_doublequote_defaults_to_empty_promql_string() -> None:
    config = audit_subject._parse_args([])
    rendered = audit_subject._substitute_dashboard_tokens(
        'label_replace(vector(1),"history_key",${alert_history:doublequote},"","")',
        config,
        prometheus=True,
    )
    assert rendered == 'label_replace(vector(1),"history_key","","","")'
    assert "${alert_history:doublequote}" not in rendered
