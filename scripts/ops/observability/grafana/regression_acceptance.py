"""Verify RF-005 evidence without interpreting absent measurements as success.

This is an offline verifier of reviewed receipts, not a measurement producer.
All input paths are relative to the immutable reviewer bundle.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

import yaml

from scripts.ops.observability.grafana._audit_presentation import (
    PERIOD_END_TITLE_SUFFIX,
)

_REPO_ROOT = Path(__file__).resolve().parents[4]
PROTOCOL_PATH = (
    _REPO_ROOT / "docs/03-guides/dashboards/contracts/operator-task-protocol.json"
)
BUDGETS_PATH = (
    _REPO_ROOT / "docs/03-guides/dashboards/contracts/performance-budgets.yaml"
)
DASHBOARDS_DIR = _REPO_ROOT / "grafana" / "dashboards"
RETIRED_UIDS = frozenset({"bioetl-runtime", "bioetl-provider-health-v2"})


def _load_primary_uids(path: Path = BUDGETS_PATH) -> frozenset[str]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("performance-budgets.yaml must be a mapping")
    uids = payload.get("primary_uids")
    if not isinstance(uids, list) or not uids:
        raise ValueError("performance-budgets.yaml primary_uids required")
    cleaned = [str(uid).strip() for uid in uids if str(uid).strip()]
    if len(cleaned) != len(set(cleaned)):
        raise ValueError("performance-budgets.yaml primary_uids has duplicates")
    retired = payload.get("retired_uids") or []
    overlap = set(cleaned) & {str(uid).strip() for uid in retired}
    if overlap:
        raise ValueError(f"primary_uids overlap retired_uids: {sorted(overlap)}")
    return frozenset(cleaned)


UIDS = _load_primary_uids()
MEASUREMENT_GATES = (
    "provenance",
    "layout",
    "lineage",
    "integrity",
    "text_contrast",
    "graphics_contrast",
    "color_only",
    "semantic_parity",
    "regression_search",
    "windows_full_profile",
)
FINDINGS = frozenset(
    [f"F{i:02}" for i in range(1, 21)]
    + [
        f"{prefix}{i:02}"
        for prefix, n in (
            ("G", 3),
            ("T", 3),
            ("O", 3),
            ("R", 2),
            ("P", 3),
            ("D", 3),
            ("I", 4),
            ("E", 7),
        )
        for i in range(1, n + 1)
    ]
)


@lru_cache(maxsize=4)
def load_operator_task_protocol(path: str | None = None) -> dict[str, Any]:
    """Load the hashed operator-task protocol (default: repo contract)."""
    protocol_path = Path(path) if path else PROTOCOL_PATH
    payload = json.loads(protocol_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("operator-task-protocol must be an object")
    validate_operator_task_protocol(payload)
    return payload


def protocol_task_ids(protocol: dict[str, Any] | None = None) -> frozenset[str]:
    source = protocol if protocol is not None else load_operator_task_protocol()
    return frozenset(str(task["task_id"]) for task in source["tasks"])


def navigation_task_ids(protocol: dict[str, Any] | None = None) -> frozenset[str]:
    source = protocol if protocol is not None else load_operator_task_protocol()
    return frozenset(
        str(task["task_id"])
        for task in source["tasks"]
        if task.get("navigation_scenario") is True
    )


def _require_nonempty_str(value: Any, *, error: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(error)
    return value


def _active_panel_ids(panels: list[Any]) -> set[int]:
    return {
        int(row["panel_id"])
        for row in panels
        if isinstance(row, dict)
        and row.get("status") != "not_applicable"
        and isinstance(row.get("panel_id"), int)
    }


def _validate_not_applicable_panel(
    task_id: str, row: dict[str, Any], active_ids: set[int]
) -> None:
    status = row.get("status")
    if status is None:
        return
    if status != "not_applicable":
        raise ValueError(f"{task_id}: unknown target panel status {status!r}")
    replacement = row.get("replacement_panel_id")
    if not isinstance(replacement, int):
        raise ValueError(f"{task_id}: not_applicable requires replacement_panel_id")
    if replacement not in active_ids:
        raise ValueError(
            f"{task_id}: replacement_panel_id {replacement} must be an "
            "active target panel on the same task/UID"
        )


def _validate_target_panels(task_id: str, panels: Any) -> None:
    if not isinstance(panels, list) or not panels:
        raise ValueError(f"{task_id}: target_panels required")
    active_ids = _active_panel_ids(panels)
    for row in panels:
        if not isinstance(row, dict) or not isinstance(row.get("panel_id"), int):
            raise ValueError(f"{task_id}: target panel requires integer panel_id")
        _validate_not_applicable_panel(task_id, row, active_ids)


def _validate_operator_task(task: Any, seen: set[str]) -> None:
    if not isinstance(task, dict):
        raise ValueError("operator task must be an object")
    task_id = _require_nonempty_str(
        task.get("task_id"), error="operator task missing task_id"
    )
    if task_id in seen:
        raise ValueError(f"duplicate operator task_id: {task_id}")
    seen.add(task_id)
    uid = _require_nonempty_str(
        task.get("dashboard_uid"), error=f"{task_id}: missing dashboard_uid"
    )
    if uid in RETIRED_UIDS:
        raise ValueError(f"{task_id}: references retired UID {uid}")
    if uid not in UIDS:
        raise ValueError(f"{task_id}: dashboard_uid {uid} outside portfolio")
    timing = task.get("target_first_correct_seconds") or {}
    if timing.get("desired_band") != [5, 10]:
        raise ValueError(f"{task_id}: desired_band must remain [5, 10]")
    if timing.get("maximum") != 10:
        raise ValueError(f"{task_id}: maximum first-correct seconds must be 10")
    if not isinstance(task.get("navigation_scenario"), bool):
        raise ValueError(f"{task_id}: navigation_scenario must be a boolean")
    _validate_target_panels(task_id, task.get("target_panels"))


def validate_operator_task_protocol(protocol: dict[str, Any]) -> None:
    """Fail closed on duplicate IDs, retired UIDs, and invalid N/A replacements."""
    if protocol.get("task_count") != 21:
        raise ValueError("operator-task-protocol task_count must be 21")
    tasks = protocol.get("tasks")
    if not isinstance(tasks, list) or len(tasks) != 21:
        raise ValueError("operator-task-protocol must contain exactly 21 tasks")
    seen: set[str] = set()
    for task in tasks:
        _validate_operator_task(task, seen)


def _iter_dashboard_panels(panels: list[Any] | None) -> dict[int, str]:
    found: dict[int, str] = {}

    def walk(items: list[Any] | None) -> None:
        for panel in items or []:
            if not isinstance(panel, dict):
                continue
            panel_id = panel.get("id")
            if isinstance(panel_id, int):
                found[panel_id] = str(panel.get("title") or "")
            nested = panel.get("panels")
            if isinstance(nested, list):
                walk(nested)

    walk(panels)
    return found


def _load_shipped_panel_index(
    dashboards_dir: Path,
) -> tuple[dict[str, dict[int, str]], list[str]]:
    by_uid: dict[str, dict[int, str]] = {}
    missing: list[str] = []
    for uid in sorted(UIDS):
        path = dashboards_dir / f"{uid}.json"
        if not path.is_file():
            missing.append(f"{uid}: dashboard JSON absent")
            by_uid[uid] = {}
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        by_uid[uid] = _iter_dashboard_panels(payload.get("panels"))
    return by_uid, missing


def _collect_panel_drift(
    task_id: str,
    uid: str,
    row: dict[str, Any],
    shipped: dict[int, str],
    *,
    adaptive: bool,
) -> tuple[str | None, str | None]:
    panel_id = int(row["panel_id"])
    override = adaptive and "adaptive_title" in row
    title_key = "adaptive_title" if override else "title"
    expected_title = str(row.get(title_key) or "")
    if row.get("status") == "not_applicable":
        replacement = int(row["replacement_panel_id"])
        if replacement in shipped:
            return None, None
        return (
            f"{task_id}: replacement panel {replacement} missing on {uid}",
            None,
        )
    if panel_id not in shipped:
        return f"{task_id}: panel {panel_id} missing on {uid}", None
    actual_title = shipped[panel_id]
    native_title = (
        expected_title.removesuffix(" · Period End") + PERIOD_END_TITLE_SUFFIX
    )
    if actual_title == expected_title or (
        not override and actual_title == native_title
    ):
        return None, None
    return None, (
        f"{task_id}: panel {panel_id} title {expected_title!r} != "
        f"shipped {actual_title!r}"
    )


def scan_operator_task_panel_drift(
    protocol: dict[str, Any] | None = None,
    *,
    dashboards_dir: Path = DASHBOARDS_DIR,
) -> dict[str, list[str]]:
    """Compare protocol target panels to shipped dashboard JSON titles/ids."""
    source = protocol if protocol is not None else load_operator_task_protocol()
    validate_operator_task_protocol(source)
    adaptive = dashboards_dir.name == "dashboards-adaptive"
    by_uid, missing = _load_shipped_panel_index(dashboards_dir)
    title_drift: list[str] = []
    for task in source["tasks"]:
        task_id = str(task["task_id"])
        uid = str(task["dashboard_uid"])
        shipped = by_uid.get(uid, {})
        for row in task["target_panels"]:
            miss, drift = _collect_panel_drift(
                task_id, uid, row, shipped, adaptive=adaptive
            )
            if miss:
                missing.append(miss)
            if drift:
                title_drift.append(drift)
    return {
        "missing": missing,
        "title_drift": title_drift,
    }


def _read(root: Path, descriptor: dict[str, Any]) -> dict[str, Any]:
    relative = Path(descriptor["path"])
    path = (root / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError("evidence path must stay in reviewer bundle")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != descriptor["sha256"]:
        raise ValueError(f"evidence hash mismatch: {relative}")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("evidence must be an object")
    return payload


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _measurement_pass(row: dict[str, Any]) -> bool:
    actual, expected, tolerance = (
        row.get(k) for k in ("actual", "expected", "tolerance")
    )
    if not all(_number(v) for v in (actual, expected, tolerance)) or tolerance < 0:
        return False
    if not row.get("evidence") or not row.get("reference"):
        return False
    comparison = row.get("comparison")
    if comparison == "eq":
        return abs(actual - expected) <= tolerance
    if comparison == "ge":
        return actual >= expected and tolerance == 0
    if comparison == "le":
        return actual <= expected and tolerance == 0
    return False


def _bound(payload: dict[str, Any], contract: dict[str, Any]) -> None:
    for key in (
        "candidate_ref",
        "occurrence_id",
        "time_range",
        "variable_matrix",
        "viewports",
    ):
        if payload.get(key) != contract[key]:
            raise ValueError(f"mismatched {key}")
    if set(payload.get("dashboard_uids", [])) != UIDS:
        raise ValueError("incomplete portfolio dashboard scope")


def _measurements(payload: dict[str, Any], inventory: dict[str, Any]) -> dict[str, Any]:
    required = inventory["checks"]
    if not required and inventory.get("na_reason") and inventory.get("approved_by"):
        if (
            payload.get("measurements")
            or payload.get("na_reason") != inventory["na_reason"]
        ):
            raise ValueError("NA scope differs from approved baseline")
        return {
            "status": "NA",
            "numerator": 0,
            "denominator": 0,
            "percentage": None,
            "reason": inventory["na_reason"],
        }
    required_ids = [row["id"] for row in required]
    rows = payload.get("measurements", [])
    ids = [row["id"] for row in rows]
    if not required or len(set(required_ids)) != len(required):
        raise ValueError(
            "mandatory inventory empty or duplicated; reviewed NA cannot imply 100%"
        )
    if len(set(ids)) != len(ids) or set(ids) != set(required_ids):
        raise ValueError("measurement inventory differs from approved baseline")
    limits = {row["id"]: row for row in required}
    if any(
        any(
            row.get(k) != limits[row["id"]].get(k)
            for k in ("expected", "comparison", "tolerance")
        )
        for row in rows
    ):
        raise ValueError("measurement limits differ from approved baseline")
    passed = sum(_measurement_pass(row) for row in rows)
    return {
        "status": "PASS" if passed == len(required) else "FAIL",
        "numerator": passed,
        "denominator": len(required),
    }


def _task_statistics(
    rows: list[dict[str, Any]], participant_type: str, attempt_kind: str, task_id: str
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "participant_type": participant_type,
        "attempt_kind": attempt_kind,
        "task_id": task_id,
        "attempt_count": len(rows),
        "participant_count": len(
            {r.get("participant_id") for r in rows if r.get("participant_id")}
        ),
        "success_count": sum(r.get("success") is True for r in rows),
    }
    for field in (
        "first_correct_seconds",
        "elapsed_seconds",
        "clicks",
        "interactions",
        "diagnostic_depth",
        "context_loss",
        "back_navigation",
    ):
        values = [r[field] for r in rows if _number(r.get(field)) and r[field] >= 0]
        row[field] = {
            "sample_size": len(values),
            "median": median(values) if values else None,
            "max": max(values) if values else None,
        }
    return row


def _operator_statistics(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    statistics = []
    for participant_type in ("HUMAN", "AI_AGENT"):
        for attempt_kind in ("first", "repeat"):
            group = [
                r
                for r in observations
                if r.get("participant_type") == participant_type
                and r.get("attempt_kind") == attempt_kind
            ]
            for task_id in ["ALL", *sorted({r["task_id"] for r in group})]:
                rows = (
                    group
                    if task_id == "ALL"
                    else [r for r in group if r["task_id"] == task_id]
                )
                statistics.append(
                    _task_statistics(rows, participant_type, attempt_kind, task_id)
                )
    return statistics


def _attempt_evidence_complete(row: dict[str, Any]) -> bool:
    if (
        row.get("attempt_kind") != "first"
        or row.get("success") is not True
        or not row.get("participant_id")
        or not row.get("reviewer")
        or not row.get("answer_key_evidence")
        or not row.get("answer")
        or not row.get("path")
        or not row.get("evidence")
    ):
        return False
    if not all(
        type(row.get(k)) is int and row[k] >= 0
        for k in (
            "clicks",
            "interactions",
            "diagnostic_depth",
            "back_navigation",
            "context_loss",
        )
    ):
        return False
    if row["context_loss"] and not row.get("context_loss_disposition"):
        return False
    return True


def _completed_human_attempt(row: dict[str, Any]) -> bool:
    seconds = row.get("first_correct_seconds")
    return bool(
        row.get("participant_type") == "HUMAN"
        and _attempt_evidence_complete(row)
        and _number(seconds)
        and seconds >= 0
        and (seconds <= 10 or row.get("deviation_disposition"))
    )


def _completed_ai_attempt(
    row: dict[str, Any], *, navigation_ids: frozenset[str]
) -> bool:
    elapsed = row.get("elapsed_seconds")
    requires_navigation = row.get("task_id") in navigation_ids
    return bool(
        row.get("participant_type") == "AI_AGENT"
        and _attempt_evidence_complete(row)
        and row.get("first_correct_seconds") is None
        and _number(elapsed)
        and elapsed >= 0
        and (
            not requires_navigation
            or (
                row.get("destination_verified") is True
                and row.get("return_verified") is True
            )
        )
    )


def _assert_unique_first_attempts(observations: list[dict[str, Any]]) -> None:
    first_keys = [
        (r.get("participant_type"), r.get("participant_id"), r.get("task_id"))
        for r in observations
        if r.get("attempt_kind") == "first"
    ]
    if len(first_keys) != len(set(first_keys)):
        raise ValueError("duplicate first attempt for participant/task")


def _assert_ai_only_receipts(payload: dict[str, Any]) -> None:
    if payload.get("human_usability_status") != "NOT_MEASURED":
        raise ValueError(
            "AI scenario acceptance must disclose unmeasured human usability"
        )
    observations = payload.get("observations", [])
    if any(
        r.get("participant_type") != "AI_AGENT"
        or r.get("first_correct_seconds") is not None
        for r in observations
    ):
        raise ValueError("AI-only receipts cannot claim human measurements")


def _completed_task_ids(
    observations: list[dict[str, Any]],
    *,
    ai_only: bool,
    navigation_ids: frozenset[str],
) -> set[str]:
    completed: set[str] = set()
    for row in observations:
        if ai_only:
            ok = _completed_ai_attempt(row, navigation_ids=navigation_ids)
        else:
            ok = _completed_human_attempt(row)
        if ok:
            completed.add(row["task_id"])
    return completed


def _operator(
    payload: dict[str, Any], acceptance_mode: str = "HUMAN_USABILITY"
) -> dict[str, Any]:
    protocol = load_operator_task_protocol()
    expected = protocol_task_ids(protocol)
    navigation_ids = navigation_task_ids(protocol)
    observations = payload.get("observations", [])
    _assert_unique_first_attempts(observations)
    ai_only = acceptance_mode == "AI_SCENARIOS"
    if ai_only:
        _assert_ai_only_receipts(payload)
    completed = _completed_task_ids(
        observations, ai_only=ai_only, navigation_ids=navigation_ids
    )
    approved = bool(
        payload.get("page_goals_approved_by") and payload.get("primary_role")
    )
    return {
        "status": "PASS" if approved and completed == expected else "CANNOT_VERIFY",
        "numerator": len(completed & expected),
        "denominator": 21,
        "acceptance_mode": acceptance_mode,
        "human_required": not ai_only,
        "human_usability_status": "NOT_MEASURED" if ai_only else "REQUIRED",
        "agent_observations_do_not_measure_human_insight": True,
        "statistics": _operator_statistics(observations),
    }


def _validate_scope(contract: dict[str, Any]) -> None:
    for key in ("baseline_ref", "candidate_ref"):
        if not re.fullmatch(r"[0-9a-f]{40}", contract[key]):
            raise ValueError(f"{key} must be immutable full SHA")
    if contract["baseline_ref"] == contract["candidate_ref"]:
        raise ValueError("baseline and candidate refs are identical")
    window = contract["time_range"]
    if (
        window.get("timezone") != "UTC"
        or not str(window["from"]).isascii()
        or not str(window["from"]).isdigit()
        or not str(window["to"]).isascii()
        or not str(window["to"]).isdigit()
        or int(window["from"]) >= int(window["to"])
    ):
        raise ValueError("fixed increasing UTC millisecond window required")
    if not contract["occurrence_id"] or not contract["variable_matrix"]:
        raise ValueError("occurrence and variable matrix required")
    if [1366, 768] not in contract["viewports"] or [900, 768] not in contract[
        "viewports"
    ]:
        raise ValueError("original wide and narrow viewports required")


def _validate_baseline(baseline: dict[str, Any], contract: dict[str, Any]) -> None:
    if baseline.get("baseline_ref") != contract["baseline_ref"] or not baseline.get(
        "approved_by"
    ):
        raise ValueError("baseline identity/approval missing")
    rows = baseline["findings"]
    baseline_ids = [r["id"] for r in rows]
    if len(set(baseline_ids)) != len(baseline_ids) or not FINDINGS <= set(baseline_ids):
        raise ValueError(
            "baseline must include F01-F20 and all 28 original observations"
        )
    if any(
        r.get("severity") not in ("P0", "P1", "P2", "P3")
        or not r.get("acceptance_test")
        for r in rows
    ):
        raise ValueError("baseline severity and original acceptance tests required")


def _verify_finding(root: Path, row: dict[str, Any], before: dict[str, Any]) -> None:
    for key in ("before", "after", "reference", "evidence"):
        _read(root, row[key])
    if any(
        row.get(k) != before.get(k)
        for k in (
            "severity",
            "acceptance_test",
            "expected",
            "comparison",
            "tolerance",
        )
    ):
        raise ValueError("severity or original acceptance test changed")
    if (
        row.get("disposition") != "FIXED"
        or not row.get("before")
        or not row.get("after")
        or not _measurement_pass(row)
    ):
        raise ValueError(f"unproven finding: {row['id']}")


def _findings(
    root: Path, payload: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    retests = payload["findings"]
    ids = [r["id"] for r in retests]
    original = {r["id"]: r for r in baseline["findings"]}
    if set(ids) != set(original) or len(set(ids)) != len(ids):
        raise ValueError("missing or duplicate baseline retest")
    for row in retests:
        _verify_finding(root, row, original[row["id"]])
    return {"status": "PASS", "numerator": len(ids), "denominator": len(ids)}


def _new_regressions(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    if not payload.get("search_evidence") or not payload.get("reviewer"):
        raise ValueError("new regression search evidence/reviewer missing")
    _read(root, payload["search_evidence"])
    findings = payload["findings"]
    if not isinstance(findings, list) or any(
        r.get("severity") not in ("P0", "P1", "P2", "P3") for r in findings
    ):
        raise ValueError("invalid regression findings")
    blockers = sum(r["severity"] in ("P0", "P1") for r in findings)
    return {
        "status": "PASS" if blockers == 0 else "FAIL",
        "actual": blockers,
    }


def _verify_evidence(root: Path, name: str, payload: dict[str, Any]) -> None:
    evidence_rows = payload.get("measurements", payload.get("observations", []))
    for row in evidence_rows:
        for key in (
            ("evidence", "answer_key_evidence")
            if name == "operator"
            else ("evidence", "reference")
        ):
            _read(root, row[key])


def _operator_acceptance_mode(root: Path, contract: dict[str, Any]) -> str:
    mode = contract.get("operator_acceptance_mode", "HUMAN_USABILITY")
    if mode not in {"HUMAN_USABILITY", "AI_SCENARIOS"}:
        raise ValueError("unknown operator acceptance mode")
    if mode == "HUMAN_USABILITY":
        return mode
    decision = _read(root, contract["operator_scope_decision"])
    if (
        decision.get("candidate_ref") != contract["candidate_ref"]
        or decision.get("acceptance_mode") != mode
        or decision.get("human_usability_status") != "NOT_MEASURED"
        or decision.get("task_count") != 21
        or not all(decision.get(k) for k in ("approved_by", "approved_at", "reason"))
    ):
        raise ValueError("AI scenario scope requires a bound explicit owner decision")
    return mode


def _evaluate_gate(
    root: Path, name: str, contract: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    payload = _read(root, contract["artifacts"][name])
    _bound(payload, contract)
    _verify_evidence(root, name, payload)
    if name == "operator":
        return _operator(payload, _operator_acceptance_mode(root, contract))
    if name == "findings":
        return _findings(root, payload, baseline)
    if name == "new_regressions":
        return _new_regressions(root, payload)
    return _measurements(payload, baseline["required_measurements"][name])


def evaluate(input_path: Path) -> dict[str, Any]:
    """Return all available gate results; malformed/missing inputs fail closed."""
    gates: dict[str, Any] = {}
    result: dict[str, Any] = {
        "schema_version": 1,
        "release_passed": False,
        "gates": gates,
    }
    try:
        contract = json.loads(input_path.read_text(encoding="utf-8"))
        result["candidate_ref"] = contract["candidate_ref"]
        _validate_scope(contract)
        baseline = _read(input_path.parent, contract["baseline"])
        _validate_baseline(baseline, contract)
        gates["contract"] = {"status": "PASS"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        gates["contract"] = {"status": "CANNOT_VERIFY", "reason": str(exc)}
        return result
    for name in (*MEASUREMENT_GATES, "operator", "findings", "new_regressions"):
        try:
            gates[name] = _evaluate_gate(input_path.parent, name, contract, baseline)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            gates[name] = {"status": "CANNOT_VERIFY", "reason": str(exc)}
    result["release_passed"] = all(
        g["status"] in {"PASS", "NA"} for g in gates.values()
    )
    return result


def write_report(
    input_path: Path,
    output_path: Path,
    *,
    expected_candidate: str | None = None,
    working_tree_clean: bool = True,
) -> bool:
    """Write once; historical acceptance artifacts must not be overwritten."""
    payload = evaluate(input_path)
    if not working_tree_clean:
        payload["gates"]["working_tree"] = {
            "status": "CANNOT_VERIFY",
            "reason": "tracked changes are not part of candidate HEAD",
        }
        payload["release_passed"] = False
    if (
        expected_candidate is not None
        and payload.get("candidate_ref") != expected_candidate
    ):
        payload["gates"]["checkout_identity"] = {
            "status": "CANNOT_VERIFY",
            "reason": "candidate is not the current checkout HEAD",
        }
        payload["release_passed"] = False
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return bool(payload["release_passed"])


_OPERATOR_HEADER_REQUIRED = (
    "candidate_ref",
    "grafana_version",
    "plugin_versions",
    "baseline_ref",
    "combinations",
)


def _full_git_sha(value: str) -> bool:
    return len(value) == 40 and all(char in "0123456789abcdef" for char in value)


def _operator_header_identity_errors(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in _OPERATOR_HEADER_REQUIRED:
        if not payload.get(key):
            errors.append(f"missing {key}")
    candidate = str(payload.get("candidate_ref") or "")
    baseline = str(payload.get("baseline_ref") or "")
    if candidate and not _full_git_sha(candidate):
        errors.append("candidate_ref must be a full git SHA")
    if baseline and not _full_git_sha(baseline):
        errors.append("baseline_ref must be a full git SHA")
    plugins = payload.get("plugin_versions")
    if plugins is not None and (
        not isinstance(plugins, dict) or not plugins.get("bioetl-selectorshell-panel")
    ):
        errors.append("plugin_versions must include bioetl-selectorshell-panel")
    return errors


def _operator_header_row_errors(
    index: int,
    row: object,
    shipped_uids: frozenset[str],
) -> tuple[tuple | None, list[str]]:
    if not isinstance(row, dict):
        return None, [f"combination {index} is not an object"]
    group = (
        row.get("dashboard_profile"),
        row.get("width"),
        row.get("height"),
        row.get("theme"),
        row.get("browser_zoom"),
    )
    uid = row.get("uid")
    errors: list[str] = []
    if uid not in shipped_uids:
        errors.append(f"combination {index} uid is outside the five-board portfolio")
    for field in (
        "css_viewport",
        "panel_bounds",
        "screenshot_sha256",
        "overflow",
        "focus",
    ):
        if field not in row or row.get(field) in (None, "", [], {}):
            errors.append(f"combination {index} missing {field}")
    if row.get("overflow") not in (False, "none"):
        errors.append(f"combination {index} overflow is not a measured pass")
    focus = row.get("focus")
    if focus is not True and not (
        isinstance(focus, dict) and focus.get("status") == "PASS"
    ):
        errors.append(f"combination {index} focus is not a measured pass")
    if not re.fullmatch(r"[0-9a-f]{64}", str(row.get("screenshot_sha256"))):
        errors.append(f"combination {index} invalid screenshot digest")
    if row.get("status") != "PASS":
        errors.append(f"combination {index} is not PASS")
    return (*group, uid), errors


def _operator_header_acceptance_status(
    errors: list[str],
    missing: list[tuple],
    live_grafana: object,
) -> str:
    if missing or live_grafana not in ("PASS", "FAIL"):
        return "CANNOT_VERIFY"
    if errors or live_grafana == "FAIL":
        return "FAIL"
    return "PASS"


def evaluate_operator_header_acceptance(payload: dict[str, Any]) -> dict[str, Any]:
    """Fail closed unless #14704 evidence names commit, versions, profile and viewport."""
    from scripts.ops.observability.grafana.capture_acceptance import (
        SHIPPED_DASHBOARD_UIDS,
        operator_header_required_groups,
    )

    errors = _operator_header_identity_errors(payload)
    combinations = payload.get("combinations")
    if not isinstance(combinations, list):
        return {
            "status": "CANNOT_VERIFY",
            "errors": errors + ["combinations must be a list"],
            "observed_combinations": 0,
        }
    observed: set[tuple] = set()
    for index, row in enumerate(combinations):
        key, row_errors = _operator_header_row_errors(
            index, row, SHIPPED_DASHBOARD_UIDS
        )
        if key is not None:
            if key in observed:
                errors.append(f"duplicate combination {index}")
            observed.add(key)
        errors.extend(row_errors)
    expected = {
        (*group, uid)
        for group in operator_header_required_groups()
        for uid in SHIPPED_DASHBOARD_UIDS
    }
    missing = sorted(expected - observed)
    extra = sorted(observed - expected)
    if missing:
        errors.append(f"missing combinations: {len(missing)}")
    if extra:
        errors.append(f"unexpected combinations: {len(extra)}")
    if payload.get("live_grafana") not in ("PASS", "FAIL", "BLOCKED"):
        errors.append("live Grafana verification missing or unknown")
    if payload.get("live_grafana") == "BLOCKED" and not payload.get("blocked_reason"):
        errors.append("blocked live checks require blocked_reason")
    status = _operator_header_acceptance_status(
        errors, missing, payload.get("live_grafana")
    )
    return {
        "status": status,
        "errors": errors,
        "missing_combinations": missing,
        "observed_combinations": len(observed),
        "expected_combinations": len(expected),
        "live_grafana": payload.get("live_grafana", "NOT_RECORDED"),
    }
