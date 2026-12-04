"""Fixtures for isolated local observability tooling repositories."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def grafana_render_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Supply the checkout contract required before launching Playwright."""
    from scripts.ops.observability.grafana import rerender_grafana_screenshots

    policy = tmp_path / "docs/03-guides/dashboards/contracts/layout-budgets.yaml"
    policy.parent.mkdir(parents=True)
    policy.write_text(
        "allowlists:\n"
        "  straddle:\n"
        "    - dashboard: bioetl-run-explorer-v1.json\n"
        "      id: 3010\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(rerender_grafana_screenshots, "_repo_root", lambda: tmp_path)
    return tmp_path
