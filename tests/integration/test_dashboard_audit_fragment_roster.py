from __future__ import annotations

import re

import pytest

from scripts.engineering.qa import generate_dashboard_audit_roster as generator

pytestmark = pytest.mark.integration


def test_shipped_audit_fragment_roster_is_generator_current() -> None:
    assert generator.main(["--check"]) == 0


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
