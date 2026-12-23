"""Security regression for the local mock metrics entrypoint."""

from __future__ import annotations

import http.server
import runpy
import sys
from unittest.mock import Mock

import prometheus_client
import pytest

from scripts.engineering.common.repo_paths import resolve_repo_root

pytestmark = pytest.mark.unit


def test_mock_metrics_command_binds_only_ipv4_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http_server = Mock()
    monkeypatch.setattr(http.server, "HTTPServer", http_server)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    for metric_type in ("Counter", "Gauge", "Histogram"):
        monkeypatch.setattr(prometheus_client, metric_type, Mock())

    script = resolve_repo_root() / "scripts/engineering/dev/metrics_mock_server.py"
    runpy.run_path(str(script), run_name="__main__")

    assert http_server.call_args.args[0] == ("127.0.0.1", 8000)
    http_server.return_value.serve_forever.assert_called_once_with()
