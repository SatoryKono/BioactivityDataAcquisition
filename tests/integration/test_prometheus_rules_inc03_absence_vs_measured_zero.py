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
"""#14579 INC-03: absence vs measured zero for Incident panels 4/5/6/130."""

from __future__ import annotations

import pytest

from tests.integration._prometheus_rules_helpers import (
    build_record_map,
    load_control_plane_current_status_rules,
    load_observability_rules,
    recording_rules_named,
)

pytestmark = pytest.mark.integration


def test_incident_alert_counts_require_source_evidence_before_zero_fill() -> None:
    """#14579: expected pairs / UNKNOWN provider status must not synthesize zeros."""
    record_map = build_record_map(load_observability_rules())
    control_expr = str(
        record_map["bioetl_runtime_control_plane_alert_count"].get("expr", "")
    )
    provider_expr = str(
        record_map["bioetl_runtime_provider_alert_count"].get("expr", "")
    )
    assert "bioetl_runtime_pipeline_run_type_universe * 0" not in control_expr
    assert "bioetl_overview_pipeline_universe * 0" not in control_expr
    assert "bioetl_control_plane_manifest_writes_total" in control_expr
    assert "bioetl_replay_lag_seconds" in control_expr
    assert "bioetl_replay_drift_events_total" in control_expr
    assert "bioetl_control_plane_ledger_appends_total" in control_expr
    assert "bioetl_checkpoint_compatibility_events_total" in control_expr
    assert "bioetl_lineage_refs_missing_total" in control_expr
    assert "bioetl_provider_current_status * 0" not in provider_expr
    assert "bioetl_provider_health_check_provider_universe_15m" in provider_expr
    assert "bioetl_data_source_retry_exhausted_total" in provider_expr
    assert "bioetl_http_request_duration_seconds_count" in provider_expr
    assert "bioetl_rate_limiter_tokens_available" in provider_expr
    assert "bioetl_adapter_request_duration_seconds_bucket" in provider_expr
    assert "bioetl_rate_limiter_wait_seconds_bucket" in provider_expr


def test_trust_replay_blocker_pipeline_scoped_families_avoid_run_type_fanout() -> None:
    """#14578/#14579: pipeline-only Trust sources count once; no group_left fan-out."""
    payload = load_control_plane_current_status_rules()
    rules = recording_rules_named(payload, "bioetl_trust_replay_blocker_events_total")
    pipeline_scoped = {
        "ledger_append_failed",
        "checkpoint_incompatible",
        "not_reconstructable",
        "lineage_refs_missing",
    }
    run_type_scoped = {
        "manifest_write_failed",
        "replay_drift",
        "duplicate_overwrite_risk",
    }
    for rule in rules:
        family = str(rule.get("labels", {}).get("family"))
        expr = str(rule.get("expr", ""))
        labels = rule.get("labels", {})
        assert "bioetl_control_plane_run_type_universe * 0" not in expr
        assert "max by (pipeline) (bioetl_control_plane_run_type_universe) * 0" not in (
            expr
        )
        if family in pipeline_scoped:
            assert labels.get("counting_scope") == "pipeline"
            assert "label_replace(" in expr
            assert "unattributed" in expr
            assert "group_left()" not in expr
            assert "sum by (pipeline, run_type)" not in expr
            assert "sum by (pipeline)" in expr
        elif family in run_type_scoped:
            assert "counting_scope" not in labels
            assert "sum by (pipeline, run_type)" in expr
            assert "unattributed" not in expr


def test_trust_replay_blocker_integrity_requires_ratio_evidence() -> None:
    """#14579: integrity zero requires ratio samples, not expected-only universe."""
    payload = load_control_plane_current_status_rules()
    expr = str(
        build_record_map(payload)["bioetl_trust_replay_blocker_integrity"].get(
            "expr", ""
        )
    )
    assert "bioetl_control_plane_run_type_universe * 0" not in expr
    assert "bioetl_manifest_ledger_integrity_ratio" in expr
    assert "count by (pipeline, run_type)" in expr
