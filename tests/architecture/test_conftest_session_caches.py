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
from __future__ import annotations

import pytest

import ast
import importlib.util
import pickle
from pathlib import Path

from tests.helpers.compat_shim_guards import (
    ImportRecord,
    build_import_node_cache_from_text,
    build_import_records_from_nodes,
    iter_compat_import_violations_from_records,
)


pytestmark = pytest.mark.architecture

_CONFTEST_PATH = Path(__file__).with_name("conftest.py")
_CONFTEST_SPEC = importlib.util.spec_from_file_location(
    "architecture_conftest",
    _CONFTEST_PATH,
)
assert _CONFTEST_SPEC is not None
assert _CONFTEST_SPEC.loader is not None
architecture_conftest = importlib.util.module_from_spec(_CONFTEST_SPEC)
_CONFTEST_SPEC.loader.exec_module(architecture_conftest)


def test_build_text_cache_reads_utf8_files_and_skips_invalid_bytes(
    tmp_path: Path,
) -> None:
    readable = tmp_path / "readable.py"
    readable.write_text("value = 1\n", encoding="utf-8")
    invalid = tmp_path / "invalid.py"
    invalid.write_bytes(b"\xff\xfe\x00")

    cache = architecture_conftest._build_text_cache([readable, invalid])

    assert cache == {readable: "value = 1\n"}


def test_list_markdown_files_via_walk_skips_site_build_tree(tmp_path: Path) -> None:
    """MkDocs ``site/`` trees must not be walked (timeout source on cloud drives)."""
    docs = tmp_path / "docs"
    (docs / "guide").mkdir(parents=True)
    keep = docs / "guide" / "a.md"
    keep.write_text("# a\n", encoding="utf-8")

    site_nested = docs / "site" / "deep" / "nested"
    site_nested.mkdir(parents=True)
    (site_nested / "index.html").write_text("<html></html>", encoding="utf-8")
    # Even a stray .md under site must be ignored because the dir is pruned.
    (site_nested / "noise.md").write_text("# noise\n", encoding="utf-8")

    found = architecture_conftest._list_markdown_files_via_walk(docs)

    assert found == [keep]


def test_list_markdown_files_via_git_returns_none_outside_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# a\n", encoding="utf-8")

    # Isolate Git discovery from any parent repository (e.g. workspace root).
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

    assert architecture_conftest._list_markdown_files_via_git(docs) is None
    assert architecture_conftest._list_markdown_files(docs) == [docs / "a.md"]


def test_build_ast_cache_skips_syntax_errors(tmp_path: Path) -> None:
    valid = tmp_path / "valid.py"
    invalid = tmp_path / "invalid.py"
    text_cache = {
        valid: "def ok() -> int:\n    return 1\n",
        invalid: "def broken(:\n",
    }

    cache = architecture_conftest._build_ast_cache(text_cache)

    assert list(cache) == [valid]
    assert cache[valid].body


@pytest.mark.parametrize("named", [False, True])
def test_build_ast_cache_ignores_persisted_tree_when_disk_reuse_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: bool
) -> None:
    """A previous success cannot hide a forbidden import in current text."""
    source = tmp_path / "source.py"
    source.write_text("import redis\n", encoding="utf-8")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(architecture_conftest, "_ARCHITECTURE_CACHE_DIR", cache_dir)
    name = "source-ast" if named else "ad-hoc-ast"
    signature = architecture_conftest._cache_signature([source])
    persisted = architecture_conftest._cache_file_path(name, signature)
    with persisted.open("wb") as stream:
        pickle.dump({source: ast.parse("pass\n")}, stream)
    original = persisted.read_bytes()
    current = {source: source.read_text(encoding="utf-8")}

    result = (
        architecture_conftest._build_ast_cache(name, current)
        if named
        else architecture_conftest._build_ast_cache(current)
    )

    assert isinstance(result[source].body[0], ast.Import)
    assert result[source].body[0].names[0].name == "redis"
    assert persisted.read_bytes() == original


def test_import_records_preserve_walk_order_and_violation_locations(
    tmp_path: Path,
) -> None:
    first = tmp_path / "a.py"
    allowed = tmp_path / "b.py"
    nodes = build_import_node_cache_from_text(
        {
            allowed: "import retired",
            first: (
                "if enabled:\n"
                "    from .parent import retired as other, safe\n"
                "import retired, retired as alias\n"
                "from . import local\n"
            ),
            tmp_path / "broken.py": "def :",
        }
    )
    records = build_import_records_from_nodes(nodes)
    assert records == (
        ImportRecord(first, 3, "retired"),
        ImportRecord(first, 3, "retired"),
        ImportRecord(first, 2, "parent", "retired", 1),
        ImportRecord(first, 2, "parent", "safe", 1),
        ImportRecord(allowed, 1, "retired"),
    )
    assert iter_compat_import_violations_from_records(
        import_records=records,
        root=tmp_path,
        compat_modules=frozenset({"retired"}),
        compat_parent_imports={"parent": frozenset({"retired"})},
        allowed_files=frozenset({allowed}),
    ) == [
        "a.py:2 imports parent.retired",
        "a.py:3 imports retired",
        "a.py:3 imports retired",
    ]


def test_build_yaml_cache_skips_invalid_documents(tmp_path: Path) -> None:
    valid = tmp_path / "valid.yaml"
    invalid = tmp_path / "invalid.yaml"
    text_cache = {
        valid: "name: bioetl\nfeatures:\n  - architecture\n",
        invalid: "name: [unterminated\n",
    }

    cache = architecture_conftest._build_yaml_cache(text_cache)

    assert cache == {valid: {"name": "bioetl", "features": ["architecture"]}}
