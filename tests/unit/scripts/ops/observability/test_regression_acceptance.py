"""Adversarial RF-005 checks: measurements, inventories and source binding."""

import hashlib
import json

import pytest

from scripts.ops.observability.grafana import regression_acceptance as subject

pytestmark = pytest.mark.unit


def test_operator_header_acceptance_fails_closed_on_missing_evidence():
    result = subject.evaluate_operator_header_acceptance({})
    assert result["status"] in {"CANNOT_VERIFY", "FAIL"}
    assert result["errors"]
    blocked = subject.evaluate_operator_header_acceptance(
        {
            "candidate_ref": "b" * 40,
            "baseline_ref": "a" * 40,
            "grafana_version": "13.2.3",
            "plugin_versions": {"bioetl-selectorshell-panel": "local"},
            "combinations": [],
            "live_grafana": "BLOCKED",
            "blocked_reason": "Grafana is not deployed in this environment",
        }
    )
    assert blocked["status"] == "CANNOT_VERIFY"
    assert blocked["expected_combinations"] == 320


def test_complete_operator_matrix_requires_live_verification_and_unique_passes():
    from scripts.ops.observability.grafana.capture_acceptance import (
        SHIPPED_DASHBOARD_UIDS,
        operator_header_required_groups,
    )

    rows = [
        {
            "uid": uid,
            "dashboard_profile": profile,
            "width": width,
            "height": height,
            "theme": theme,
            "browser_zoom": zoom,
            "css_viewport": [round(width * 100 / zoom), round(height * 100 / zoom)],
            "panel_bounds": [[0, 0, 320, 160]],
            "screenshot_sha256": "a" * 64,
            "overflow": False,
            "focus": True,
            "status": "PASS",
        }
        for profile, width, height, theme, zoom in operator_header_required_groups()
        for uid in SHIPPED_DASHBOARD_UIDS
    ]
    payload = {
        "candidate_ref": "b" * 40,
        "baseline_ref": "a" * 40,
        "grafana_version": "13.2.3",
        "plugin_versions": {"bioetl-selectorshell-panel": "fixture"},
        "combinations": rows,
    }
    evaluate = subject.evaluate_operator_header_acceptance
    assert evaluate(payload)["status"] == "CANNOT_VERIFY"
    assert evaluate({**payload, "live_grafana": "FAIL"})["status"] == "FAIL"
    payload["live_grafana"] = "PASS"
    assert evaluate(payload)["status"] == "PASS"
    for changed in ({"focus": False}, {"screenshot_sha256": "invalid"}):
        invalid = [{**rows[0], **changed}, *rows[1:]]
        assert evaluate({**payload, "combinations": invalid})["status"] == "FAIL"
    rows.append(rows[0])
    assert evaluate(payload)["status"] == "FAIL"


def put(root, name, payload):
    raw = json.dumps(payload).encode()
    (root / name).write_bytes(raw)
    return {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}


@pytest.fixture
def bundle(tmp_path):
    evidence = put(
        tmp_path, "raw-evidence.json", {"fixture": "synthetic test evidence"}
    )
    contract = {
        "baseline_ref": "a" * 40,
        "candidate_ref": "b" * 40,
        "occurrence_id": "test",
        "time_range": {"from": "1000", "to": "61000", "timezone": "UTC"},
        "variable_matrix": [{"pipeline": "All"}],
        "viewports": [[1366, 768], [900, 768]],
    }
    common = {k: v for k, v in contract.items() if k != "baseline_ref"}
    common["dashboard_uids"] = sorted(subject.UIDS)
    row = {
        "id": "check",
        "actual": 1,
        "expected": 1,
        "tolerance": 0,
        "comparison": "eq",
        "reference": evidence,
        "evidence": evidence,
    }
    findings = [
        {
            **row,
            "id": name,
            "severity": "P1",
            "acceptance_test": name,
            "disposition": "FIXED",
            "before": evidence,
            "after": evidence,
        }
        for name in sorted(subject.FINDINGS)
    ]
    baseline = {
        "baseline_ref": contract["baseline_ref"],
        "approved_by": "owner",
        "findings": findings,
        "required_measurements": {
            name: {"checks": [row]} for name in subject.MEASUREMENT_GATES
        },
    }
    contract["baseline"] = put(tmp_path, "baseline.json", baseline)
    artifacts = {
        name: {**common, "measurements": [row]} for name in subject.MEASUREMENT_GATES
    }
    artifacts["findings"] = {**common, "findings": findings}
    artifacts["new_regressions"] = {
        **common,
        "findings": [],
        "reviewer": "reviewer",
        "search_evidence": evidence,
    }
    artifacts["operator"] = {
        **common,
        "page_goals_approved_by": "owner",
        "primary_role": "operator",
        "observations": [
            {
                "task_id": task_id,
                "participant_type": "HUMAN",
                "participant_id": "P1",
                "attempt_kind": "first",
                "success": True,
                "first_correct_seconds": 3,
                "clicks": 1,
                "interactions": 2,
                "diagnostic_depth": 1,
                "back_navigation": 1,
                "context_loss": 0,
                "reviewer": "R1",
                "answer": "answer",
                "answer_key_evidence": evidence,
                "path": ["start", "target"],
                "evidence": evidence,
            }
            for task_id in sorted(subject.protocol_task_ids())
        ],
    }

    def save():
        contract["artifacts"] = {
            name: put(tmp_path, name + ".json", payload)
            for name, payload in artifacts.items()
        }
        path = tmp_path / "input.json"
        path.write_text(json.dumps(contract))
        return path

    return contract, baseline, artifacts, save


