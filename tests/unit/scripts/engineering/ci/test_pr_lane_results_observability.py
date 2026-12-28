"""Check CI selection for the observability toolchain."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "file", ["docker-compose.monitoring.audit.yml", "start_read_only_audit_stack.py"]
)
def test_audit_launch_inputs_require_docker_and_provisioning(file: str) -> None:
    report = build_shadow_compare(
        ["scripts/ops/observability/" + file],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert (
        "tests/unit/scripts/ops/observability/test_start_read_only_audit_stack.py"
        in report["selected"]
    )
    assert (
        "tests/integration/test_grafana_datasource_provisioning.py"
        in report["selected"]
    )
