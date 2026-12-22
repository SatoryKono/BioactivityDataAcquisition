"""Guards that the retired JetBrains Junie runtime stays out of the repository."""

from __future__ import annotations

from pathlib import Path

import yaml

import pytest

pytestmark = pytest.mark.architecture


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "skills-consistency.yml"


def test_junie_runtime_tree_is_absent() -> None:
    assert not (ROOT / ".junie").exists()
    assert not (ROOT / "scripts" / "ai" / "junie").exists()


def test_skills_consistency_does_not_require_junie_parity() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    config = yaml.safe_load(workflow)
    assert "verify-codex-junie-runtime-parity" not in config["jobs"]
    assert "check_junie_mirror" not in workflow
    events = config.get("on", config.get(True))
    for event in ("push", "pull_request"):
        assert ".junie/**" not in events[event]["paths"]
        assert ".codex/**" in events[event]["paths"]
        assert ".devin/**" in events[event]["paths"]


def test_root_contract_retires_junie() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "JetBrains Junie is retired" in agents
    assert ".junie/guidelines.md" not in agents
    assert "JUNIE-RUNTIME.md" not in agents