def test_complete_reviewed_receipts_pass(bundle):
    report = subject.evaluate(bundle[3]())
    assert report["release_passed"] is True
    human = report["gates"]["operator"]["statistics"][0]
    assert human["attempt_count"] == 21
    assert human["first_correct_seconds"] == {"sample_size": 21, "median": 3, "max": 3}


@pytest.fixture
def ai_bundle(bundle, tmp_path):
    contract, _, artifacts, _ = bundle
    contract["operator_acceptance_mode"] = "AI_SCENARIOS"
    decision = {
        "candidate_ref": contract["candidate_ref"],
        "acceptance_mode": "AI_SCENARIOS",
        "human_usability_status": "NOT_MEASURED",
        "task_count": 21,
        "approved_by": "owner",
        "approved_at": "2026-09-08",
        "reason": "Explicitly accept AI scenario checks only",
    }
    contract["operator_scope_decision"] = put(tmp_path, "decision.json", decision)
    artifacts["operator"]["human_usability_status"] = "NOT_MEASURED"
    for row in artifacts["operator"]["observations"]:
        row.update(
            participant_type="AI_AGENT",
            first_correct_seconds=None,
            elapsed_seconds=42,
            destination_verified=True,
            return_verified=True,
        )
    return bundle


def test_explicit_ai_scope_passes_without_claiming_human_usability(ai_bundle):
    report = subject.evaluate(ai_bundle[3]())
    assert report["release_passed"] is True
    gate = report["gates"]["operator"]
    assert gate["numerator"] == 21
    assert gate["human_required"] is False
    assert gate["human_usability_status"] == "NOT_MEASURED"
    human = gate["statistics"][0]
    assert human["attempt_count"] == human["success_count"] == 0
    assert human["first_correct_seconds"]["median"] is None
    ai = next(
        row
        for row in gate["statistics"]
        if row["participant_type"] == "AI_AGENT"
        and row["task_id"] == "ALL"
        and row["attempt_kind"] == "first"
    )
    assert ai["elapsed_seconds"] == {"sample_size": 21, "median": 42, "max": 42}
    assert ai["first_correct_seconds"]["sample_size"] == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("elapsed_seconds", None),
        ("elapsed_seconds", float("nan")),
        ("first_correct_seconds", 3),
        ("participant_type", "HUMAN"),
        ("destination_verified", False),
        ("return_verified", False),
        ("answer", ""),
        ("reviewer", ""),
        ("context_loss", 1),
    ],
)
def test_incomplete_ai_task_blocks_release(ai_bundle, field, value):
    navigation_ids = subject.navigation_task_ids()
    row = next(
        r
        for r in ai_bundle[2]["operator"]["observations"]
        if r["task_id"] in navigation_ids
    )
    row[field] = value
    report = subject.evaluate(ai_bundle[3]())
    assert report["release_passed"] is False
    assert report["gates"]["operator"]["status"] == "CANNOT_VERIFY"


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_decision",
        "changed_hash",
        "wrong_candidate",
        "no_approval",
        "no_disclosure",
        "unknown_mode",
        "no_opt_in",
        "missing_task",
        "layout_failure",
    ],
)
def test_ai_scope_cannot_bypass_acceptance_contract(ai_bundle, tmp_path, mutation):
    contract, _, artifacts, save = ai_bundle
    if mutation == "missing_decision":
        del contract["operator_scope_decision"]
    elif mutation == "changed_hash":
        (tmp_path / "decision.json").write_text("{}")
    elif mutation in {"wrong_candidate", "no_approval"}:
        decision = json.loads((tmp_path / "decision.json").read_text())
        decision[
            "candidate_ref" if mutation == "wrong_candidate" else "approved_by"
        ] = ""
        contract["operator_scope_decision"] = put(tmp_path, "decision.json", decision)
    elif mutation == "no_disclosure":
        del artifacts["operator"]["human_usability_status"]
    elif mutation == "unknown_mode":
        contract["operator_acceptance_mode"] = "PASS"
    elif mutation == "no_opt_in":
        del contract["operator_acceptance_mode"]
    elif mutation == "missing_task":
        artifacts["operator"]["observations"].pop()
    elif mutation == "layout_failure":
        artifacts["layout"]["measurements"] = []
    assert subject.evaluate(save())["release_passed"] is False


