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
"""Architecture checks for the reviewed test skip inventory."""

from __future__ import annotations

import ast
import re
from collections import deque
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = ROOT / "configs" / "quality" / "test_skip_inventory.yaml"
SCAN_ROOT_KEYS = ("contract_root", "integration_root", "e2e_root")
REPLAY_CRITICAL_GATES = (
    ROOT
    / "tests"
    / "integration"
    / "determinism"
    / "test_reproducibility_determinism_gate.py",
    ROOT
    / "tests"
    / "integration"
    / "idempotency"
    / "test_reproducibility_idempotency_gate.py",
)

pytestmark = pytest.mark.architecture


def _load_inventory() -> dict[str, object]:
    return yaml.safe_load(INVENTORY_PATH.read_text(encoding="utf-8"))


def _scan_roots() -> tuple[Path, ...]:
    source_of_truth = _load_inventory()["source_of_truth"]
    return tuple(ROOT / str(source_of_truth[key]) for key in SCAN_ROOT_KEYS)


def _iter_python_files() -> list[Path]:
    files: list[Path] = []
    for root in _scan_roots():
        files.extend(root.rglob("*.py"))
    return sorted(files)


def _qualified_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = _qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else node.attr
    return None


def _suppression_count_from_source(source: str) -> int:
    count = 0
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = _qualified_name(node.func)
        if name in {"pytest.skip", "pytest.importorskip", "importorskip"}:
            count += 1
        elif name in {
            "pytest.mark.skip",
            "pytest.mark.skipif",
            "pytest.mark.xfail",
        }:
            count += 1
    return count


def _skip_call_count(path: Path) -> int:
    return _suppression_count_from_source(path.read_text(encoding="utf-8"))


def _live_skip_inventory() -> dict[str, int]:
    inventory: dict[str, int] = {}
    for path in _iter_python_files():
        count = _skip_call_count(path)
        if count:
            inventory[path.relative_to(ROOT).as_posix()] = count
    return inventory


def test_test_skip_inventory_schema_is_reviewable() -> None:
    payload = _load_inventory()

    assert payload["policy_scope"] == "test_skip_inventory"
    assert payload["owner"] == "@bioetl-platform"
    assert payload["linked_issue"] == 5007
    sot = payload["source_of_truth"]
    assert sot["contract_root"] == "tests/contract/"
    assert sot["integration_root"] == "tests/integration/"
    assert sot["e2e_root"] == "tests/e2e/"
    assert sorted(payload["allowed_categories"]) == [
        "conditional_environment_guard",
        "git_diff_scope_guard",
        "live_endpoint_unavailability",
        "live_network_opt_in_guard",
        "optional_local_fixture_absence",
        "replay_fixture_pointer_guard",
        "snapshot_refresh_write_mode",
        "temporary_known_failure",
    ]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("@pytest.mark.skip(reason='retired')\ndef test_x(): pass\n", 1),
        ("@pytest.mark.skipif(True, reason='platform')\ndef test_x(): pass\n", 1),
        ("@pytest.mark.xfail(reason='known')\ndef test_x(): pass\n", 1),
        ("pytestmark = pytest.mark.skip(reason='module')\n", 1),
        (
            "pytestmark = [pytest.mark.skipif(True, reason='a'), "
            "pytest.mark.xfail(reason='b')]\n",
            2,
        ),
        ("def test_x():\n    pytest.skip('runtime')\n", 1),
        ("pytest.importorskip('optional')\n", 1),
    ],
)
def test_static_suppression_census_covers_pytest_forms(
    source: str,
    expected: int,
) -> None:
    assert _suppression_count_from_source(source) == expected


def test_test_skip_inventory_tracks_current_live_skip_surfaces() -> None:
    payload = _load_inventory()
    entries = payload["entries"]

    tracked = {entry["path"]: entry for entry in entries}
    live = _live_skip_inventory()

    assert set(tracked) == set(live), (
        "Test skip inventory is stale. Regenerate reviewed rows for:\n"
        + "\n".join(sorted(set(tracked) ^ set(live)))
    )

    allowed_categories = set(payload["allowed_categories"])
    for path, entry in tracked.items():
        assert entry["suite"] in {"contract", "integration", "e2e"}, path
        assert entry["category"] in allowed_categories, path
        assert str(entry["owner"]).startswith("@bioetl-"), path
        assert str(entry["linked_issue"]).startswith("#"), path
        lifecycle = entry["lifecycle"]
        assert lifecycle in {"permanent_policy", "temporary_debt"}, path
        if lifecycle == "temporary_debt":
            assert str(entry.get("expires_on", "")).strip(), path
        assert isinstance(entry["vcr_related"], bool), path
        assert str(entry["review_date"]).strip(), path
        assert str(entry["rationale"]).strip(), path
        assert entry["reviewed_skip_calls"] == live[path], (
            f"Reviewed skip count drift for {path}: "
            f"expected {live[path]}, got {entry['reviewed_skip_calls']}"
        )


