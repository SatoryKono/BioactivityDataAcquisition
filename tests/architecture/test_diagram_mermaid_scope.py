"""Regression tests for range-bound Mermaid syntax selection."""

from __future__ import annotations

import subprocess
from io import BytesIO
from pathlib import Path

import pytest

from scripts.diagrams.mermaid_scope import _mode, _emit_embedded, embedded_blocks

pytestmark = pytest.mark.architecture

_FENCE = chr(96) * 3


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, encoding="utf-8"
    ).strip()


def _put(repo: Path, path: str, contents: str) -> None:
    dest = repo / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(contents, encoding="utf-8")


def _commit(repo: Path) -> str:
    _git(repo, "add", "--all")
    _git(repo, "commit", "-qm", "fixture")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def history(tmp_path: Path) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.invalid")
    _put(tmp_path, "docs/grafana/overview.md", "# Before\n")
    _put(tmp_path, "docs/diagrams/before.mmd", "graph TD\nA --> B\n")
    return tmp_path, _commit(tmp_path)


def test_plain_text_selects_no_mermaid(history: tuple[Path, str]) -> None:
    repo, base = history
    _put(repo, "docs/grafana/overview.md", "# After\n")
    _put(repo, "docs/grafana/guide.md", "# Guide\nmermaid in prose\n")
    assert _mode(repo, base, _commit(repo)) == ("none", [], {})


def test_malformed_recognized_block_is_extracted_for_validation(
    history: tuple[Path, str],
) -> None:
    repo, base = history
    path = "docs/grafana/overview.md"
    body = "flowchart TD\nA --> ["
    _put(repo, path, f"# Title\n{_FENCE}Mermaid\n{body}\n{_FENCE}\n")
    mode, standalone, markdown = _mode(repo, base, _commit(repo))
    assert (mode, standalone, markdown) == ("affected", [], {repo / path: [(2, body)]})
    output = BytesIO()
    _emit_embedded(markdown.items(), output)
    label, payload, trailer = output.getvalue().split(b"\0")
    assert label.endswith(f"{path}:2".encode())
    assert payload == body.encode()
    assert trailer == b""


def test_rename_selects_new_source_without_absent_old_one(
    history: tuple[Path, str],
) -> None:
    repo, base = history
    target = "docs/diagrams/after rename.mmd"
    _git(repo, "mv", "docs/diagrams/before.mmd", target)
    assert _mode(repo, base, _commit(repo)) == ("affected", [repo / target], {})


def test_deleted_source_does_not_run_syntax(history: tuple[Path, str]) -> None:
    repo, base = history
    _git(repo, "rm", "--quiet", "docs/diagrams/before.mmd")
    assert _mode(repo, base, _commit(repo)) == ("none", [], {})


@pytest.mark.parametrize(
    "path",
    [
        "docs/02-architecture/diagrams/theme/mermaid-config.json",
        "scripts/diagrams/render.py",
        ".github/actions/setup-mermaid/package-lock.json",
        "mkdocs.yml",
    ],
)
def test_shared_input_selects_full(history: tuple[Path, str], path: str) -> None:
    repo, base = history
    _put(repo, path, "# Updated\n")
    assert _mode(repo, base, _commit(repo)) == ("full", [], {})


def test_missing_base_fails_instead_of_selecting_none(
    history: tuple[Path, str],
) -> None:
    repo, tip = history
    with pytest.raises(subprocess.CalledProcessError):
        _mode(repo, "1" * 40, tip)


def test_embedded_parser_ignores_non_diagram_examples() -> None:
    assert list(embedded_blocks(f"{_FENCE}mermaid\nexample\n{_FENCE}\n")) == []


def test_prose_change_around_existing_diagram_does_not_validate_it(
    history: tuple[Path, str],
) -> None:
    repo, _ = history
    path = "docs/grafana/overview.md"
    diagram = f"{_FENCE}mermaid\nflowchart LR\nA --> B\n{_FENCE}\n"
    _put(repo, path, "# Before\n" + diagram)
    base = _commit(repo)
    _put(repo, path, "# After\n\n" + diagram)
    assert _mode(repo, base, _commit(repo)) == ("none", [], {})


def test_unterminated_recognized_block_blocks_selection() -> None:
    with pytest.raises(ValueError, match="Unterminated Mermaid block"):
        list(embedded_blocks(f"{_FENCE}mermaid\nflowchart LR\nA --> [\n"))


def test_binary_delimiters_cannot_be_injected_into_manifest() -> None:
    output = BytesIO()
    with pytest.raises(ValueError, match="NUL"):
        _emit_embedded([(Path("docs/test.md"), [(1, "graph TD\0garbage")])], output)
    assert not output.getvalue()