@pytest.mark.parametrize(
    "mutation",
    [
        "same_ref",
        "moving_window",
        "missing_p1",
        "different_sha",
        "different_window",
        "missing_uid",
        "empty_denominator",
        "missing_measurement",
        "duplicate",
        "nan",
        "lowered_limit",
        "ai",
        "no_timer",
        "context_loss",
        "target_miss",
    ],
)
def test_incomplete_or_forged_pass_fails_closed(bundle, mutation):
    contract, baseline, artifacts, save = bundle
    if mutation == "same_ref":
        contract["candidate_ref"] = contract["baseline_ref"]
    elif mutation == "moving_window":
        contract["time_range"] = {"from": "now-6h", "to": "now", "timezone": "UTC"}
    elif mutation == "missing_p1":
        artifacts["findings"]["findings"] = artifacts["findings"]["findings"][1:]
    elif mutation == "different_sha":
        artifacts["layout"]["candidate_ref"] = "c" * 40
    elif mutation == "different_window":
        artifacts["layout"]["time_range"] = {
            "from": "2000",
            "to": "61000",
            "timezone": "UTC",
        }
    elif mutation == "missing_uid":
        artifacts["layout"]["dashboard_uids"] = ["bioetl-runtime"]
    elif mutation in {"empty_denominator", "missing_measurement"}:
        artifacts["layout"]["measurements"] = []
    elif mutation == "duplicate":
        artifacts["layout"]["measurements"] *= 2
    elif mutation == "nan":
        artifacts["layout"]["measurements"][0]["actual"] = float("nan")
    elif mutation == "lowered_limit":
        artifacts["layout"]["measurements"][0]["tolerance"] = 99
    elif mutation == "ai":
        artifacts["operator"]["observations"][0]["participant_type"] = "AI_AGENT"
    elif mutation == "no_timer":
        artifacts["operator"]["observations"][0]["first_correct_seconds"] = None
    elif mutation == "context_loss":
        artifacts["operator"]["observations"][0]["context_loss"] = 1
    elif mutation == "target_miss":
        artifacts["operator"]["observations"][0]["first_correct_seconds"] = 30
    assert subject.evaluate(save())["release_passed"] is False


def test_hash_mutation_and_output_overwrite_rejected(bundle, tmp_path):
    source = bundle[3]()
    (tmp_path / "layout.json").write_text("{}")
    output = tmp_path / "release-gate.json"
    assert subject.write_report(source, output) is False
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        subject.write_report(source, output)
    assert output.read_bytes() == original


def test_missing_inputs_never_pass(tmp_path):
    assert subject.evaluate(tmp_path / "absent.json")["release_passed"] is False


def test_absent_raw_measurements_block_even_with_pass_receipts(bundle, tmp_path):
    source = bundle[3]()
    (tmp_path / "raw-evidence.json").unlink()
    assert subject.evaluate(source)["release_passed"] is False


def test_wrong_checkout_identity_blocks(bundle, tmp_path):
    output = tmp_path / "release.json"
    assert (
        subject.write_report(bundle[3](), output, expected_candidate="c" * 40) is False
    )
    assert (
        json.loads(output.read_text())["gates"]["checkout_identity"]["status"]
        == "CANNOT_VERIFY"
    )


def test_dirty_checkout_cannot_claim_candidate_acceptance(bundle, tmp_path):
    assert (
        subject.write_report(
            bundle[3](), tmp_path / "dirty.json", working_tree_clean=False
        )
        is False
    )


def test_zero_attempts_have_null_statistics():
    metrics = subject._operator_statistics([])
    assert len(metrics) == 4
    assert all(
        row["attempt_count"] == 0 and row["first_correct_seconds"]["median"] is None
        for row in metrics
    )


def test_path_outside_bundle_rejected(tmp_path):
    with pytest.raises(ValueError, match="stay in reviewer bundle"):
        subject._read(tmp_path, {"path": "../escape.json", "sha256": "0" * 64})


def test_explained_empty_scope_is_na_not_percentage():
    result = subject._measurements(
        {"measurements": [], "na_reason": "No eligible items"},
        {"checks": [], "na_reason": "No eligible items", "approved_by": "owner"},
    )
    assert result["status"] == "NA"
    assert result["percentage"] is None
    with pytest.raises(ValueError):
        subject._measurements({"measurements": []}, {"checks": []})


