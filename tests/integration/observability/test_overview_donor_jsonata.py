"""Exercise the complete shared donor, including missing and offset dates."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml

from scripts.ops.observability.grafana._selected_run_panels import (
    CATALOG_OPTIONS_ROWS,
    RUN_CATALOG_SNAPSHOT_ROWS,
    RUN_EXPLORER_OPTIONS_ROWS,
)
from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
    _DQ_DONOR,
    _OV_DONOR,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_donor_locals_do_not_shadow_dashboard_variables(profile: str) -> None:
    root = Path(__file__).resolve().parents[3]
    model = json.loads(
        (root / "grafana" / profile / "bioetl-overview-v2.json").read_bytes()
    )
    names = {var["name"] for var in model["templating"]["list"]}
    donor = next(panel for panel in model["panels"] if panel["id"] == 9002)
    # Grafana expands dashboard variables before Infinity parses JSONata.
    for expression in (_OV_DONOR, donor["targets"][0]["root_selector"]):
        bindings = set(re.findall(r"\$(\w+)\s*:=", expression))
        assert bindings.isdisjoint(names), bindings & names


def donor_payload(start, end):
    summary = {
        "started_at": start,
        "completed_at": end,
        "execution_state": "UNFINISHED" if end is None else "SUCCESS",
        "verdict": "INCOMPLETE" if end is None else "OK",
    }
    return {
        "run_id": "example",
        "pipeline": "example",
        "run_type": "incremental",
        "started_at": start,
        "execution_state": summary["execution_state"],
        "verdict": summary["verdict"],
        "summary": [summary],
        "presentation_summary": [summary],
        "presentation_domains": [{"domain": "Runtime", "verdict": summary["verdict"]}],
        "presentation_trust": [{"trust_status": "UNKNOWN"}],
        "provider_checks": [{"provider": "example", "evidence": "PRESENT"}],
        "stage_diagnostics": [],
        "reconciliation_display": [],
        "contract_exclusions_rate": None,
    }


def evaluate_donor(payload, expression=_OV_DONOR, *, offset_date_only=False):
    node = shutil.which("node")
    module = os.environ.get("JSONATA_MODULE")
    if not node or not module or not Path(module).exists():
        pytest.skip("Set JSONATA_MODULE to exercise the real JSONata engine")
    checked_clock = datetime(2026, 11, 11, 10, tzinfo=UTC)
    # Reproduce the deployed Infinity backend's offset parsing quirk separately
    # from standard JSONata; a JS-only run missed the live 18.5h-versus-7.8h bug.
    script = "const fs=require('fs'); const q=JSON.parse(fs.readFileSync(0,'utf8')); const expr=require(q.module)(q.expr); expr.registerFunction('now',()=>q.now); expr.registerFunction('millis',()=>q.millis); if(q.offset_date_only) expr.registerFunction('toMillis',t=>Date.parse(/[+-]\\d\\d:?\\d\\d$/.test(t)?t.slice(0,10):t)); expr.evaluate(q.payload).then(x=>process.stdout.write(JSON.stringify(x))).catch(e=>{console.error(e.message);process.exit(1)});"
    result = subprocess.run(
        [node, "-e", script],
        input=json.dumps(
            {
                "module": module,
                "expr": expression.replace("${run_id:percentencode}", "-"),
                "payload": payload,
                "now": checked_clock.isoformat(),
                "millis": checked_clock.timestamp() * 1000,
                "offset_date_only": offset_date_only,
            }
        ),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("verdict", "reason", "end", "expected_duration", "expected_display"),
    [
        ("SELECT RUN", "exact_run_required", None, None, "SELECT RUN"),
        ("NO RUNS", "no_runs_in_scope", None, None, "NO RUNS"),
        ("QUERY ERROR", "deadline_exceeded", None, None, "SOURCE TIMEOUT"),
        ("QUERY ERROR", "capacity_exhausted", None, None, "SOURCE QUEUE"),
        ("QUERY ERROR", "request_failed", None, None, "SOURCE ERROR"),
        ("ERROR", None, None, None, "UNKNOWN · missing or invalid timestamps"),
        ("ERROR", None, "2026-11-11T10:00:00Z", 0, 0),
        ("ERROR", None, "2026-11-11T10:00:01.25Z", 1.25, 1.25),
    ],
)
def test_incident_duration_exposes_source_state(
    verdict, reason, end, expected_duration, expected_display
):
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
        _INC_DONOR,
    )

    payload = donor_payload("2026-11-11T10:00:00Z", end)
    payload.update(verdict=verdict, reason=reason)
    payload["presentation_summary"][0]["verdict"] = verdict
    payload["presentation_domains"] = [{"domain": "Data Quality", "verdict": "OK"}]
    rows = evaluate_donor(payload, _INC_DONOR)
    row = next(row for row in rows if row["_bioetl_frame"] == "duration")
    assert row["Run duration"] == expected_duration
    assert row["Duration display"] == expected_display
    assert row["Duration status"] == (
        expected_display if expected_duration is None else None
    )
    if verdict == "ERROR":
        status = next(row for row in rows if row["_bioetl_frame"] == "status")
        domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
        assert status["status_display"] == "ERROR"
        assert domain["verdict"] == "OK" and domain["domain"] == "Data Quality"


@pytest.mark.parametrize(
    "availability, cached, expected_link",
    [
        ("AVAILABLE", False, True),
        ("legacy_no_snapshot", True, True),
        ("UNAVAILABLE", False, False),
        ("UNAVAILABLE", True, False),
    ],
)
def test_provider_report_action_requires_saved_report(
    availability, cached, expected_link
):
    run_id = "9e36e5b0-f44e-4d11-b8bf-1f888a7b62ca"
    payload = donor_payload("2026-11-11T09:00:00Z", "2026-11-11T09:10:00Z")
    payload.update(
        run_id=run_id, pipeline="chembl_assay", evidence_availability=availability
    )
    if cached:
        payload["presentation_domains"].append(
            {"domain": "Provider", "reason": "cached_bronze_no_remote_probe"}
        )
    rows = evaluate_donor(payload)
    provider = next(row for row in rows if row.get("_bioetl_frame") == "provider")
    label = provider["report_label"]
    if expected_link:
        assert label == (
            "[Open report](/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/"
            f"pipeline-run-report-artifact?pipeline=chembl_assay&run_id={run_id}"
            "&format=pipeline_run_report_json)"
        )
    else:
        assert label == "No saved report"


@pytest.mark.parametrize("scope", ["All", "$__all", ".*", "chembl_assay"])
def test_failed_request_scope_is_not_an_indexed_pipeline(scope):
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    run_id = "6d772e1f-13f7-59d3-8f08-0acb8cb609fd"
    payload = unavailable_status(scope, run_id, "QUERY ERROR", "deadline_exceeded")
    rows = evaluate_donor(payload)
    identity = {
        row["parameter"]: row["value"]
        for row in rows
        if row["_bioetl_frame"] == "identity"
    }
    assert identity["Pipeline"] == "SOURCE TIMEOUT"
    assert identity["Run ID"] == run_id


def test_legacy_success_keeps_recorded_pipeline_in_identity():
    payload = donor_payload("2026-12-04T18:24:00Z", "2026-12-04T18:24:08Z")
    payload["pipeline"] = "chembl_target_protein_classification"
    rows = evaluate_donor(payload)
    identity = {
        row["parameter"]: row["value"]
        for row in rows
        if row["_bioetl_frame"] == "identity"
    }
    assert identity["Pipeline"] == payload["pipeline"]


def test_run_catalog_snapshot_preserves_labels_values_and_order_across_freshness():
    options = [
        {"text": "SELECT RUN", "value": "-"},
        {
            "text": 'long run with "quotes" and \\ path',
            "value": "run-1",
            "status": "OK",
        },
        {"text": "authored [STALE catalog] inside a label", "value": "run-2"},
    ]
    fresh = {"items": options, "catalog": {"state": "fresh"}}
    stale = {
        "items": [
            {**item, "text": f"{item['text']} [STALE catalog]"} for item in options
        ],
        "catalog": {"state": "stale"},
    }
    fresh_rows = evaluate_donor(fresh, RUN_CATALOG_SNAPSHOT_ROWS)
    stale_rows = evaluate_donor(stale, RUN_CATALOG_SNAPSHOT_ROWS)
    assert fresh_rows[0]["text"] == "FRESH"
    assert stale_rows[0]["text"] == "STALE"
    assert json.loads(fresh_rows[0]["value"]) == {"items": options, "state": "fresh"}
    assert json.loads(stale_rows[0]["value"]) == {"items": options, "state": "stale"}


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_workflow_passport_selector_omits_missing_and_untrusted_urls(profile):
    model = json.loads(
        (Path("grafana") / profile / "bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in model["panels"] if p["id"] == 3010)
    selector = panel["targets"][0]["root_selector"]
    origin = "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/04-reference/passports/"
    valid = origin + "workflows/chembl-core.md"
    urls = [
        "",
        "N/A",
        "—",
        "-",
        None,
        "https://example.com/workflow.md",
        origin + "pipelines/chembl-assay.md",
        valid,
    ]
    payload = {
        "index_state": "fresh",
        "items": [
            {
                "run_id": f"9e36e5b0-f44e-4d11-b8bf-{index:012d}",
                "pipeline": "chembl_assay",
                "workflow_id": "chembl_core" if value == valid else "",
                "workflow_passport_url": value,
                "pipeline_passport_url": origin + "pipelines/chembl-assay.md",
                "report_url": "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/report",
                "report_label": "Open report",
            }
            for index, value in enumerate(urls)
        ],
    }
    rows = evaluate_donor(payload, selector)
    assert [row["workflow_passport_url"] for row in rows] == [""] * (len(urls) - 1) + [
        valid
    ]
    assert rows[-1]["workflow_passport_path"] == valid.removeprefix(
        "https://github.com/SatoryKono/BioactivityDataAcquisition/"
    )
    assert all(
        row["pipeline_passport_url"].endswith("/pipelines/chembl-assay.md")
        and row["report_label"] == "Open report"
        for row in rows
    )


@pytest.mark.parametrize(
    ("payload", "badge", "sentinel"),
    [
        ({"items": [], "catalog": {"state": "fresh"}}, "EMPTY", "NO RUNS"),
        (
            {"status": "unavailable", "catalog": {"state": "unavailable"}},
            "UNAVAILABLE",
            "Catalog unavailable",
        ),
    ],
)
def test_run_catalog_snapshot_distinguishes_empty_and_unavailable(
    payload, badge, sentinel
):
    rows = evaluate_donor(payload, RUN_CATALOG_SNAPSHOT_ROWS)
    assert rows[0]["text"] == badge
    projection = json.loads(rows[0]["value"])
    options = [{"text": sentinel, "value": "-"}]
    assert projection == {"items": options, "state": badge.lower()}
    if badge == "UNAVAILABLE":
        with pytest.raises(subprocess.CalledProcessError) as error:
            evaluate_donor(projection, CATALOG_OPTIONS_ROWS)
        assert "Selector catalog unavailable" in error.value.stderr
    else:
        assert evaluate_donor(projection, CATALOG_OPTIONS_ROWS) == options


@pytest.mark.parametrize("state", ["fresh", "stale"])
def test_run_explorer_deduplicates_option_pairs_in_order(state: str) -> None:
    sentinel = {"text": "SELECT RUN", "value": "-"}
    first = {"text": "same short label", "value": "run-1"}
    second = {"text": "same short label", "value": "run-2"}
    snapshot = {
        "state": state,
        "items": [sentinel] * 5 + [first, {**first, "status": "OK"}, second],
    }
    assert evaluate_donor(snapshot, RUN_EXPLORER_OPTIONS_ROWS) == [
        sentinel,
        first,
        second,
    ]


@pytest.mark.parametrize("cache_state", ["fresh", "stale", "unavailable"])
def test_context_separates_cache_freshness_from_saved_assessment_and_run_result(
    cache_state,
):
    payload = donor_payload(None, None)
    payload["summary"][0]["evaluation_at"] = "2026-11-11T08:00:00+00:00"
    payload["status_cache"] = {"state": cache_state, "fresh_seconds": 30}
    rows = evaluate_donor(payload)
    context = next(r for r in rows if r["_bioetl_frame"] == "selection_context")
    assert (
        "Cache "
        + {"fresh": "FRESH", "stale": "STALE", "unavailable": "UNKNOWN"}[cache_state]
        in context["evidence_freshness"]
    )
    assert "2026-11-11 08:00 +00:00" in context["evidence_freshness"]
    assert len(context["evidence_freshness"]) <= 90
    assert context["execution_state"] == "UNFINISHED"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    ("uid", "panel_id"), [("bioetl-overview-v2", 99), ("bioetl-dq-v2", 9400)]
)
def test_context_columns_match_contract_and_evaluated_donor(profile, uid, panel_id):
    payload = donor_payload(None, None)
    payload["summary"][0]["evaluation_at"] = "2026-11-11T08:00:00Z"
    dashboard = json.loads(Path(f"grafana/{profile}/{uid}.json").read_text())
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    panel = source = panels[panel_id]
    visited = set()
    while source.get("datasource", {}).get("uid") == "-- Dashboard --":
        assert source["id"] not in visited, "Dashboard donor cycle"
        visited.add(source["id"])
        assert len(source["targets"]) == 1
        handoff = source["targets"][0]
        assert handoff["withTransforms"] is False, "Context must consume raw evidence"
        source = panels[handoff["panelId"]]
    assert source["datasource"]["uid"] == "bioetl-ops-http"
    target = source["targets"][0]
    assert target["parser"] == "backend"
    context = next(
        row
        for row in evaluate_donor(payload, target["root_selector"])
        if row["_bioetl_frame"] == "selection_context"
    )
    assert context["context"]
    assert datetime.fromisoformat(context["context_checked_at"]) == datetime(
        2026, 11, 11, 10, tzinfo=UTC
    )
    assert context["saved_assessment_at"] == "2026-11-11T08:00:00Z"
    assert context["assessment_age_seconds"] == 7200
    transforms = panel["transformations"]
    fields = next(
        t["options"]["include"]["names"]
        for t in transforms
        if t["id"] == "filterFieldsByName"
    )
    assert set(fields) <= context.keys(), (
        "Visible context columns must exist in the executed HTTP donor"
    )
    rename = next(
        t["options"]["renameByName"] for t in transforms if t["id"] == "organize"
    )
    contract = yaml.safe_load(
        Path(
            "docs/03-guides/dashboards/contracts/panel-content-contract.yaml"
        ).read_text(encoding="utf-8")
    )
    required = contract["dashboards"][uid]["panels"][str(panel_id)]["required_columns"]
    assert required == [rename.get(field, field) for field in fields]


@pytest.mark.parametrize(
    ("saved", "seconds"),
    [
        (None, None),
        ("2026-11-11T08:00:00Z", 7200),
        ("2026-11-11T11:00:00+03:00", 7200),
        ("2026-11-11T11:00:00Z", None),
    ],
)
@pytest.mark.parametrize("offset_date_only", [False, True])
def test_saved_assessment_age_uses_its_clock_not_reader_cache(
    saved, seconds, offset_date_only
):
    payload = donor_payload(None, None)
    payload["summary"][0]["evaluation_at"] = saved
    payload["status_cache"] = {"state": "fresh", "fresh_seconds": 30}
    rows = evaluate_donor(payload, offset_date_only=offset_date_only)
    context = next(row for row in rows if row["_bioetl_frame"] == "selection_context")
    assert context.get("saved_assessment_at") == saved
    assert context["assessment_age_seconds"] == seconds


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_selected_run_without_manifest_keeps_missing_state(profile):
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = json.loads(path.read_bytes())["panels"]
    target = next(p for p in panels if p["id"] == 9408)["targets"][0]
    for anchors in ([], [{"present": False, "status": "TELEMETRY MISSING"}] * 44):
        payload = {
            "summary": {"overall_status": "TELEMETRY MISSING"},
            "selected_run_id": "example",
            "rows": anchors,
        }
        (prompt,) = evaluate_donor(payload, target["root_selector"])
        assert prompt["status"] == "TELEMETRY MISSING"
        assert prompt["present"] is None
        assert "manifest" in prompt["value_full"]


def test_cached_bronze_note_does_not_invent_a_probe_time_from_completion():
    payload = donor_payload("2026-11-11T07:00:00Z", "2026-11-11T08:00:00Z")
    payload["presentation_domains"] = [
        {"domain": "Provider", "reason": "cached_bronze_no_remote_probe"}
    ]
    row = next(
        row for row in evaluate_donor(payload) if row["_bioetl_frame"] == "provider"
    )
    assert (
        row["provider_check_note"]
        == "Cached Bronze; API not called. Probe time: N/A (not performed)."
    )
    assert "08:00" not in row["provider_check_note"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_evidence_collapses_unselected_anchors_without_inventing_a_pass(profile):
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    target = next(p for p in dashboard["panels"] if p["id"] == 9408)["targets"][0]
    assert target["parser"] == "backend"
    expression = target["root_selector"]
    anchors = [
        {"name": "present", "priority": 0, "present": True},
        {"name": "later", "priority": 2, "present": False},
        {"name": "zeta", "priority": 1, "present": False},
        {"name": "alpha", "priority": 1, "present": False},
    ]
    rows = evaluate_donor(
        {"summary": {"overall_status": "SELECT RUN"}, "rows": anchors * 44}, expression
    )
    assert len(rows) == 1
    assert rows[0]["status"] == "SELECT RUN" and rows[0]["present"] is None
    assert rows[0]["value_full"] == "Choose a Run ID in Run Explorer"
    selected = evaluate_donor(
        {"summary": {"overall_status": "OK"}, "rows": anchors}, expression
    )
    assert [row["name"] for row in selected] == ["alpha", "zeta", "later", "present"]
    missing = evaluate_donor(
        {"summary": {"overall_status": "OK"}, "rows": []}, expression
    )
    assert len(missing) == 1 and missing[0]["status"] == "UNKNOWN"
    assert missing[0]["value_full"] == "No anchor evidence returned"
    assert missing[0]["present"] is None


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    ("payload", "state"),
    [
        ({"status": "scope_resolve_timeout"}, "SOURCE TIMEOUT"),
        ({"status": "evidence_build_timeout"}, "SOURCE TIMEOUT"),
        ({"status": "unavailable", "reason": "deadline_exceeded"}, "SOURCE TIMEOUT"),
        ({"status": "unavailable", "reason": "capacity_exhausted"}, "SOURCE QUEUE"),
        ({"status": "unavailable", "reason": "shutting_down"}, "SOURCE QUEUE"),
        ({"status": "unavailable", "reason": "backend_unavailable"}, "SOURCE ERROR"),
        ({"summary": {"overall_status": "QUERY ERROR"}}, "SOURCE ERROR"),
    ],
)
def test_replay_evidence_source_failure_is_not_empty_selection(profile, payload, state):
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = json.loads(path.read_bytes())["panels"]
    target = next(p for p in panels if p["id"] == 9408)["targets"][0]
    rows = evaluate_donor(payload, target["root_selector"])
    assert len(rows) == 1 and rows[0]["status"] == state
    assert rows[0]["value_full"] == "Retry the evidence query"
    assert rows[0]["present"] is None


@pytest.mark.parametrize(
    ("state", "reason", "display"),
    [
        ("SELECT RUN", "exact_run_required", "SELECT RUN"),
        ("NO RUNS", "no_runs_in_scope", "NO RUNS"),
        ("QUERY ERROR", "request_failed", "SOURCE ERROR"),
        ("QUERY ERROR", "deadline_exceeded", "SOURCE TIMEOUT"),
        ("QUERY ERROR", "capacity_exhausted", "SOURCE QUEUE"),
    ],
)
@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_full_replay_donor_preserves_gap_and_error_frames_with_null_reason_count(
    state, reason, display, profile
):
    from bioetl.interfaces.http.selected_run_status import unavailable_status

    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    target = next(p for p in dashboard["panels"] if p["id"] == 9418)["targets"][0]
    assert target["parser"] == "backend"
    payload = unavailable_status(".*", "-", state, reason)
    rows = evaluate_donor(payload, target["root_selector"])
    assert {row["run_id"] for row in rows} == {"-"}
    if state == "QUERY ERROR":
        selected = unavailable_status(".*", "run-fixture", state, reason)
        failure = evaluate_donor(selected, target["root_selector"])
        assert {r["run_id"] for r in failure} == {"run-fixture"}
        assert any(
            r["_bioetl_frame"] == "replay_checks" and r["reason"] == reason
            for r in failure
        )
    readiness = next(row for row in rows if row["_bioetl_frame"] == "replay_readiness")
    trust = next(row for row in rows if row["_bioetl_frame"] == "trust")
    assert readiness["verdict"] == state
    assert trust["trust_status"] == display
    # The retired self-link field remains null. Verify the visible column.
    panel = next(p for p in dashboard["panels"] if p["id"] == 9418)
    transform = {step["id"]: step["options"] for step in panel["transformations"]}
    columns = transform["filterFieldsByName"]["include"]["names"]
    assert "reasons_text" in columns and "trust_action_note" not in columns
    assert not transform["organize"]["excludeByName"].get("reasons_text")
    assert trust["trust_action_note"] is None
    if state == "SELECT RUN":
        action = "Choose a Run ID in Run Explorer"
        assert readiness["explanation"] == action
        assert trust["reasons_text"] == action
        checks_panel = next(p for p in dashboard["panels"] if p["id"] == 9423)
        reason_override = next(
            item
            for item in checks_panel["fieldConfig"]["overrides"]
            if item["matcher"]["options"] == "Reason"
        )
        mappings = next(
            item["value"]
            for item in reason_override["properties"]
            if item["id"] == "mappings"
        )
        assert mappings[0]["options"][reason]["text"] == action
    else:
        assert (
            payload["presentation_trust"][0]["trust_reasons_action"] == "Not assessed"
        )
        assert trust["reasons_text"] == reason
        assert trust["reasons_count"] is None
    if state == "QUERY ERROR":
        assert readiness["explanation"] == "Retry the evidence query"
    checks = [row for row in rows if row["_bioetl_frame"] == "replay_checks"]
    assert len(checks) == 1
    assert checks[0]["code"] == "selection"
    assert checks[0]["result"] == "n/a"
    assert checks[0]["reason"] == reason


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    ("status", "all_verified", "family_supported", "verdict", "action"),
    [
        ("success", True, True, "READY", "Review the passed checks before replay"),
        ("running", True, True, "BLOCKED", "First blocker: terminal status"),
        ("success", False, True, "INSUFFICIENT", "Review unverified checks"),
        ("success", True, False, "UNSUPPORTED", "Review the supported replay modes"),
    ],
)
def test_replay_actions_keep_every_standard_check(
    profile, status, all_verified, family_supported, verdict, action
):
    from bioetl.application.services.control_plane.manifest.diagnostics.selected_run_replay_readiness import (
        project_selected_run_replay_readiness,
    )
    from bioetl.interfaces.http._selected_run_presentation import _readiness_fields

    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    donor = next(p for p in json.loads(path.read_bytes())["panels"] if p["id"] == 9418)
    hashes = {
        "effective_config_hash": "config",
        "dependency_lock_hash": "dependencies",
        "input_snapshot_fingerprint": "inputs",
    }
    probes = [
        {"code": "pipeline_run_report_json", "result": "pass"},
        {"code": "pipeline_run_report_md", "result": "pass"},
    ]
    snapshot = project_selected_run_replay_readiness(
        identity={"status": status, "run_type": "full", "run_id": "run-fixture"},
        manifest={
            **hashes,
            "replay_capability": "exact_replay_supported",
            "exact_replay_supported": family_supported,
            "objects": dict.fromkeys(hashes, True) if all_verified else {},
        },
        inventory_present=True,
        artifact_probes=probes,
    )
    assert snapshot["verdict"] == verdict
    rows = evaluate_donor(
        {
            **_readiness_fields(snapshot),
            "presentation_trust": [{"trust_status": "WARN", "reasons_count": 1}],
        },
        donor["targets"][0]["root_selector"],
    )
    readiness = next(row for row in rows if row["_bioetl_frame"] == "replay_readiness")
    trust = next(row for row in rows if row["_bioetl_frame"] == "trust")
    checks = [row for row in rows if row["_bioetl_frame"] == "replay_checks"]
    assert readiness["verdict"] == verdict
    assert readiness["explanation"].startswith(action)
    assert trust["trust_status"] == "WARN"
    assert len(checks) == len(snapshot["checks"]) == 9
    assert {row["code"] for row in checks} == {
        check["code"] for check in snapshot["checks"]
    }
    if verdict == "BLOCKED":
        assert checks[0]["code"] == "terminal_status"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize("generator", ["phase25", "exact_replay"])
def test_replay_generators_preserve_backend_donor_and_dashboard_children(
    profile, generator
):
    from scripts.ops.observability.grafana._replay_readiness_design import (
        stamp_exact_replay_queries,
    )
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
        apply_control_plane,
    )

    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    shipped = deepcopy(
        next(p for p in dashboard["panels"] if p["id"] == 9418)["targets"]
    )
    apply_control_plane(dashboard)
    if generator == "exact_replay":
        stamp_exact_replay_queries(dashboard)
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    target = panels[9418]["targets"][0]
    assert target["parser"] == "backend"
    assert "uql" not in target
    assert target["root_selector"] == shipped[0]["root_selector"]
    assert target["url"] == shipped[0]["url"]
    for pid, frame in ((9422, "replay_readiness"), (9423, "replay_checks")):
        child = panels[pid]
        assert child["datasource"]["uid"] == "-- Dashboard --"
        assert child["targets"][0]["panelId"] == 9418
        assert frame in json.dumps(child["transformations"])


@pytest.mark.parametrize(
    ("start", "end", "duration"),
    [
        (None, None, "Not recorded"),
        ("2026-11-11T10:00:00+00:00", None, "Not recorded"),
        (None, "2026-11-11T10:00:00Z", "Not recorded"),
        ("2026-11-11T10:00:00Z", "2026-11-11T10:03:10Z", "3 min 10 s"),
        ("2026-11-11T10:00:00+00:00", "2026-11-11T10:03:10+00:00", "3 min 10 s"),
        ("2026-11-11T13:00:00.123+03:00", "2026-11-11T10:03:10.623Z", "3 min 11 s"),
        ("2026-11-11T05:00:00-0500", "2026-11-11T11:00:00+0100", "0 s"),
        (
            "2026-11-11T10:03:00Z",
            "2026-11-11T10:00:00Z",
            "Not recorded",
        ),
    ],
)
def test_full_overview_donor_keeps_context_with_missing_or_offset_dates(
    start, end, duration
):
    rows = evaluate_donor(donor_payload(start, end))
    identity = {
        r["parameter"]: r["value"] for r in rows if r["_bioetl_frame"] == "identity"
    }
    assert identity["Run duration"] == duration
    context = next(r for r in rows if r["_bioetl_frame"] == "selection_context")
    assert context["context"] == "AUTO · latest run in scope"
    assert context["execution_state"] == ("UNFINISHED" if end is None else "SUCCESS")


def test_full_donor_provider_age_uses_clock_and_offset():
    completed = (
        datetime(2026, 11, 11, 10, tzinfo=UTC) - timedelta(seconds=90)
    ).isoformat()
    rows = evaluate_donor(donor_payload(None, completed))
    provider = next(r for r in rows if r["_bioetl_frame"] == "provider")
    assert provider["observed_display"] == "1 min ago"


def test_full_donor_empty_catalog_keeps_explained_context():
    payload = donor_payload(None, None)
    payload.update(
        run_id="-",
        reason="no_runs_in_scope",
        summary=[],
        presentation_summary=[],
        presentation_domains=[],
        provider_checks=[],
    )
    rows = evaluate_donor(payload)
    context = next(r for r in rows if r["_bioetl_frame"] == "selection_context")
    assert context["context"] == "NO RUN · empty scope"


@pytest.mark.parametrize(
    "limits,expected",
    [
        (None, "Limits unavailable; check config"),
        (0.05, "Accounting incomplete; inspect stages"),
    ],
)
def test_unknown_exclusions_explain_the_gap_instead_of_inventing_zero(limits, expected):
    payload = donor_payload(None, None)
    payload.update(
        contract_exclusions_status="UNKNOWN",
        contract_exclusions_soft_limit=limits,
        contract_exclusions_hard_limit=limits,
    )
    rows = evaluate_donor(payload)
    exclusions = next(row for row in rows if row["_bioetl_frame"] == "exclusions")
    assert exclusions["status"] == "UNKNOWN"
    assert exclusions["detail"] == expected


@pytest.mark.parametrize(
    ("verdict", "reason", "exclusion_status", "recon_status", "detail"),
    [
        ("SELECT RUN", "exact_run_required", "SELECT RUN", "N/A", "N/A — Choose a run"),
        (
            "NO RUNS",
            "no_runs_in_scope",
            "NO RUNS",
            "NO RECORDS",
            "NO RECORDS — No runs in scope",
        ),
        (
            "QUERY ERROR",
            "deadline_exceeded",
            "SOURCE TIMEOUT",
            "SOURCE TIMEOUT",
            "SOURCE TIMEOUT — deadline_exceeded",
        ),
        (
            "QUERY ERROR",
            "capacity_exhausted",
            "SOURCE QUEUE",
            "SOURCE QUEUE",
            "SOURCE QUEUE — capacity_exhausted",
        ),
        (
            "QUERY ERROR",
            "request_failed",
            "SOURCE ERROR",
            "SOURCE ERROR",
            "SOURCE ERROR — request_failed",
        ),
        ("INCOMPLETE", "ledger_missing", "UNKNOWN", "UNKNOWN", "Run ledger missing"),
    ],
)
def test_overview_source_gaps_override_calculated_values(
    verdict, reason, exclusion_status, recon_status, detail
):
    payload = donor_payload(None, None)
    payload.update(
        verdict=verdict,
        reason=reason,
        reconciliation_display=[
            {"step_id": "stale-step", "result": "OK", "meaning": "stale evidence"}
        ],
        contract_exclusions_status="OK",
        contract_exclusions_rate=0,
        contract_exclusions_soft_limit=0.05,
        contract_exclusions_hard_limit=0.10,
    )
    rows = evaluate_donor(payload)
    exclusions = next(row for row in rows if row["_bioetl_frame"] == "exclusions")
    recon = next(row for row in rows if row["_bioetl_frame"] == "reconciliation")
    assert exclusions["status"] == exclusion_status
    assert exclusions["detail"] == detail
    assert recon["result"] == recon_status
    assert recon["step_id"] == "—"
    assert recon["meaning"] != "stale evidence"


@pytest.mark.parametrize("excluded", [0, 1, 5, 101])
def test_overview_preserves_measured_exclusion_rate(excluded):
    payload = donor_payload(None, None)
    payload.update(
        contract_exclusions_status="CRIT" if excluded == 101 else "OK",
        contract_exclusions_rate=excluded / 100,
        quality_evidence={"funnel": [{"stage_id": "bronze", "records_out": 100}]},
    )
    exclusions = next(
        row for row in evaluate_donor(payload) if row["_bioetl_frame"] == "exclusions"
    )
    assert exclusions["detail"] == f"{excluded}% of Bronze output"


def test_provider_scope_and_exclusion_thresholds_share_the_saved_run_frame():
    payload = donor_payload(None, None)
    payload["provider_checks"] = [
        {"provider": "chembl", "evidence": "PRESENT", "check_result": "OK"},
        {"provider": "uniprot", "evidence": "PRESENT", "check_result": "WARN"},
    ]
    payload.update(
        contract_exclusions_status="WARN",
        contract_exclusions_rate=0.05,
        contract_exclusions_soft_limit=0.05,
        contract_exclusions_hard_limit=0.10,
    )
    rows = evaluate_donor(payload)
    providers = [row for row in rows if row["_bioetl_frame"] == "provider"]
    assert [row["provider"] for row in providers] == ["chembl", "uniprot"]
    assert providers[0]["provider_check_scope"] == "First provider: chembl"
    assert providers[0]["check_result_display"] == "OK"
    exclusions = next(row for row in rows if row["_bioetl_frame"] == "exclusions")
    assert exclusions["status"] == "WARN"
    assert exclusions["detail"] == "5% of Bronze output"
    assert exclusions["limits"] == "Config: WARN ≥ 5% · CRIT ≥ 10%"


def test_long_reason_shows_complete_operator_facing_text():
    """F-06: visible Reason cells keep the full explanation (no $preview cut)."""
    payload = donor_payload(None, None)
    explanation = "Mismatch between saved and current identity. " * 8
    payload["presentation_domains"][0].update(reason_display=explanation)
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert explanation in domain["run_reason"]
    assert domain["reason_display"] == explanation
    assert domain["domain_reason_brief"] == explanation
    assert domain["run_reason_brief"] == domain["run_reason"]
    assert "…" not in domain["domain_reason_brief"]
    assert "…" not in domain["run_reason_brief"]
    card = domain["run_status_card"]
    assert explanation in card
    assert "…" not in card
    assert "colspan=2" in card
    assert "<strong>Reason</strong>" in card


@pytest.mark.parametrize(
    ("domain_name", "reason", "display"),
    [
        (
            "Workflow",
            "workflow_parent_not_finalized",
            "Parent workflow completion has not been recorded",
        ),
        (
            "Provider",
            "run_preflight_provider_observation",
            "Provider: saved preflight observation",
        ),
    ],
)
def test_run_reason_alias_is_applied_without_truncation(domain_name, reason, display):
    payload = donor_payload(None, None)
    payload["presentation_domains"] = [
        {
            "domain": domain_name,
            "verdict": "INCOMPLETE",
            "reason": reason,
            "reason_display": reason,
        }
    ]
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert domain["run_reason_brief"] == display
    assert domain["run_reason"] == domain_name + ": " + reason
    assert domain["reason_display"] == reason


def test_domain_provider_reason_alias_keeps_full_display():
    payload = donor_payload(None, None)
    reason = "run_preflight_provider_observation"
    payload["presentation_domains"] = [
        {
            "domain": "Provider",
            "verdict": "WARN",
            "reason": reason,
            "reason_display": reason,
        }
    ]
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert domain["domain_reason_brief"] == "Provider preflight check"
    assert domain["verdict"] == "WARN"
    assert domain["reason_display"] == reason
    assert domain["run_reason"] == "Provider: " + reason


@pytest.mark.parametrize("reason", ["workflow_failed", "Parent workflow failed"])
def test_workflow_failure_is_readable_without_changing_the_error_verdict(reason):
    payload = donor_payload(None, None)
    payload["presentation_summary"][0].update(
        verdict="ERROR", execution_state="SUCCESS"
    )
    payload["presentation_domains"] = [
        {
            "domain": "Workflow",
            "verdict": "ERROR",
            "reason": "workflow_failed",
            "reason_display": reason,
        }
    ]
    payload["reconciliation_display"] = [
        {
            "step_id": "reconcile_assay_target",
            "result": "FAILED",
            "meaning": "ValueError: 433 unmatched source rows; mutation blocked",
        }
    ]
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    failure = next(row for row in rows if row["_bioetl_frame"] == "reconciliation")
    assert domain["run_reason_brief"] == "Parent workflow failed"
    assert domain["run_parent_workflow"] == "ERROR"
    assert domain["run_verdict"] == "ERROR"
    assert domain["execution_state"] == "SUCCESS"
    card = domain["run_status_card"]
    assert "<strong>Processing</strong><br>SUCCESS" in card
    assert "<strong>Parent workflow</strong><br>ERROR" in card
    assert "<strong>Overall verdict</strong><br>ERROR" in card
    assert "Parent workflow failed" in card
    assert failure["step_id"] == "reconcile_assay_target"
    assert failure["meaning"] == payload["reconciliation_display"][0]["meaning"]


def _recent_selector(profile: str) -> str:
    root = Path(__file__).resolve().parents[3]
    model = json.loads(
        (root / "grafana" / profile / "bioetl-run-explorer-v1.json").read_bytes()
    )
    panel = next(panel for panel in model["panels"] if panel["id"] == 3010)
    return panel["targets"][0]["root_selector"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recent_projection_preserves_provider_prefixes_and_raw_identity(
    profile: str,
) -> None:
    pipelines = (
        "chembl_publication",
        "pubmed_publication",
        "openalex_publication",
        "crossref_publication",
        "chembl_publication_similarity",
    )
    # Colliding short run labels must still resolve to distinct full UUIDs.
    items = [
        {
            "pipeline": pipeline,
            "provider": pipeline.partition("_")[0],
            "run_id": f"6d772e1f-13f7-59d3-8f08-{index:012x}",
        }
        for index, pipeline in enumerate(pipelines)
    ]
    rows = evaluate_donor(
        {"index_state": "ok", "items": items}, _recent_selector(profile)
    )
    for row, item in zip(rows, items, strict=True):
        assert row["catalog_label"] == item["pipeline"]
        assert "pipeline_label" not in row
        assert row["pipeline"] == item["pipeline"]
        assert row["run_id"] == item["run_id"]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recent_projection_requires_complete_identity_for_actions(profile: str) -> None:
    run_id = "6d772e1f-13f7-59d3-8f08-0acb8cb609fd"
    valid = {"pipeline": "chembl_target", "provider": "chembl", "run_id": run_id}
    invalid = [dict(valid, run_id="invalid-id"), dict(valid, pipeline="")]
    rows = evaluate_donor(
        {"index_state": "ok", "items": [valid, *invalid]},
        _recent_selector(profile),
    )
    assert rows[0]["run_id"] == run_id
    for row in rows[1:]:
        assert row == {"index_label": "IDENTITY_UNHEALTHY"}


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recent_refresh_warning_for_empty_and_nonempty_pages(profile):
    at = "2026-09-26T12:00:00+00:00"
    page = {"index_state": "stale", "snapshot_last_success_at": at, "items": []}
    selector = _recent_selector(profile)
    empty = evaluate_donor(page, selector)
    assert "STALE" in empty[0]["catalog_label"]
    assert at in empty[0]["index_label"]
    row = {
        "pipeline": "chembl_assay",
        "run_id": "6d772e1f-13f7-59d3-8f08-0acb8cb609fd",
        "report_label": "Open report",
    }
    rows = evaluate_donor({**page, "items": [row]}, selector)
    result = rows[0] if isinstance(rows, list) else rows
    assert result["catalog_label"] == "STALE · chembl_assay"
    assert result["pipeline"] == row["pipeline"]
    assert at in result["report_label"]
    assert "REFRESH FAILED" in result["report_label"]


def test_exact_donor_landing_prompts_for_a_run() -> None:
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    payload = unavailable_status(".*", "-", "SELECT RUN", "exact_run_required")
    rows = evaluate_donor(payload)
    context = next(row for row in rows if row["_bioetl_frame"] == "selection_context")
    assert context["context"] == "SELECT RUN"
    assert context["verdict"] == "SELECT RUN"
    summary = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert summary["run_reason_brief"] == "Choose a Run ID"
    assert "SELECT RUN" in summary["run_status_card"]
    assert "Choose a Run ID" in summary["run_status_card"]


@pytest.mark.parametrize(
    ("pipeline", "reason", "expected"),
    [
        ("chembl_activity", None, "EXPLICIT · Run ID"),
        ("All", None, "EXPLICIT · Run ID"),
        (
            "pubmed_publication",
            "run_not_found",
            "EXPLICIT · Run not found in Pipeline — choose All",
        ),
    ],
)
def test_exact_context_explains_pipeline_scope(pipeline, reason, expected):
    from scripts.ops.observability.grafana._run_selection_context import (
        RUN_SELECTION_CONTEXT,
    )

    payload = {
        "run_id": "run-a",
        "pipeline": pipeline if reason else "chembl_activity",
        "reason": reason,
        "verdict": "UNKNOWN" if reason else "OK",
    }
    expression = RUN_SELECTION_CONTEXT.replace(
        "${run_id:percentencode}", "run-a"
    ).replace("${pipeline:percentencode}", pipeline)
    context = evaluate_donor(payload, expression)[0]
    assert context["context"] == expected
    assert context["run_id"] == "run-a"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    ("uid", "donor_id"), [("bioetl-overview-v2", 9002), ("bioetl-dq-v2", 9406)]
)
@pytest.mark.parametrize(
    ("requested_pipeline", "payload_pipeline", "expected"),
    [
        (
            "chembl_target_component",
            "chembl_target_component",
            "EXPLICIT · Run identity mismatch — check Pipeline or choose All",
        ),
        (
            "%24__all",
            "chembl_target",
            "EXPLICIT · Run identity mismatch — inspect evidence",
        ),
        (
            ".%2A",
            ".*",
            "EXPLICIT · Run identity mismatch — inspect evidence",
        ),
    ],
)
def test_exact_context_explains_identity_refusal(
    profile, uid, donor_id, requested_pipeline, payload_pipeline, expected
):
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    # The actual exact-run refusal echoes the requested scope and identity.
    # The context must disclose the integrity refusal even when they match.
    payload = unavailable_status(
        payload_pipeline, "run-a", "ERROR", "identity_mismatch"
    )
    payload["status_cache"] = {
        "state": "unavailable",
        "revoked_reason": "identity_mismatch",
        "age_seconds": None,
    }
    dashboard = json.loads(Path(f"grafana/{profile}/{uid}.json").read_text())
    donor = next(p for p in dashboard["panels"] if p["id"] == donor_id)
    expression = (
        donor["targets"][0]["root_selector"]
        .replace("${run_id:percentencode}", "run-a")
        .replace("${pipeline:percentencode}", requested_pipeline)
    )
    context = next(
        row
        for row in evaluate_donor(payload, expression)
        if row["_bioetl_frame"] == "selection_context"
    )
    assert context["context"] == expected
    assert context["run_id"] == "run-a"
    assert context["verdict"] == "ERROR"
    assert context["execution_state"] == "UNKNOWN"


def test_parent_workflow_status_links_only_to_a_recorded_report():
    payload = donor_payload(None, None)
    parent_report = "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/workflow-run-report?workflow=core&workflow_run_id=parent-id"
    payload["parent_workflow_report_path"] = parent_report
    payload["presentation_domains"].append(
        {"domain": "Workflow", "verdict": "OK", "reason_display": "Workflow completed"}
    )
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert domain["run_parent_workflow"] == f"[OK]({parent_report})"
    assert f'href="{parent_report.replace("&", "&amp;")}"' in domain["run_status_card"]
    assert ">OK</a>" in domain["run_status_card"]

    payload["parent_workflow_report_path"] = ""
    payload["presentation_domains"] = [
        {"domain": "Runtime", "verdict": "OK", "reason_display": "Processing completed"}
    ]
    rows = evaluate_donor(payload)
    domain = next(row for row in rows if row["_bioetl_frame"] == "domains")
    assert domain["run_parent_workflow"] == "UNKNOWN"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_dq_ships_the_exercised_domain_selector(profile: str) -> None:
    path = Path("grafana") / profile / "bioetl-dq-v2.json"
    panels = json.loads(path.read_bytes())["panels"]
    donor = next(panel for panel in panels if panel["id"] == 9406)
    assert donor["targets"][0]["root_selector"] == _DQ_DONOR
    assert "presentation_domains[domain = 'Data Quality']" in _DQ_DONOR


def _dq_status(payload):
    """Exercise the full shared donor with the same selection as the HTTP response."""
    query = _DQ_DONOR.replace("${run_id:percentencode}", payload["run_id"])
    rows = evaluate_donor(payload, query)
    (status,) = [row for row in rows if row["_bioetl_frame"] == "status"]
    return status


@pytest.mark.parametrize("provider", ["WARN", "ERROR"])
def test_dq_verdict_and_reason_are_independent_of_provider(provider: str) -> None:
    payload = donor_payload("2026-12-04T18:24:00Z", "2026-12-04T18:24:08Z")
    run_id = "6d772e1f-13f7-59d3-8f08-0acb8cb609fd"
    payload.update(run_id=run_id, verdict=provider)
    payload["presentation_summary"][0].update(run_id=run_id, verdict=provider)
    payload["presentation_trust"][0]["trust_status"] = "OK"
    payload["presentation_domains"] = [
        {"domain": "Provider", "verdict": provider, "reason_display": "Probe failed"},
        {"domain": "Data Quality", "verdict": "OK", "reason_display": "Checks passed"},
    ]
    status = _dq_status(payload)
    assert status["dq_status_display"] == "OK"
    assert status["dq_reason_display"] == "Checks passed"
    assert status["status_display"] == provider
    assert status["reason_display"] == "Provider: Probe failed"
    assert status["execution_state"] == "SUCCESS"
    assert status["saved_trust"] == "OK"


@pytest.mark.parametrize("with_domains", [True, False])
def test_dq_marks_a_selector_error_as_unassessed(with_domains: bool) -> None:
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    payload = unavailable_status(
        "chembl_assay",
        "6d772e1f-13f7-59d3-8f08-0acb8cb609fd",
        "ERROR",
        "selector_context_mismatch",
    )
    if not with_domains:
        payload["presentation_domains"] = []
    status = _dq_status(payload)
    assert status["dq_status_display"] == status["status_display"] == "ERROR"
    assert status["dq_reason_display"] == "Not assessed: selection mismatch"
    assert status["reason_display"] == "Run does not match filters"


@pytest.mark.parametrize("domains", [[], [{"domain": "Data Quality", "verdict": None}]])
def test_missing_dq_never_inherits_a_successful_run(domains) -> None:
    payload = donor_payload("2026-12-04T18:24:00Z", "2026-12-04T18:24:08Z")
    run_id = "6d772e1f-13f7-59d3-8f08-0acb8cb609fd"
    payload["run_id"] = run_id
    payload["presentation_summary"][0]["run_id"] = run_id
    payload["presentation_domains"] = [{"domain": "Data Validation", "verdict": "OK"}]
    payload["presentation_domains"].extend(domains)
    status = _dq_status(payload)
    assert status["status_display"] == "OK"
    assert status["dq_status_display"] == "INCOMPLETE"
    assert status["dq_reason_display"] == "Data Quality assessment not recorded"


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        ("SELECT RUN", "exact_run_required", "SELECT RUN"),
        ("NO RUNS", "no_runs_in_scope", "NO RUNS"),
        ("QUERY ERROR", "deadline_exceeded", "SOURCE TIMEOUT"),
        ("QUERY ERROR", "capacity_exhausted", "SOURCE QUEUE"),
        ("QUERY ERROR", "request_failed", "SOURCE ERROR"),
    ],
)
def test_dq_keeps_selection_and_source_states_without_a_domain(
    state: str, reason: str, expected: str
) -> None:
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    payload = unavailable_status(".*", "-", state, reason)
    payload["presentation_domains"] = []
    status = _dq_status(payload)
    assert status["dq_status_display"] == status["status_display"] == expected
    expected_reason = {
        "SELECT RUN": "Choose a run",
        "NO RUNS": "No runs in the selected scope",
    }.get(state, reason)
    assert status["dq_reason_display"] == expected_reason


@pytest.mark.parametrize(
    ("verdict", "funnel", "expected_counts"),
    [
        ("SELECT RUN", [{"stage_id": "bronze", "records_in": 9}], {}),
        ("NO RUNS", [{"stage_id": "bronze", "records_in": 9}], {}),
        ("QUERY ERROR", [{"stage_id": "bronze", "records_in": 9}], {}),
        ("INCOMPLETE", [], {}),
        ("OK", [{"stage_id": "bronze", "records_in": 13}], {"01 Bronze": 13}),
        ("OK", [{"stage_id": "bronze", "records_in": 0}], {"01 Bronze": 0}),
        ("OK", [{"stage_id": "bronze", "records_in": None}], {}),
        ("OK", [{"stage_id": "bronze", "records_in": "n/a"}], {}),
    ],
)
def test_dq_accounting_input_requires_a_recorded_number(
    verdict, funnel, expected_counts
):
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
        _DQ_ACCOUNTING_INPUTS,
        _DQ_STAGEINPUT,
    )

    payload = {"verdict": verdict, "quality_evidence": {"funnel": funnel}}
    inputs = evaluate_donor(payload, _DQ_ACCOUNTING_INPUTS)
    assert {row["parameter"]: row["count in"] for row in inputs} == expected_counts

    donor_inputs = evaluate_donor(payload, f"[{_DQ_STAGEINPUT}]")
    assert donor_inputs == [{**row, "_bioetl_frame": "stageinput"} for row in inputs]


@pytest.mark.parametrize(
    ("bronze", "expected_percentage"),
    [(" 1 000", "90.0%"), ("  0", "N/A"), ("UNKNOWN", "UNKNOWN")],
)
def test_processed_balance_preserves_zero_and_missing_counts(
    bronze: str, expected_percentage: str
) -> None:
    from scripts.ops.observability.grafana._gr_db_corrections import _DQ_STAGE_BALANCE

    rows = [
        {"parameter": "01 bronze_records", "value": bronze, "percentage": "100.0%"},
        {
            "parameter": "02 silver_valid_records",
            "value": "  900",
            "percentage": "90.0%",
        },
        {"parameter": "04 silver_quarantined_records", "value": "   0"},
        {"parameter": "06 silver_deduplicated_records", "value": "  140"},
        {"parameter": "08 gold_excluded_by_contract_records", "value": "   7"},
    ]
    output = evaluate_donor({"rows": rows}, _DQ_STAGE_BALANCE)
    assert [row["parameter"] for row in output] == ["01 Bronze", "02 Silver", "03 Gold"]
    _, silver, gold = output
    assert silver["percentage"] == expected_percentage
    assert silver["quarantined"] == "0"
    assert silver["excluded"] == "N/A"
    assert silver["losses"] == "N/A / 0"
    assert silver["deduplicated"] == "140"
    assert gold["value"] == "UNKNOWN"
    assert gold["excluded"] == "7"
    assert gold["quarantined"] == "UNKNOWN"
    (prompt,) = evaluate_donor({"selection": "required", "rows": []}, _DQ_STAGE_BALANCE)
    assert prompt["parameter"] == "SELECT RUN"
    assert prompt["count in"] == prompt["excluded"] == "Run Explorer"
    assert set(prompt) == set(silver)
    assert "0" not in prompt.values()
    empty = evaluate_donor({"rows": []}, _DQ_STAGE_BALANCE)
    assert [row["value"] for row in empty] == ["UNKNOWN"] * 3
    assert [row["count in"] for row in empty] == ["UNKNOWN · PARTIAL"] * 3


@pytest.mark.parametrize(
    ("source", "estimate", "value", "expected"),
    [
        ("estimate", 0, "UNKNOWN", "Estimated difference: 0"),
        ("estimate", 3, "UNKNOWN", "Estimated difference: 3"),
        ("estimate", 5, "UNKNOWN", "Estimated difference: 5"),
        ("measured", 0, "0", "Measured"),
        ("measured", 0, "3", "Measured"),
        ("unknown", None, "UNKNOWN", "UNKNOWN"),
    ],
)
def test_processed_balance_preserves_silver_deduplication_provenance(
    source, estimate, value, expected
):
    from scripts.ops.observability.grafana._gr_db_corrections import _DQ_STAGE_BALANCE

    payload = {
        "rows": [{"parameter": "06 silver_deduplicated_records", "value": value}],
        "silver_deduplicated_source": source,
        "silver_deduplicated_estimate": estimate,
    }
    bronze, silver, gold = evaluate_donor(payload, _DQ_STAGE_BALANCE)
    assert silver["deduplicated"] == value
    assert silver["deduplication_source"] == expected
    assert bronze["deduplication_source"] == gold["deduplication_source"] == "N/A"


@pytest.mark.parametrize(
    ("reason", "expected_text"),
    [
        (None, "SOURCE ERROR"),
        ("deadline_exceeded", "SOURCE TIMEOUT"),
        ("capacity_exhausted", "SOURCE QUEUE"),
        ("shutting_down", "SOURCE QUEUE"),
        ("other", "SOURCE ERROR"),
    ],
)
def test_processed_balance_maps_source_failure_text_in_recorded_losses(
    reason: str | None, expected_text: str
) -> None:
    from scripts.ops.observability.grafana._gr_db_corrections import _DQ_STAGE_BALANCE

    payload: dict[str, object] = {"status": "unavailable"}
    if reason is not None:
        payload["reason"] = reason
    rows = evaluate_donor(payload, _DQ_STAGE_BALANCE)
    assert len(rows) == 3
    for row in rows:
        for field in (
            "value",
            "excluded",
            "quarantined",
            "filtered",
            "deduplicated",
            "skipped",
        ):
            assert row[field] == expected_text
        assert row["losses"] == "UNKNOWN"
        assert row["percentage"] == "UNKNOWN"
        assert row["count in"] == "UNKNOWN"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    ("reason", "label"),
    [
        ("selector_context_mismatch", "SELECTOR CONFLICT — correct selection"),
        ("manifest_missing", "MANIFEST MISSING"),
        ("run_not_found", "RUN NOT FOUND"),
        ("backend_unavailable", "SOURCE ERROR"),
        ("deadline_exceeded", "SOURCE TIMEOUT"),
        ("capacity_exhausted", "SOURCE QUEUE"),
    ],
)
def test_shipped_balance_diagnostics(profile: str, reason: str, label: str) -> None:
    panels = json.loads(
        (Path("grafana") / profile / "bioetl-dq-v2.json").read_text(encoding="utf-8")
    )["panels"]
    donor = next(p for p in panels if p["id"] == 9403)
    losses = next(
        p for group in panels for p in group.get("panels", []) if p["id"] == 9473
    )
    assert losses["targets"][0]["panelId"] == donor["id"]
    transforms = {t["id"]: t["options"] for t in losses["transformations"]}
    assert transforms["filterByRefId"]["include"] == donor["targets"][0]["refId"]
    fields = set(transforms["filterFieldsByName"]["include"]["names"]) - {"parameter"}
    assert {"excluded", "quarantined", "deduplicated"} <= fields
    rows = evaluate_donor(
        {"status": "unavailable", "reason": reason},
        donor["targets"][0]["root_selector"],
    )
    assert len(rows) == 3
    for row in rows:
        assert row["value"] == label
        assert {row[field] for field in fields} == {label}
        assert row["count in"] == row["percentage"] == row["losses"] == "UNKNOWN"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_shipped_balance_zero_and_no_selection(profile: str) -> None:
    panels = json.loads(
        (Path("grafana") / profile / "bioetl-dq-v2.json").read_text(encoding="utf-8")
    )["panels"]
    target = next(p for p in panels if p["id"] == 9403)["targets"][0]
    query = target["root_selector"]
    assert "view=balance" in target["url"]
    (prompt,) = evaluate_donor({"selection": "required", "rows": []}, query)
    assert prompt["parameter"] == "SELECT RUN"
    assert prompt["excluded"] == prompt["count in"] == "Run Explorer"
    # 9473 consumes the raw frame from 9403. Every visible field must exist.
    row = next(p for p in panels if p["id"] == 9450)
    losses = next(p for p in row["panels"] if p["id"] == 9473)
    names = next(
        step["options"]["include"]["names"]
        for step in losses["transformations"]
        if step["id"] == "filterFieldsByName"
    )
    assert all(prompt[name] for name in names)
    rows = evaluate_donor(
        {
            "rows": [
                {"parameter": "01 bronze_records", "value": "0"},
                {"parameter": "04 silver_quarantined_records", "value": "0"},
            ]
        },
        query,
    )
    assert rows[0]["value"] == rows[1]["quarantined"] == "0"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_catalog_source_warning_survives_regeneration_and_refresh(profile: str) -> None:
    contract = Path(
        "docs/03-guides/dashboards/contracts/run-explorer-http-catalog.yaml"
    )
    specs = yaml.safe_load(contract.read_text(encoding="utf-8"))["panels"]
    selector = next(p for p in specs if p["id"] == 3010)["root_selector"]
    path = Path("grafana") / profile / "bioetl-run-explorer-v1.json"
    panels = json.loads(path.read_text(encoding="utf-8"))["panels"]
    donor = next(p for p in panels if p["id"] == 3010)
    assert donor["targets"][0]["root_selector"] == selector
    run = {
        "pipeline": "chembl_assay",
        "run_id": "00000000-0000-0000-0000-000000000001",
        "report_label": "Open report",
        "report_url": "/ops/observability/pipeline-run-report-artifact",
    }
    for state, items in (("ok", [run]), ("valid_empty", [])):
        for identity in ("healthy", "unhealthy", "unhealthy", "healthy"):
            result = evaluate_donor(
                {
                    "index_state": state,
                    "items": items,
                    "source_identity_status": identity,
                },
                selector,
            )
            row = result[0] if isinstance(result, list) else result
            warning = "SOURCE IDENTITY MISMATCH"
            if items:
                assert row["run_id"] == run["run_id"]
                assert row["report_url"] == run["report_url"]
                assert (warning in row["catalog_label"]) == (identity == "unhealthy")
                assert (warning in row["report_label"]) == (identity == "unhealthy")
            else:
                assert row["catalog_label"] == "VALID EMPTY"
                if identity == "unhealthy":
                    assert row["index_label"] == warning
                else:
                    assert "index_label" not in row
                assert "run_id" not in row


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize("last", ["fail", "pass"])
def test_replay_check_order_preserves_all_twenty_rows(profile: str, last: str) -> None:
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = json.loads(path.read_text(encoding="utf-8"))["panels"]
    donor = next(p for p in panels if p["id"] == 9418)
    checks = [
        {"code": f"check-{i}", "result": last if i == 19 else "pass", "reason": "test"}
        for i in range(20)
    ]
    rows = evaluate_donor(
        {"presentation_trust": [], "replay_readiness": [], "replay_checks": checks},
        donor["targets"][0]["root_selector"],
    )
    actual = [row["code"] for row in rows if row["_bioetl_frame"] == "replay_checks"]
    expected_codes = [check["code"] for check in checks]
    assert len(actual) == len(expected_codes) == 20
    assert set(actual) == set(expected_codes)
    # The donor explicitly uses the input ordinal for equal priority.
    if last == "fail":
        assert actual[0] == expected_codes[-1]
        assert actual[1:] == expected_codes[:-1]
    else:
        assert actual == expected_codes


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recent_actions_count_launches_only(profile: str) -> None:
    selector = _recent_selector(profile)
    for state, expected in (
        ("valid_empty", {"catalog_label": "VALID EMPTY"}),
        ("tree_missing", {"index_label": "TREE_MISSING"}),
        ("layout_unhealthy", {"index_label": "LAYOUT_UNHEALTHY"}),
        ("identity_unhealthy", {"index_label": "IDENTITY_UNHEALTHY"}),
    ):
        assert evaluate_donor(
            {"index_state": state, "count": 0, "items": []}, selector
        ) == [expected]

    base = "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/04-reference/passports/pipelines/"
    url = base + "chembl-assay.md"
    items = [
        {
            "pipeline": "chembl_assay",
            "pipeline_passport_url": url,
            "run_id": f"6d772e1f-13f7-59d3-8f08-{idx:012x}",
        }
        for idx in range(20)
    ]
    for count in (1, 20):
        result = evaluate_donor(
            {"index_state": "ok", "count": count, "items": items[:count]}, selector
        )
        rows = result if isinstance(result, list) else [result]
        assert len(rows) == count
        for row, item in zip(rows, items, strict=False):
            assert row["run_label"] and row["run_id"] == item["run_id"]
            assert row["pipeline_label"] == "chembl_assay"
            assert row["pipeline_passport_url"] == url
    invalid = ["", base, base + "../other.md", "https://example.invalid/" + url]
    rows = evaluate_donor(
        {
            "index_state": "ok",
            "items": [dict(items[0], pipeline_passport_url=u) for u in invalid],
        },
        selector,
    )
    for row in rows:
        assert row["catalog_label"] == "chembl_assay"
        assert not row["pipeline_passport_url"]
        assert "pipeline_label" not in row


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        ("SELECT RUN", "exact_run_required", "SELECT RUN"),
        ("NO RUNS", "no_runs_in_scope", "NO RUNS"),
        ("QUERY ERROR", "deadline_exceeded", "SOURCE TIMEOUT"),
        ("QUERY ERROR", "capacity_exhausted", "SOURCE QUEUE"),
        ("QUERY ERROR", "request_failed", "SOURCE ERROR"),
    ],
)
def test_overview_status_card_keeps_selection_and_source_states(
    state: str, reason: str, expected: str
) -> None:
    from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

    payload = unavailable_status(".*", "-", state, reason)
    rows = evaluate_donor(payload)
    summary = next(row for row in rows if row["_bioetl_frame"] == "domains")
    card = summary["run_status_card"]
    assert expected in card
    assert summary["run_verdict"] == expected
    if state == "SELECT RUN":
        assert "Choose a Run ID" in card
    if state == "QUERY ERROR":
        assert (
            "SOURCE TIMEOUT" in card or "SOURCE QUEUE" in card or "SOURCE ERROR" in card
        )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_anchors_prioritize_required_missing_values_without_truncating(profile):
    root = Path(__file__).resolve().parents[3]
    data = json.loads(
        (root / "grafana" / profile / "bioetl-control-plane-v1.json").read_bytes()
    )
    table = next(panel for panel in data["panels"] if panel["id"] == 9408)
    rows = [
        {"name": "aa_replay_only", "priority": "P0", "present": False, "status": "N/A"},
        {"name": "minor", "priority": "P2", "present": False, "status": "WARN"},
        *[
            {
                "name": f"anchor_{idx}",
                "priority": "P0",
                "present": True,
                "status": "OK",
                "value_full": 0,
            }
            for idx in range(41)
        ],
        {"name": "required", "priority": "P0", "present": False, "status": "CRIT"},
    ]
    selector = table["targets"][0]["root_selector"]
    full, single, empty = (
        evaluate_donor({"rows": batch}, selector) for batch in [rows, rows[-1:], []]
    )
    assert [item["name"] for item in full[:2]] == ["required", "minor"]
    assert full[-1]["name"] == "aa_replay_only"
    assert len(full) == len({item["name"] for item in full}) == 44
    assert all(item["value_full"] == 0 for item in full[2:-1])
    assert single == [rows[-1] | {"context_run_id": None}]
    assert empty[0]["status"] == "UNKNOWN"


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_donor_carries_exact_scope_across_projection(profile):
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = {p["id"]: p for p in json.loads(path.read_bytes())["panels"]}
    expression = panels[9418]["targets"][0]["root_selector"]
    payload = {
        "run_id": "run-a",
        "presentation_trust": [{"trust_status": "OK", "reasons_count": 0}],
        "replay_readiness": [{"run_id": "run-a", "verdict": "READY"}],
        "replay_checks": [
            {"code": "owned", "result": "pass"},
            {"code": "foreign", "result": "pass", "run_id": "run-b"},
        ],
    }
    rows = evaluate_donor(payload, expression)
    assert {row["_bioetl_frame"] for row in rows} == {
        "trust",
        "replay_readiness",
        "replay_checks",
    }
    assert all(
        row["run_id"] == (None if row.get("code") == "foreign" else "run-a")
        for row in rows
    )
    assert len(rows) == 4
    payload["run_id"] = "run-other"
    stale = evaluate_donor(payload, expression)
    assert all(
        row["run_id"] is None for row in stale if row["_bioetl_frame"] != "trust"
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_anchors_use_response_identity_even_after_filter_change(profile):
    path = Path("grafana") / profile / "bioetl-control-plane-v1.json"
    panels = json.loads(path.read_bytes())["panels"]
    target = next(p for p in panels if p["id"] == 9408)["targets"][0]
    selector = target["root_selector"].replace("${run_id:percentencode}", "run-b")
    positive = {"name": "saved", "present": True, "status": "OK", "value_full": 0}
    (result,) = evaluate_donor(
        {"selected_run_id": "run-a", "rows": [positive]}, selector
    )
    assert result["context_run_id"] == "run-a"
    assert result["value_full"] == 0
    (orphan,) = evaluate_donor({"rows": [positive]}, selector)
    assert orphan["context_run_id"] is None
    (timeout,) = evaluate_donor({"status": "evidence_build_timeout"}, selector)
    assert timeout["status"] == "SOURCE TIMEOUT"
    assert timeout["context_run_id"] == "run-b"
    (empty,) = evaluate_donor({"status": "SELECT RUN"}, selector)
    assert empty["context_run_id"] == "-"
