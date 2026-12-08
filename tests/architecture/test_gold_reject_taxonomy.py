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
"""Architecture guardrails for Gold reject taxonomy ownership."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
SILVER_SURFACES = (
    ROOT / "src/bioetl/application/services/dq/silver_analyzer.py",
    ROOT / "src/bioetl/application/services/dq/silver_check_executor.py",
    ROOT / "src/bioetl/application/services/dq/silver_statistics.py",
    ROOT / "src/bioetl/application/services/dq/silver_statistics_helpers.py",
    ROOT / "src/bioetl/infrastructure/storage/silver",
    ROOT / "src/bioetl/infrastructure/storage/silver_writer.py",
)
FORBIDDEN_SILVER_MARKERS = (
    "gold_candidate_",
    "analysis_readiness",
    "analysis-readiness",
)
DQ_DASHBOARD = ROOT / "grafana" / "dashboards" / "bioetl-dq-v2.json"


def _iter_dashboard_panels(dashboard: dict) -> list[dict]:
    """Flatten root and row-nested Grafana panels."""
    flattened: list[dict] = []
    for panel in dashboard.get("panels", []):
        if not isinstance(panel, dict):
            continue
        flattened.append(panel)
        nested = panel.get("panels", [])
        if isinstance(nested, list):
            flattened.extend(
                nested_panel
                for nested_panel in nested
                if isinstance(nested_panel, dict)
            )
    return flattened


def _iter_python_files(path: Path) -> tuple[Path, ...]:
    if path.is_file():
        return (path,)
    return tuple(sorted(path.rglob("*.py")))


def test_silver_surfaces_do_not_emit_gold_candidate_or_readiness_flags() -> None:
    offenders: list[str] = []
    for surface in SILVER_SURFACES:
        for path in _iter_python_files(surface):
            text = path.read_text(encoding="utf-8")
            for marker in FORBIDDEN_SILVER_MARKERS:
                if marker in text:
                    offenders.append(f"{path.relative_to(ROOT)}:{marker}")

    assert offenders == []


def test_dq_dashboard_gold_reject_panel_is_not_silver_alias_surface() -> None:
    dashboard = json.loads(DQ_DASHBOARD.read_text(encoding="utf-8"))
    panel = next(
        (item for item in _iter_dashboard_panels(dashboard) if item.get("id") == 9403),
        None,
    )

    assert panel is not None
    assert panel["title"] == "Inspect Processed Records"
    targets = panel["targets"]
    assert targets[0]["url"].startswith("/ops/observability/processed-records?")
    # Both sources use the same explicit Run ID. The report read uses the
    # resolved artifact pipeline and the status read checks the visible scope.
    assert "run_id=${run_id}" in targets[0]["url"]
    assert "pipeline=${selected_pipeline}" in targets[0]["url"]
    stage_input = next(target for target in targets if target["refId"] == "StageInput")
    assert "run_id=${run_id}" in stage_input["url"]
    assert "pipeline=${pipeline}" in stage_input["url"]
    assert "require_exact_run=1" in stage_input["url"]
    assert stage_input["parser"] == "backend"
    assert "uql" not in stage_input
    projection = stage_input["root_selector"]
    assert "gold_quarantined_records" in targets[0]["root_selector"]
    assert "gold_excluded_by_contract_records" in targets[0]["root_selector"]
    assert "'stage':'gold'" in projection
    assert "stage_id=$stage" in projection
    assert "bioetl_silver_filter_rejections_total" not in str(targets)
    assert 'stage="filtered_out"' not in str(targets)

    links = [
        *panel.get("links", []),
        *panel.get("options", {}).get("dataLinks", []),
    ]
    assert all(
        "bioetl-silver-reject-explorer" not in str(link.get("url", ""))
        for link in links
    )