def test_operator_protocol_has_twenty_one_unique_portfolio_tasks():
    protocol = subject.load_operator_task_protocol()
    ids = subject.protocol_task_ids(protocol)
    assert len(ids) == 21
    assert protocol["task_count"] == 21
    assert subject.RETIRED_UIDS.isdisjoint(
        {task["dashboard_uid"] for task in protocol["tasks"]}
    )
    assert {task["dashboard_uid"] for task in protocol["tasks"]} <= subject.UIDS
    assert subject.UIDS == frozenset(
        {
            "bioetl-control-plane-v1",
            "bioetl-overview-v2",
            "bioetl-dq-v2",
            "bioetl-incident-v1",
            "bioetl-run-explorer-v1",
        }
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_operator_task_panel_drift_scan_is_clean(profile: str):
    root = subject.DASHBOARDS_DIR.with_name(profile)
    report = subject.scan_operator_task_panel_drift(dashboards_dir=root)
    assert report["missing"] == []
    assert report["title_drift"] == []


@pytest.mark.parametrize(
    ("profile", "field", "other"),
    [
        ("dashboards", "title", "adaptive_title"),
        ("dashboards-adaptive", "adaptive_title", "title"),
    ],
)
def test_panel_drift_rejects_the_other_profiles_clock(profile, field, other):
    from copy import deepcopy

    protocol = deepcopy(subject.load_operator_task_protocol())
    task = next(t for t in protocol["tasks"] if t["task_id"] == "bioetl-overview-v2:Q1")
    panel = next(p for p in task["target_panels"] if p["panel_id"] == 9605)
    panel[field] = panel[other]
    report = subject.scan_operator_task_panel_drift(
        protocol, dashboards_dir=subject.DASHBOARDS_DIR.with_name(profile)
    )
    assert report["missing"] == []
    assert len(report["title_drift"]) == 1
    assert report["title_drift"][0].startswith("bioetl-overview-v2:Q1: panel 9605 ")


def test_navigation_scenarios_use_explicit_flag_not_q3_suffix():
    protocol = subject.load_operator_task_protocol()
    flagged = subject.navigation_task_ids(protocol)
    assert flagged
    assert all(
        task["navigation_scenario"] is True
        for task in protocol["tasks"]
        if task["task_id"] in flagged
    )
    assert any(not task_id.endswith(":Q3") for task_id in flagged)


def test_operator_task_requires_boolean_navigation_scenario():
    protocol = subject.load_operator_task_protocol()
    task = dict(protocol["tasks"][0])
    task.pop("navigation_scenario", None)
    broken = {**protocol, "tasks": [task, *protocol["tasks"][1:]]}
    with pytest.raises(ValueError, match="navigation_scenario must be a boolean"):
        subject.validate_operator_task_protocol(broken)
    task["navigation_scenario"] = "yes"
    broken = {**protocol, "tasks": [task, *protocol["tasks"][1:]]}
    with pytest.raises(ValueError, match="navigation_scenario must be a boolean"):
        subject.validate_operator_task_protocol(broken)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_protocol_separates_saved_run_and_global_alert_evidence(profile: str):
    from pathlib import Path

    protocol = subject.load_operator_task_protocol()
    tasks = {task["task_id"]: task for task in protocol["tasks"]}
    root = Path("grafana") / profile
    overview = json.loads(
        (root / "bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    panels = {
        p["id"]: p
        for parent in overview["panels"]
        for p in (parent, *parent.get("panels", []))
    }
    expected = {
        "Q1": {9603, 9605},
        "Q2": {9002},
        "provider-Q2": {9480, 9481, 9605},
    }
    for suffix, active_ids in expected.items():
        task = tasks[f"bioetl-overview-v2:{suffix}"]
        active = [
            p for p in task["target_panels"] if p.get("status") != "not_applicable"
        ]
        assert {p["panel_id"] for p in active} == active_ids
        for target in active:
            panel = panels[target["panel_id"]]
            expected_title = (
                target.get("adaptive_title", target["title"])
                if profile == "dashboards-adaptive"
                else target["title"]
            )
            assert panel["title"].startswith(expected_title)
            if target["panel_id"] in {9603, 9002, 9480, 9481}:
                assert panel["description"].startswith("SELECTED RUN")
            else:
                assert panel["description"].startswith(
                    ("TIME RANGE SNAPSHOT", "GLOBAL / CURRENT")
                )
    provider = tasks["bioetl-overview-v2:provider-Q2"]
    assert "не выводить причину из агрегата" in provider["answer_rubric"]
