from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.engineering.qa import generate_dashboard_audit_roster as generator

pytestmark = pytest.mark.integration

_LAYOUT_BUDGETS_PATH = Path("docs/03-guides/dashboards/contracts/layout-budgets.yaml")
_AUDIT_CARD_PATH = Path("docs/00-project/ai/prompts/library/audit/dashboard.md")


def test_shipped_audit_fragment_roster_is_generator_current() -> None:
    assert generator.main(["--check"]) == 0
    fragment_text = generator.FRAGMENT_PATH.read_text(encoding="utf-8")
    assert "Refresh `1m`" in fragment_text
    assert "Refresh `60s`" not in fragment_text
    assert "Basis tokens: SELECTED RUN; UNKNOWN; Unknown is not a pass" in fragment_text
    assert "Basis tokens: SELECTED RUN; SOURCE ERROR" in fragment_text
    assert "JSON nests `2005` under collapsed row `9510`" in fragment_text
    overview = fragment_text.split("### 2. Overview", 1)[1].split("### ", 1)[0]
    assert "| 2005 | 9510 |" in overview
    assert "| 2005 | root |" not in overview
    assert "| 9605 | 9510 |" in overview


def test_audit_prompt_prose_matches_normative_first_window_y() -> None:
    """Prevent fold drift between layout-budgets.yaml and audit prompt prose."""
    budgets = yaml.safe_load(_LAYOUT_BUDGETS_PATH.read_text(encoding="utf-8"))
    first_window_y = int(budgets["first_window_y"])
    fragment_text = generator.FRAGMENT_PATH.read_text(encoding="utf-8")
    card_text = _AUDIT_CARD_PATH.read_text(encoding="utf-8")

    assert f"first_window_y={first_window_y}" in fragment_text
    assert f"FIRST_WINDOW_Y={first_window_y}" in fragment_text
    assert f"gridPos.y < {first_window_y}" in fragment_text
    assert f"max(y+h) <= {first_window_y}" in fragment_text
    assert f"y < {first_window_y} < y+h" in fragment_text
    assert f"first_window_y={first_window_y}" in card_text
    assert f"y<{first_window_y}" in card_text
    assert f"y < {first_window_y}" in card_text


def test_generator_check_fails_when_fragment_roster_drifts(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    fragment = tmp_path / "dashboard-requirements-audit.md"
    drifted = re.sub(
        r"^(\| \d+ \| )\d+( \|)",
        r"\g<1>99\g<2>",
        generator.FRAGMENT_PATH.read_text(encoding="utf-8"),
        count=1,
        flags=re.MULTILINE,
    )
    fragment.write_text(drifted, encoding="utf-8")
    monkeypatch.setattr(generator, "FRAGMENT_PATH", fragment)
    assert generator.main(["--check"]) == 1
    assert generator.main(["--update"]) == 0
    assert generator.main(["--check"]) == 0