@pytest.mark.parametrize("gate_path", REPLAY_CRITICAL_GATES, ids=lambda path: path.stem)
def test_replay_critical_gates_cannot_be_suppressed(gate_path: Path) -> None:
    """Keep determinism/idempotency merge evidence mandatory on every OS."""
    source = gate_path.read_text(encoding="utf-8")

    assert _suppression_count_from_source(source) == 0, (
        f"{gate_path.relative_to(ROOT)} must run fail-closed on every platform; "
        "isolate its runtime filesystem instead of adding skip/skipif/xfail"
    )
    assert "replay_runtime_root" in source


_GUARD_ANCESTORS = (ast.If, ast.IfExp, ast.ExceptHandler, ast.Assert)
_UNCONDITIONAL_SKIP_NAMES = frozenset({"pytest.skip", "pytest.mark.skip"})


def _unconditional_skip_lines(source: str) -> list[int]:
    """Line numbers of pytest.skip / pytest.mark.skip that are not guarded."""
    return _unconditional_skip_lines_from_tree(ast.parse(source))


def _unconditional_skip_lines_from_tree(tree: ast.AST) -> list[int]:
    pending: deque[ast.AST] = deque([tree])
    lines: list[int] = []
    while pending:
        node = pending.popleft()
        # Any descendant of a guard was already excluded by the ancestor rule.
        if isinstance(node, _GUARD_ANCESTORS):
            continue
        if (
            isinstance(node, ast.Call)
            and _qualified_name(node.func) in _UNCONDITIONAL_SKIP_NAMES
        ):
            lines.append(node.lineno)
        # Keep the previous breadth-first order for reported lines.
        pending.extend(ast.iter_child_nodes(node))
    return lines


def _unit_unconditional_skip_paths(test_ast_cache: dict[Path, ast.Module]) -> set[str]:
    unit_root = ROOT / "tests" / "unit"
    return {
        path.relative_to(ROOT).as_posix()
        for path, tree in test_ast_cache.items()
        if path.is_relative_to(unit_root) and _unconditional_skip_lines_from_tree(tree)
    }


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("pytest.skip('always')\n", [1]),
        ("if False:\n    pytest.skip('guarded')\n", []),
        ("@pytest.mark.skip(reason='retired')\ndef test_x():\n    pass\n", [1]),
        ("@pytest.mark.skipif(True, reason='platform')\ndef test_x():\n    pass\n", []),
        ("def test_x():\n    pytest.skip('always')\n", [2]),
        ("def test_x():\n    if False:\n        pytest.skip('guarded')\n", []),
        (
            "def test_x():\n"
            "    try:\n"
            "        pass\n"
            "    except OSError:\n"
            "        pytest.skip('guarded')\n",
            [],
        ),
        ("pytestmark = pytest.mark.skip(reason='module')\n", [1]),
        (
            "if pytest.skip('condition'):\n    pytest.skip('body')\n"
            "pytest.skip('outside')\n",
            [3],
        ),
        (
            "assert pytest.skip('assertion')\n"
            "value = pytest.skip('left') if True else pytest.skip('right')\n",
            [],
        ),
        (
            "try:\n    pytest.skip('try')\n"
            "except OSError:\n    pytest.skip('guarded')\n"
            "else:\n    pytest.skip('else')\n"
            "finally:\n    pytest.skip('finally')\n",
            [2, 6, 8],
        ),
        ("def f():\n    pytest.skip('inner')\npytest.skip('outer')\n", [3, 2]),
    ],
)
def test_unconditional_skip_classifier_ignores_skipif_and_guards(
    source: str,
    expected: list[int],
) -> None:
    assert _unconditional_skip_lines(source) == expected


