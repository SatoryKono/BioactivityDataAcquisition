from __future__ import annotations

import pytest

from scripts.ops.observability.grafana import audit_live_grafana_panels as audit_subject

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("selection", "canonical"),
    [
        ("All", ".*"),
        ("audit", "audit"),
        ("workflow_audit", "audit"),
        ("a|b", "unknown"),
    ],
)
def test_incident_promql_alias_does_not_rewrite_the_handoff(
    selection: str, canonical: str
) -> None:
    config = audit_subject._parse_args(["--pipeline", selection])
    rendered = audit_subject._substitute_dashboard_tokens(
        'pipeline=~"$trb_pipe",raw=~"(${trb_pipe}|workflow_${trb_pipe})"',
        config,
        prometheus=True,
    )
    assert (
        rendered == f'pipeline=~"{canonical}",raw=~"({canonical}|workflow_{canonical})"'
    )
    assert audit_subject._substitute_dashboard_tokens("$pipeline", config) == selection


def test_selected_run_http_aliases_are_resolved() -> None:
    config = audit_subject._parse_args(
        ["--pipeline", "chembl_assay", "--run-id", "abc"]
    )
    rendered = audit_subject._substitute_dashboard_tokens(
        "?pipeline=${selected_pipeline:percentencode}&run_id=${selected_run_id:percentencode}&workflow=${workflow:csv}",
        config,
    )
    assert rendered == "?pipeline=chembl_assay&run_id=abc&workflow=All"


@pytest.mark.parametrize(
    "error_key", ("verdict", "run_verdict", "replay_readiness_now")
)
def test_query_error_is_not_successful_nonempty_http_result(error_key: str) -> None:
    spec = audit_subject.PanelAuditSpec(
        dashboard_uid="bioetl-overview-v2",
        panel_id=9002,
        title="Domains",
        source_kind="http",
        semantic_kind="http_endpoint",
        required=False,
    )
    payload: dict[str, object] = {
        error_key: "QUERY ERROR",
        "reason": "evidence_read_failed",
        "domains": [{"verdict": "QUERY ERROR"}],
    }
    status, classification, detail = audit_subject._classify_http_panel_payload(
        spec,
        payload,
    )
    assert (status, classification) == ("error", "endpoint_execution_error")
    assert "evidence_read_failed" in detail


@pytest.mark.parametrize("reason", ["deadline_exceeded", "capacity_exhausted"])
def test_selected_run_source_unavailability_classified_by_evidence(
    reason: str,
) -> None:
    """F-02: typed evidence_availability + reason, not a conflated run verdict."""
    spec = audit_subject.PanelAuditSpec(
        dashboard_uid="bioetl-overview-v2",
        panel_id=9002,
        title="Review Run Domains",
        source_kind="http",
        semantic_kind="http_endpoint",
        required=True,
    )
    payload: dict[str, object] = {
        "verdict": "QUERY ERROR",
        "evidence_availability": "UNAVAILABLE",
        "reason": reason,
        "reason_display": reason,
        "http_disposition": 504 if reason == "deadline_exceeded" else 503,
        "domains": [{"verdict": "QUERY ERROR", "reason": reason}],
    }
    status, classification, detail = audit_subject._classify_http_panel_payload(
        spec,
        payload,
    )
    assert status == "error"
    assert classification == reason
    assert reason in detail
    assert "http_disposition" in detail


def test_http_table_nested_query_error_is_not_endpoint_failure() -> None:
    """Row-level QUERY ERROR must not trip the top-level endpoint error keys."""
    spec = audit_subject.PanelAuditSpec(
        dashboard_uid="bioetl-overview-v2",
        panel_id=9100,
        title="Stage funnel",
        source_kind="http",
        semantic_kind="http_table",
        required=False,
    )
    status, classification, detail = audit_subject._classify_http_panel_payload(
        spec,
        {"rows": [{"stage_id": "silver", "verdict": "QUERY ERROR"}]},
    )
    assert (status, classification) == ("ok", "nonempty_table")
    assert "rows" in detail.lower() or "table" in detail.lower()


def test_all_regex_scope_keeps_http_catalog_value() -> None:
    config = audit_subject._parse_args([])
    assert (
        audit_subject._substitute_dashboard_tokens("${workflow:regex}", config) == ".*"
    )
    assert (
        audit_subject._substitute_dashboard_tokens("${workflow:csv}", config) == "All"
    )
    for token in ("$workflow", "${workflow}"):
        assert (
            audit_subject._substitute_dashboard_tokens(token, config, prometheus=True)
            == ".*"
        )
        assert audit_subject._substitute_dashboard_tokens(token, config) == "All"
