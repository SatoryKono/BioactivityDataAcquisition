"""Delta entrypoints delegate to canonical skills without copying them."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ai.codex.native_runtime_contract import skill_metadata

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
DELTA_SKILLS = ROOT / ".agents" / "skills"
DELEGATION = "Не копируй её в этот файл и не изменяй канон."


def _expected_body(name: str, pointer: str) -> str:
    return (
        f"# {name}\n\n"
        f"Прочитай и выполни каноническую процедуру `{pointer}`. {DELEGATION}"
    )


def _body(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("---", 2)[2].strip()


def test_codex_skills_have_delta_entrypoints() -> None:
    """Each Codex skill is reachable from Delta and still owned by Codex."""
    sources = sorted((ROOT / ".codex" / "skills").glob("*/SKILL.md"))
    assert sources
    for source in sources:
        name, description = skill_metadata(source)
        wrapper = DELTA_SKILLS / name / "SKILL.md"
        wrapped_name, wrapped_description = skill_metadata(wrapper)
        pointer = f".codex/skills/{name}/SKILL.md"
        assert wrapped_name == name
        assert wrapped_description.startswith(description + " Выбирай")
        assert len(wrapped_description.encode()) <= 1024
        assert _body(wrapper) == _expected_body(name, pointer)


def test_grok_operator_skills_have_delta_entrypoints() -> None:
    """Grok operator procedures stay in docs and are only delegated from Delta."""
    for name in ("bioetl-closeout", "bioetl-post-change", "bioetl-session"):
        source = ROOT / "docs/00-project/ai/grok/skills" / name / "SKILL.md"
        wrapper = DELTA_SKILLS / name / "SKILL.md"
        source_name, source_description = skill_metadata(source)
        wrapped_name, wrapped_description = skill_metadata(wrapper)
        assert wrapped_name == source_name
        assert wrapped_description.startswith(source_description + " Выбирай")
        assert len(wrapped_description.encode()) <= 1024
        pointer = f"docs/00-project/ai/grok/skills/{name}/SKILL.md"
        assert _body(wrapper) == _expected_body(name, pointer)


def test_devin_only_skill_is_not_exposed_to_delta() -> None:
    """CodeRabbit audit remains a Devin adaptation, not a second canonical copy."""
    assert not (DELTA_SKILLS / "coderabbit-audit").exists()


def test_explicit_slash_aliases_do_not_compete_with_canonical_entrypoints() -> None:
    """Review and post-change aliases stay available, but general requests do not select them."""
    review = (DELTA_SKILLS / "source-command-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    post_change = (
        DELTA_SKILLS / "source-command-post-change" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "disable-model-invocation: true" in review
    assert "disable-model-invocation: true" in post_change
    assert "посмотри текущие изменения" not in review
    assert "что проверить после изменения" not in post_change
