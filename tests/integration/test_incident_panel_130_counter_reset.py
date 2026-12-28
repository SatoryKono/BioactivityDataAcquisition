"""#15129: panel 130 increases each risk counter before summing the family."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "grafana" / "dashboards" / "bioetl-incident-v1.json"
ADAPTIVE = ROOT / "grafana" / "dashboards-adaptive" / "bioetl-incident-v1.json"
RULES = (
    ROOT / "grafana" / "prometheus-rules" / "bioetl_control_plane_current_status.yml"
)
PROM_TEST = (
    ROOT / "grafana" / "prometheus-rules" / "tests" / "replay_counter_history.test.yml"
)

PANEL_EXPR = (
    'round(sum(increase(bioetl_trb_total{pipeline=~"$pipeline",run_type=~"$run_type"}[$__range])'
    'or sgn(max_over_time(bioetl_trb_i{pipeline=~"$pipeline",run_type=~"$run_type"}[$__range])))>0)'
    'or(min(sum_over_time(bioetl_trb_s{pipeline=~"$pipeline",run_type=~"$run_type"}[$__range]))>=$__range)*0'
)


def _panel_expr(path: Path) -> str:
    dashboard = load_dashboard(path)
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == 130
    )
    return str(panel["targets"][0]["expr"])


def _rule_expr(record: str, family: str | None = None) -> str:
    payload = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            if rule.get("record") != record:
                continue
            if family is None or rule.get("labels", {}).get("family") == family:
                return str(rule.get("expr", ""))
    raise AssertionError(f"missing recording {record} family={family}")


@pytest.mark.parametrize(
    "path,profile",
    [(NATIVE, "native"), (ADAPTIVE, "adaptive")],
)
def test_incident_130_native_and_adaptive_share_range_increase(
    path: Path, profile: str
) -> None:
    expr = _panel_expr(path)
    assert expr == PANEL_EXPR, profile
    assert "increase(bioetl_trb_total" in expr
    assert "[$__range]" in expr


def test_duplicate_overwrite_keeps_risk_type_until_increase() -> None:
    family = _rule_expr(
        "bioetl_trust_replay_blocker_events_total", "duplicate_overwrite_risk"
    )
    alias = _rule_expr("bioetl_trb_total")
    assert (
        family
        == 'bioetl_replay_duplicate_overwrite_risk_total{risk_type=~"duplicate|overwrite"}'
    )
    assert " or " not in family
    assert alias == "bioetl_trust_replay_blocker_events_total"
    assert "increase(" not in family
    assert "increase(" not in alias


def test_q01_promtool_fixture_covers_reset_acceptance() -> None:
    payload = yaml.safe_load(PROM_TEST.read_text(encoding="utf-8"))
    names = {
        case["name"]
        for case in payload["tests"]
        if str(case["name"]).startswith("q01-")
    }
    assert names == {
        "q01-one-counter-reset-keeps-zero",
        "q01-both-counters-reset-keeps-zero",
        "q01-neither-counter-reset-keeps-zero",
        "q01-one-event-during-other-counter-reset",
    }
    native = (
        _panel_expr(NATIVE)
        .replace("$pipeline", "chembl")
        .replace("$run_type", "incremental")
    )
    adaptive = (
        _panel_expr(ADAPTIVE)
        .replace("$pipeline", "chembl")
        .replace("$run_type", "incremental")
    )
    assert native == adaptive
    shipped = native.replace("$__range", "12h")
    for case in payload["tests"]:
        if not str(case["name"]).startswith("q01-"):
            continue
        exprs = [item["expr"] for item in case["promql_expr_test"]]
        assert shipped in exprs


@pytest.mark.timeout(180)
def test_q01_promtool_executes_reset_cases(tmp_path: Path) -> None:
    executable = os.environ.get("PROMTOOL") or shutil.which("promtool")
    if not executable:
        pytest.skip("promtool unavailable")
    payload = yaml.safe_load(PROM_TEST.read_text(encoding="utf-8"))
    payload["rule_files"] = [
        str((PROM_TEST.parent / path).resolve()) for path in payload["rule_files"]
    ]
    cases = [
        case for case in payload.pop("tests") if str(case["name"]).startswith("q01-")
    ]
    assert len(cases) == 4
    assert payload["evaluation_interval"] == "30s"

    # Each 12-hour case has its own series and evaluates the complete rule set.
    def run_case(index: int) -> None:
        case = cases[index]
        fixture = tmp_path / f"q01-{index}.test.yml"
        fixture.write_text(
            yaml.safe_dump({**payload, "tests": [case]}, sort_keys=False),
            encoding="utf-8",
        )
        result = subprocess.run(
            [executable, "test", "rules", str(fixture)],
            cwd=PROM_TEST.parent,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert result.returncode == 0, f"{case['name']}: {result.stdout}{result.stderr}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run_case, range(len(cases))))


def test_normalized_panel_130_query_hash_matches_across_profiles() -> None:
    native = json.dumps(_panel_expr(NATIVE), sort_keys=True)
    adaptive = json.dumps(_panel_expr(ADAPTIVE), sort_keys=True)
    assert native == adaptive
