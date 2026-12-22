"""Q02: Incident 891/893 must not confirm OK from a single counter sample."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "grafana" / "dashboards" / "bioetl-incident-v1.json"
ADAPTIVE = ROOT / "grafana" / "dashboards-adaptive" / "bioetl-incident-v1.json"
PROM_TEST = (
    ROOT / "grafana" / "prometheus-rules" / "tests" / "q02_increase_samples.test.yml"
)
PANEL_EXPR = {
    891: (
        '(max(bioetl_cpr{pipeline=~"$pipeline",run_type=~"$run_type"})>0)'
        "or "
        'max(bioetl_cpr{pipeline=~"$pipeline",run_type=~"$run_type"})'
        "and on()"
        '(max(bioetl_cpt{pipeline=~"$pipeline",run_type=~"$run_type"})==0)'
    ),
    893: (
        '(max(bioetl_cpl{pipeline=~"$pipeline",run_type=~"$run_type"})>0)'
        "or "
        'max(bioetl_cpl{pipeline=~"$pipeline",run_type=~"$run_type"})'
        "and on()"
        '(max(bioetl_cpt{pipeline=~"$pipeline",run_type=~"$run_type"})==0)'
    ),
}
REQUIRED_CASES = (
    "q02-repro-one-sample-presence-is-not-measured-zero",
    "q02-two-points-flat-zero-is-ok",
    "q02-manifest-zero-points",
    "q02-manifest-one-point-is-unknown",
    "q02-manifest-two-points-positive",
    "q02-ledger-zero-points",
    "q02-ledger-one-point-is-unknown",
    "q02-ledger-two-points-positive",
    "q02-duplicate-one-point-is-unknown",
    "q02-overwrite-one-point-is-unknown",
    "q02-drift-one-point-is-unknown",
    "q02-checkpoint-one-point-is-unknown",
    "q02-reconstruct-one-point-is-unknown",
    "q02-lineage-one-point-is-unknown",
    "q02-all-incomplete-one-sample-pair-is-unknown",
    "q02-all-positive-survives-partial-sample-coverage",
    "q02-zero-points-all-families-absent-is-unknown",
)


def _walk(panels: list[dict] | None):
    for panel in panels or []:
        yield panel
        nested = panel.get("panels")
        if isinstance(nested, list):
            yield from _walk(nested)


def _panel_expr(dashboard: dict, panel_id: int) -> str:
    for panel in _walk(dashboard.get("panels")):
        if panel.get("id") != panel_id:
            continue
        targets = panel.get("targets") or []
        if targets and isinstance(targets[0], dict) and targets[0].get("expr"):
            return str(targets[0]["expr"])
        queries = ((panel.get("options") or {}).get("currentView") or {}).get("queries") or []
        if queries and isinstance(queries[0], dict) and queries[0].get("expr"):
            return str(queries[0]["expr"])
        raise AssertionError(f"panel {panel_id} has no PromQL expr")
    raise AssertionError(f"panel {panel_id} missing")


def test_q02_fixture_covers_acceptance_cases() -> None:
    text = PROM_TEST.read_text(encoding="utf-8")
    for name in REQUIRED_CASES:
        assert name in text
    for counter in (
        "manifest",
        "ledger",
        "duplicate",
        "overwrite",
        "drift",
        "checkpoint",
        "reconstruct",
        "lineage",
    ):
        assert f"q02-{counter}-zero-points" in text
        assert f"q02-{counter}-one-point-is-unknown" in text
        assert f"q02-{counter}-two-points-positive" in text


@pytest.mark.parametrize("path", [NATIVE, ADAPTIVE])
@pytest.mark.parametrize("panel_id", [891, 893])
def test_q02_native_and_adaptive_keep_display_priority(path: Path, panel_id: int) -> None:
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    assert _panel_expr(dashboard, panel_id) == PANEL_EXPR[panel_id]


@pytest.mark.parametrize("panel_id", [9401, 18940, 9701])
def test_q02_dependent_panels_do_not_read_replay_ledger_aliases(panel_id: int) -> None:
    dashboard = json.loads(NATIVE.read_text(encoding="utf-8"))
    panel = next(item for item in _walk(dashboard.get("panels")) if item.get("id") == panel_id)
    blob = json.dumps(panel)
    assert "bioetl_cpr" not in blob
    assert "bioetl_cpl" not in blob
    assert "bioetl_cpt" not in blob
    assert "bioetl_replay_safety_blockers_15m" not in blob
    assert "bioetl_manifest_ledger_failures_15m" not in blob


def test_q02_promtool_fixture_passes_on_shipped_rules() -> None:
    executable = os.environ.get("PROMTOOL") or shutil.which("promtool")
    if not executable:
        pytest.skip("promtool unavailable; set PROMTOOL to evaluate the Q02 fixture")
    result = subprocess.run(
        [executable, "test", "rules", str(PROM_TEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