def test_unit_unconditional_skips_match_inventory(
    test_ast_cache: dict[Path, ast.Module],
) -> None:
    """Unconditional unit skips fail closed unless listed (#11173)."""
    payload = _load_inventory()
    entries = payload["unit_unconditional_skips"]
    assert isinstance(entries, list)
    tracked = {str(entry["path"]) for entry in entries}
    live = _unit_unconditional_skip_paths(test_ast_cache)
    assert live == tracked, (
        "Unconditional pytest.skip / pytest.mark.skip in tests/unit must be "
        "listed in unit_unconditional_skips. skipif stays unlisted. "
        f"missing={sorted(live - tracked)} extra={sorted(tracked - live)}"
    )
    allowed_categories = set(payload["allowed_categories"])
    for entry in entries:
        path = str(entry["path"])
        assert path.startswith("tests/unit/"), path
        assert entry["suite"] == "unit", path
        assert entry["category"] in allowed_categories, path
        assert str(entry["owner"]).startswith("@bioetl-"), path
        assert str(entry["linked_issue"]).startswith("#"), path
        assert entry["lifecycle"] in {"permanent_policy", "temporary_debt"}, path
        assert str(entry["rationale"]).strip(), path


def _unconditional_skip_marker_paths() -> list[str]:
    """Return unit/architecture files that use bare @pytest.mark.skip(."""
    offenders: list[str] = []
    for root_name in ("unit", "architecture"):
        for path in sorted((ROOT / "tests" / root_name).rglob("*.py")):
            if path.name == "test_test_skip_inventory.py":
                continue
            source = path.read_text(encoding="utf-8")
            if "@pytest.mark.skip(" not in source:
                continue
            # skipif is a different token; strip it before looking for skip(
            if "@pytest.mark.skip(" in source.replace("@pytest.mark.skipif(", ""):
                offenders.append(path.relative_to(ROOT).as_posix())
    return offenders


def test_unit_and_architecture_forbid_unconditional_skip_marker() -> None:
    """Unit/architecture must not hide tests with bare @pytest.mark.skip (#9130)."""
    offenders = _unconditional_skip_marker_paths()
    assert not offenders, (
        "Unconditional @pytest.mark.skip is not inventoried for unit/architecture. "
        "Use skipif with a reason, or move the skip into the reviewed contract/"
        "integration/e2e census:\n" + "\n".join(offenders)
    )


def _architecture_mounted_worktree_call_sites() -> set[str]:
    """Every architecture file that calls the helper, excluding the helper itself."""
    found: set[str] = set()
    excluded = {
        "_platform_skip_support.py",
        "test_test_skip_inventory.py",
    }
    for path in sorted((ROOT / "tests" / "architecture").rglob("*.py")):
        if path.name in excluded:
            continue
        source = path.read_text(encoding="utf-8")
        if "mounted_worktree_skip_reason" in source:
            found.add(path.relative_to(ROOT).as_posix())
    return found


def test_architecture_platform_skips_are_reviewed() -> None:
    """Windows/WSL FS-heavy architecture skips stay inventoried (#10418, #11056)."""
    payload = _load_inventory()
    entries = payload["architecture_platform_skips"]
    expected = _architecture_mounted_worktree_call_sites()
    tracked = {entry["path"]: entry for entry in entries}
    assert set(tracked) == expected, (
        "architecture_platform_skips must match mounted_worktree_skip_reason "
        f"call sites: missing={sorted(expected - set(tracked))} "
        f"extra={sorted(set(tracked) - expected)}"
    )
    allowed_categories = set(payload["allowed_categories"])
    for path, entry in tracked.items():
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "mounted_worktree_skip_reason" in source, path
        assert entry["suite"] == "architecture", path
        assert entry["category"] in allowed_categories, path
        assert entry["lifecycle"] == "permanent_policy", path
        assert str(entry["owner"]).startswith("@bioetl-"), path
        assert str(entry["linked_issue"]) == "#10418", path
        assert entry["reviewed_skip_calls"] == _skip_call_count(ROOT / path), path


def test_e2e_matrix_replay_deferred_matches_inventory() -> None:
    """PR e2e-smoke exclusions are reviewed, not silent pytest.skip sites (#9729)."""
    payload = _load_inventory()
    deferred = payload["e2e_matrix_replay_deferred"]
    listed = [str(name) for name in deferred["pipelines"]]
    source = (ROOT / "tests" / "e2e" / "test_pipeline_matrix_e2e.py").read_text(
        encoding="utf-8"
    )
    match = re.search(
        r"MATRIX_REPLAY_DEFERRED_PIPELINES: frozenset\[str\] = frozenset\(\s*\{([^}]+)\}\s*\)",
        source,
        flags=re.S,
    )
    assert match is not None
    declared = re.findall(r'"([^"]+)"', match.group(1))
    assert listed == declared
    assert str(deferred["linked_issue"]) == "#9729"
