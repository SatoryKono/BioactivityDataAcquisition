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
    payload = load_observability_rules()
    record_map = build_record_map(payload)
    for domain, count in (("dq", 4), ("control_plane", 6), ("provider", 6)):
        name = f"bioetl_runtime_{domain}_alert"
        observations = recording_rules_named(payload, f"{name}_observation")
        assert len(observations) == count
        assert len({rule["labels"]["condition"] for rule in observations}) == count
        assert all("or vector(0)" not in rule["expr"] for rule in observations)
        completeness = record_map[f"{name}_complete"]["expr"]
        total = record_map[f"{name}_count"]["expr"]
        assert f"== bool {count}" in completeness
        assert f"{name}_observation" in total
        assert f"{name}_complete == 1" in total
        assert "> 0" in total
    provider = recording_rules_named(
        payload, "bioetl_runtime_provider_alert_observation"
    )
    retries = next(
        rule
        for rule in provider
        if rule["labels"]["condition"] == "provider_retries_exhausted_1h"
    )
    assert (
        "bioetl_runtime_alert_condition_provider_retries_exhausted_1h"
        in retries["expr"]
    )
    assert "or" not in retries["expr"].replace("provider", "").replace(
        "alert_condition", ""
    )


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
            assert "unattributed" not in expr
            if family == "duplicate_overwrite_risk":
                assert 'risk_type=~"duplicate|overwrite"' in expr
                assert "sum by" not in expr
            else:
                assert "sum by (pipeline, run_type)" in expr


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
