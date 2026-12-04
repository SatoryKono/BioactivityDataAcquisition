#!/usr/bin/env python3
"""Generate and validate scripts inventory metadata.

This tool inventories script entrypoints in:
- scripts/**

It classifies each script by discovered call-sites and can:
- update a committed manifest (`--update`)
- verify drift against a manifest (`--check`)
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Set
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

SCRIPT_EXTENSIONS: Final[tuple[str, ...]] = (
    ".py",
    ".sh",
    ".ps1",
    ".cmd",
    ".bat",
    ".mjs",
    ".sql",
)
SCRIPT_ROOTS: Final[tuple[str, ...]] = ("scripts",)
SEARCH_ROOTS: Final[tuple[str, ...]] = (
    "AGENTS.md",
    ".github/ISSUES",
    ".github/workflows",
    ".circleci",
    ".zed",
    ".codex/agents",
    ".codex/skills",
    ".pre-commit-config.yaml",
    "grafana",
    "pyproject.toml",
    "Makefile",
    "makefile",
    "docs",
    "scripts",
    "tests",
)
SKIP_DIR_NAMES: Final[set[str]] = {
    ".cache",
    ".git",
    ".idea",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "__pycache__",
    "node_modules",
}
SKIP_PATH_PREFIXES: Final[tuple[str, ...]] = (
    "docs/02-architecture/generated/",
    "docs/99-archive/",
    "docs/exports/",
    "docs/plans/",
    "docs/reports/",
    "docs/site/",
    "tests/fixtures/",
)
SKIP_FILE_EXTENSIONS: Final[set[str]] = {
    ".7z",
    ".avi",
    ".bmp",
    ".doc",
    ".docx",
    ".gif",
    ".gz",
    ".ico",
    ".jpeg",
    ".jpg",
    ".mp3",
    ".mp4",
    ".parquet",
    ".pdf",
    ".png",
    ".tar",
    ".tgz",
    ".wav",
    ".webm",
    ".webp",
    ".whl",
    ".xz",
    ".zip",
}
_SCRIPTS_PREFIX = "scripts/"
PACKAGE_INIT_FILENAME = "__init__.py"
SCRIPT_PATH_TOKENS: Final[tuple[str, ...]] = (_SCRIPTS_PREFIX,)
SCRIPT_PATH_CANDIDATE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"scripts/[A-Za-z0-9._/-]+\.(?:py|sh|ps1|cmd|bat|mjs|sql)"
)
BASENAME_REF_CANDIDATE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9._-]+\.(?:py|sh|ps1|cmd|bat|mjs|sql)"
)
MODULE_REF_CANDIDATE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:uv\s+run\s+)?(?:python(?:3(?:\.\d+)?)?|py)\s+-m|(?<!\S)-p)\s+"
    r"(scripts(?:\.\w+)+)"
)
MODULE_STRING_REF_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[\"'](scripts(?:\.\w+)+)[\"']"
)
RELATIVE_IMPORT_CANDIDATE_PATTERN: Final[re.Pattern[str]] = re.compile(
    # Bounded dots + identifier (S8786: avoid open nested quantifiers).
    r"^[ \t]*from[ \t]+\.{1,32}[A-Za-z0-9_.]{0,256}[ \t]+import[ \t]+",
    re.MULTILINE,
)
ABSOLUTE_SCRIPT_IMPORT_CANDIDATE_PATTERN: Final[re.Pattern[str]] = re.compile(
    # Absolute first-party imports of inventoried script packages.
    r"^[ \t]*from[ \t]+scripts(?:\.\w+){0,32}[ \t]+import[ \t]+",
    re.MULTILINE,
)
SCRIPT_PATH_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "scripts/ops/launchers/codex/codex-exec.bat": ("scripts/codex-exec.bat",),
    "scripts/ops/launchers/codex/codex.bat": ("scripts/codex.bat",),
    "scripts/ops/runtime/wsl/start-wsl-proxy.bat": ("scripts/start-wsl-proxy.bat",),
    "scripts/codex-exec.bat": ("scripts/ops/launchers/codex/codex-exec.bat",),
    "scripts/codex.bat": ("scripts/ops/launchers/codex/codex.bat",),
    "scripts/start-wsl-proxy.bat": ("scripts/ops/runtime/wsl/start-wsl-proxy.bat",),
}
MODULE_COMMAND_SCRIPT_ALIASES: Final[dict[str, dict[str, str]]] = {
    "scripts.docs": {
        "check-links": "scripts/docs/checks/check_links.py",
    },
    "scripts.engineering.qa": {
        "check-c901": "scripts/engineering/qa/check_c901_baseline.py",
        "check-naming-pkg": (
            "scripts/engineering/qa/check_naming_package_consistency.py"
        ),
    },
    "scripts.engineering.qa.vcr": {
        "check-placement": "scripts/engineering/qa/vcr/check_root_vcr_cassettes.py",
        "check-naming": "scripts/engineering/qa/vcr/check_vcr_filename_policy.py",
        "check-metadata-age": "scripts/engineering/qa/vcr/check_vcr_metadata_age.py",
    },
    "scripts.engineering.ci": {
        "nightly-shadow": "scripts/engineering/ci/nightly_shadow_archive.py",
    },
    "scripts.engineering.repo": {
        "check-inventory": "scripts/engineering/repo/check_scripts_inventory.py",
        "check-catalog": "scripts/engineering/repo/check_scripts_catalog.py",
    },
}
MANIFEST_DEFAULT: Final[str] = "configs/quality/scripts_inventory_manifest.json"
DEPRECATION_REPORT_DEFAULT: Final[str] = (
    "reports/quality/scripts_deprecation_backlog.md"
)
LIFECYCLE_REGISTRY_DEFAULT: Final[str] = (
    "configs/quality/scripts_lifecycle_registry.json"
)
SCHEMA_VERSION: Final[str] = "1.0"
MAX_SEARCH_FILE_BYTES: Final[int] = 512 * 1024
STRONG_ACTIVE_GROUPS: Final[frozenset[str]] = frozenset(
    {"ci", "build", "skills", "agents"}
)
LEGACY_MANUAL_OPS_SCRIPTS: Final[frozenset[str]] = frozenset(
    {
        "scripts/ops/maintenance/github/close_superseded_prs.sh",
        "scripts/ops/maintenance/github/close_duplicate_prs_wave2.sh",
        "scripts/ops/maintenance/github/close_duplicate_prs_wave3.sh",
    }
)
LEGACY_ISSUE_SPECIFIC_OPS_SCRIPTS: Final[frozenset[str]] = frozenset(
    {
        "scripts/ops/maintenance/github/post_issue_rescope_comments.sh",
        "scripts/ops/maintenance/github/update_issue_rescope_bodies.sh",
    }
)
LEGACY_INTERNAL_AI_LAUNCHERS: Final[frozenset[str]] = frozenset(
    {
        "scripts/ai/code-reviewer.sh",
        "scripts/ai/data-engineer.sh",
        "scripts/ai/literature-researcher.sh",
    }
)
LEGACY_NAMED_SCRIPTS: Final[frozenset[str]] = frozenset()
LEGACY_SRC_TOOLS_WRAPPERS: Final[frozenset[str]] = frozenset(set())
DEPRECATED_LEGACY_PATHS: Final[frozenset[str]] = frozenset(
    {
        "scripts/engineering/qa/generate_reports.py",
    }
)
ACTIVE_EXPLICIT_SCRIPTS: Final[frozenset[str]] = frozenset(
    {
        "scripts/ci_check_docs_parity.sh",
        "scripts/ops/support/repo/cleanup_repository.py",
        "scripts/data_quality/check_dq_dsl_parity.py",
        "scripts/engineering/ci/validate_control_plane_artifacts.py",
        "scripts/engineering/ci/update_test_telemetry_baseline.py",
        "scripts/ops/data/__main__.py",
        "scripts/ai/codex/helper/test-basic.sh",
        "scripts/ai/codex/helper/check-env.ps1",
        "scripts/ai/codex/helper/check-env.sh",
        "scripts/ai/codex/helper/setup-env.sh",
        "scripts/ai/gemini/helper/check-env.ps1",
        "scripts/ai/gemini/helper/setup-env.sh",
        "scripts/ai/vibe/helper/check-env.ps1",
        "scripts/ai/vibe/helper/check-env.sh",
        "scripts/ai/vibe/helper/setup-env.ps1",
        "scripts/ai/vibe/helper/setup-env.sh",
        "scripts/ops/runtime/docker/restart-docker.ps1",
        "scripts/ops/runtime/neo4j/neo4j-recovery-checklist.ps1",
        "scripts/ops/runtime/neo4j/neo4j_quick_start.sh",
        "scripts/ops/runtime/neo4j/start-neo4j-audit.ps1",
        "scripts/ops/runtime/neo4j/start-neo4j-audit.sh",
    }
)
SUPPORTING_LIFECYCLE_DECISIONS: Final[frozenset[str]] = frozenset(
    {
        "compatibility_wrapper",
        "internal_compatibility_launcher",
        "mcp_compatibility_wrapper",
        "windows_compatibility_wrapper",
        "shared_helper_module",
        "internal_helper_orphan",
        "legacy_manual_utility",
    }
)
NON_ACTIVE_STATUSES: Final[tuple[str, ...]] = (
    "unknown",
    "orphan",
    "temporary_diagnostic",
    "supporting",
    "legacy",
)


@dataclass(frozen=True)
class RefEvidence:
    """Reference evidence item for a script."""

    path: str
    line: int
    text: str
    source_group: str


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _iter_script_files_in_base(base: Path) -> list[Path]:
    scripts: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIR_NAMES]
        current_path = Path(dirpath)
        for filename in filenames:
            file_path = current_path / filename
            if not file_path.is_file():
                continue
            if ".fixture." in file_path.name:
                continue
            if (
                file_path.suffix not in SCRIPT_EXTENSIONS
                or file_path.name == PACKAGE_INIT_FILENAME
            ):
                continue
            scripts.append(file_path)
    return scripts


def _iter_scripts(root: Path) -> list[Path]:
    scripts: list[Path] = []
    for rel_root in SCRIPT_ROOTS:
        base = root / rel_root
        if not base.exists():
            continue
        scripts.extend(_iter_script_files_in_base(base))
    return sorted(set(scripts))


def _is_skipped_rel_path(rel_path: str) -> bool:
    return any(
        rel_path == prefix.rstrip("/") or rel_path.startswith(prefix)
        for prefix in SKIP_PATH_PREFIXES
    )


def _should_include_search_file(root: Path, file_path: Path) -> bool:
    rel_path = file_path.relative_to(root).as_posix()
    if _is_skipped_rel_path(rel_path):
        return False
    if file_path.suffix.lower() in SKIP_FILE_EXTENSIONS:
        return False
    try:
        if file_path.stat().st_size > MAX_SEARCH_FILE_BYTES:
            return False
    except OSError:
        return False
    return True


def _iter_dir_search_files(root: Path, base: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        current_path = Path(dirpath)
        rel_dir = current_path.relative_to(root).as_posix()
        if _is_skipped_rel_path(f"{rel_dir}/"):
            dirnames.clear()
            continue

        dirnames[:] = [name for name in dirnames if name not in SKIP_DIR_NAMES]
        for filename in filenames:
            file_path = current_path / filename
            if _should_include_search_file(root, file_path):
                files.append(file_path)
    return files


def _iter_git_tracked_search_files(root: Path) -> list[Path] | None:
    """Return tracked search files when git metadata is available.

    Restricting reference discovery to tracked paths keeps the inventory
    identical on clean Linux CI checkouts and developer worktrees that carry
    local untracked reports/docs under SEARCH_ROOTS.
    """
    try:
        completed = __import__("subprocess").run(
            ["git", "-C", str(root), "ls-files", "-z", "--", *SEARCH_ROOTS],
            check=False,
            capture_output=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None

    files: list[Path] = []
    for raw in completed.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="surrogateescape").replace("\\", "/")
        path = root / rel
        if path.is_file() and _should_include_search_file(root, path):
            files.append(path)
    return sorted(set(files))


def _iter_search_files(root: Path) -> list[Path]:
    tracked = _iter_git_tracked_search_files(root)
    if tracked is not None:
        return tracked

    files: list[Path] = []
    for rel in SEARCH_ROOTS:
        path = root / rel
        if not path.exists():
            continue
        if path.is_file():
            if _should_include_search_file(root, path):
                files.append(path)
            continue
        files.extend(_iter_dir_search_files(root, path))
    return sorted(set(files))


def _source_group(rel_path: str) -> str:
    if rel_path.startswith((".github/workflows/", ".circleci/")):
        return "ci"
    if rel_path == ".pre-commit-config.yaml":
        return "ci"
    if rel_path.startswith(".codex/skills/"):
        return "skills"
    if rel_path.startswith(".codex/agents/"):
        return "agents"
    if rel_path in {"Makefile", "makefile", "pyproject.toml"}:
        return "build"
    if rel_path.startswith("tests/"):
        return "tests"
    if rel_path.startswith("docs/"):
        return "docs"
    if rel_path == "AGENTS.md":
        return "agents"
    if rel_path.startswith(_SCRIPTS_PREFIX):
        return "scripts"
    return "other"


def _discover_refs(root: Path, scripts: list[Path]) -> dict[str, list[RefEvidence]]:
    rel_scripts = [path.relative_to(root).as_posix() for path in scripts]
    script_set = set(rel_scripts)
    basename_map = _build_basename_map(rel_scripts)
    refs: dict[str, list[RefEvidence]] = {item: [] for item in rel_scripts}
    for script_rel in rel_scripts:
        for alias in SCRIPT_PATH_ALIASES.get(script_rel, ()):
            refs.setdefault(alias, [])
    search_files = _iter_search_files(root)

    for file_path in search_files:
        discovered = _discover_refs_in_file(
            root=root,
            file_path=file_path,
            script_set=script_set,
            basename_map=basename_map,
        )
        if not discovered:
            continue
        for script_rel, evidence in discovered:
            refs[script_rel].append(evidence)
            for alias in SCRIPT_PATH_ALIASES.get(script_rel, ()):
                refs.setdefault(alias, []).append(evidence)
    return refs


def _line_has_reference_candidate(
    normalized_line: str,
    basename_map: dict[str, tuple[str, ...]],
) -> bool:
    return (
        any(token in normalized_line for token in SCRIPT_PATH_TOKENS)
        or MODULE_REF_CANDIDATE_PATTERN.search(normalized_line) is not None
        or _line_has_basename_script_candidate(normalized_line, basename_map)
    )


def _make_ref_evidence(
    *,
    rel: str,
    line_no: int,
    raw_line: str,
    source_group: str,
) -> RefEvidence:
    return RefEvidence(
        path=rel,
        line=line_no,
        text=raw_line.strip()[:200],
        source_group=source_group,
    )


def _discover_script_path_refs(
    *,
    rel: str,
    line_no: int,
    raw_line: str,
    normalized_line: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    discovered: list[tuple[str, RefEvidence]] = []
    evidence = _make_ref_evidence(
        rel=rel, line_no=line_no, raw_line=raw_line, source_group=source_group
    )
    for script_rel in set(SCRIPT_PATH_CANDIDATE_PATTERN.findall(normalized_line)):
        candidate_paths = (script_rel, *SCRIPT_PATH_ALIASES.get(script_rel, ()))
        for candidate_path in candidate_paths:
            if candidate_path not in script_set or rel == candidate_path:
                continue
            discovered.append((candidate_path, evidence))
    return discovered


def _discover_module_refs(
    *,
    rel: str,
    line_no: int,
    raw_line: str,
    normalized_line: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    evidence = _make_ref_evidence(
        rel=rel, line_no=line_no, raw_line=raw_line, source_group=source_group
    )
    discovered: list[tuple[str, RefEvidence]] = []
    for module_name in set(MODULE_REF_CANDIDATE_PATTERN.findall(normalized_line)):
        module_path = module_name.replace(".", "/")
        for candidate_path in (f"{module_path}/__main__.py", f"{module_path}.py"):
            if candidate_path in script_set and rel != candidate_path:
                discovered.append((candidate_path, evidence))
    return discovered


def _relative_import_module_names(node: ast.ImportFrom) -> list[str]:
    if node.module:
        return [node.module]
    return [alias.name for alias in node.names if alias.name != "*"]


def _relative_import_base_parts(
    package_parts: tuple[str, ...], level: int
) -> tuple[str, ...] | None:
    retained_parts = len(package_parts) - (level - 1)
    if retained_parts < 0:
        return None
    return package_parts[:retained_parts]


def _relative_import_candidate_paths(
    base_parts: tuple[str, ...], module_name: str
) -> tuple[str, str]:
    module_parts = tuple(module_name.split("."))
    candidate_base = Path(*base_parts, *module_parts)
    return (
        candidate_base.with_suffix(".py").as_posix(),
        (candidate_base / PACKAGE_INIT_FILENAME).as_posix(),
    )


def _relative_import_hits_for_node(
    node: ast.ImportFrom,
    *,
    package_parts: tuple[str, ...],
    lines: list[str],
    rel: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    """Resolve one relative ImportFrom node to inventoried helper module paths."""
    if node.level == 0:
        return []
    base_parts = _relative_import_base_parts(package_parts, node.level)
    if base_parts is None:
        return []
    raw_line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
    evidence = _make_ref_evidence(
        rel=rel,
        line_no=node.lineno,
        raw_line=raw_line,
        source_group=source_group,
    )
    discovered: list[tuple[str, RefEvidence]] = []
    for module_name in _relative_import_module_names(node):
        for candidate_path in _relative_import_candidate_paths(base_parts, module_name):
            if candidate_path in script_set and candidate_path != rel:
                discovered.append((candidate_path, evidence))
    return discovered


def _absolute_script_import_hits_for_node(
    node: ast.ImportFrom,
    *,
    lines: list[str],
    rel: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    """Resolve absolute ``scripts.*`` / ``src.tools.*`` imports to inventory paths."""
    if node.level != 0 or not node.module or not _is_script_module(node.module):
        return []
    module = node.module
    raw_line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
    evidence = _make_ref_evidence(
        rel=rel,
        line_no=node.lineno,
        raw_line=raw_line,
        source_group=source_group,
    )
    candidate_module = Path(*module.split("."))
    candidates = list(_module_file_candidates(candidate_module))
    candidates.extend(
        candidate
        for alias in node.names
        if alias.name != "*"
        for candidate in _module_file_candidates(candidate_module / alias.name)
    )
    return [
        (candidate, evidence)
        for candidate in candidates
        if candidate in script_set and candidate != rel
    ]


def _is_script_module(module: str) -> bool:
    return module in {"scripts", "src.tools"} or module.startswith(
        ("scripts.", "src.tools.")
    )


def _module_file_candidates(module_path: Path) -> tuple[str, str]:
    return (
        module_path.with_suffix(".py").as_posix(),
        (module_path / PACKAGE_INIT_FILENAME).as_posix(),
    )


def _subprocess_module_arg(node: ast.Call) -> ast.Constant | None:
    """Return the module token of an explicit subprocess Python -m command."""
    if not isinstance(node.func, ast.Attribute) or not isinstance(
        node.func.value, ast.Name
    ):
        return None
    if node.func.value.id != "subprocess" or node.func.attr not in {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
    }:
        return None
    argv = (
        node.args[0]
        if node.args
        else next(
            (keyword.value for keyword in node.keywords if keyword.arg == "args"), None
        )
    )
    if not isinstance(argv, (ast.List, ast.Tuple)) or len(argv.elts) < 3:
        return None
    command, flag, module = argv.elts[:3]
    if ast.unparse(command) != "sys.executable" and not (
        isinstance(command, ast.Constant)
        and command.value in ("python", "python3", "py")
    ):
        return None
    if not (
        isinstance(flag, ast.Constant)
        and flag.value == "-m"
        and isinstance(module, ast.Constant)
        and isinstance(module.value, str)
        and _is_script_module(module.value)
    ):
        return None
    return module


def _discover_python_ast_refs(
    *,
    rel: str,
    text: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    """Resolve concrete Python imports and subprocess module invocations."""
    if not rel.endswith(".py"):
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []

    package_parts = Path(rel).parent.parts
    lines = text.splitlines()
    discovered: list[tuple[str, RefEvidence]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and (module := _subprocess_module_arg(node)) is not None
        ):
            module_path = str(module.value).replace(".", "/")
            evidence = _make_ref_evidence(
                rel=rel,
                line_no=module.lineno,
                raw_line=lines[module.lineno - 1],
                source_group=source_group,
            )
            discovered.extend(
                (path, evidence)
                for path in (f"{module_path}/__main__.py", f"{module_path}.py")
                if path in script_set and path != rel
            )
        if not isinstance(node, ast.ImportFrom):
            continue
        discovered.extend(
            _relative_import_hits_for_node(
                node,
                package_parts=package_parts,
                lines=lines,
                rel=rel,
                source_group=source_group,
                script_set=script_set,
            )
        )
        discovered.extend(
            _absolute_script_import_hits_for_node(
                node,
                lines=lines,
                rel=rel,
                source_group=source_group,
                script_set=script_set,
            )
        )
    return discovered


def _discover_basename_refs(
    *,
    rel: str,
    line_no: int,
    raw_line: str,
    normalized_line: str,
    source_group: str,
    script_set: set[str],
    basename_map: dict[str, tuple[str, ...]],
) -> list[tuple[str, RefEvidence]]:
    discovered: list[tuple[str, RefEvidence]] = []
    evidence = _make_ref_evidence(
        rel=rel, line_no=line_no, raw_line=raw_line, source_group=source_group
    )
    basenames = {
        match.group(0)
        for match in BASENAME_REF_CANDIDATE_PATTERN.finditer(normalized_line)
    }
    for basename in basenames:
        for candidate_path in _resolve_basename_candidates(
            rel=rel, basename=basename, basename_map=basename_map
        ):
            if candidate_path not in script_set or rel == candidate_path:
                continue
            discovered.append((candidate_path, evidence))
    return discovered


def _build_basename_map(script_paths: list[str]) -> dict[str, tuple[str, ...]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for script_path in script_paths:
        grouped[Path(script_path).name].append(script_path)
    return {basename: tuple(sorted(paths)) for basename, paths in grouped.items()}


def _discover_refs_in_file(
    root: Path,
    file_path: Path,
    script_set: set[str],
    basename_map: dict[str, tuple[str, ...]],
) -> list[tuple[str, RefEvidence]]:
    rel = file_path.relative_to(root).as_posix()
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []

    normalized_text = text.replace("\\", "/")
    has_script_path_refs = any(token in normalized_text for token in SCRIPT_PATH_TOKENS)
    has_module_refs = MODULE_REF_CANDIDATE_PATTERN.search(normalized_text) is not None
    has_relative_import_refs = (
        rel.endswith(".py")
        and RELATIVE_IMPORT_CANDIDATE_PATTERN.search(text) is not None
    )
    has_absolute_script_import_refs = (
        rel.endswith(".py")
        and ABSOLUTE_SCRIPT_IMPORT_CANDIDATE_PATTERN.search(text) is not None
    )
    has_subprocess_module_refs = (
        rel.endswith(".py")
        and "subprocess." in text
        and "-m" in text
        and MODULE_STRING_REF_PATTERN.search(text) is not None
    )
    has_dispatcher_module_refs = _has_dispatcher_module_refs(rel, normalized_text)
    has_basename_refs = _line_has_basename_script_candidate(
        normalized_text, basename_map
    )
    if not (
        has_script_path_refs
        or has_module_refs
        or has_relative_import_refs
        or has_absolute_script_import_refs
        or has_dispatcher_module_refs
        or has_subprocess_module_refs
        or has_basename_refs
    ):
        return []

    source_group = _source_group(rel)
    discovered = _discover_module_command_refs_in_file(
        rel=rel,
        text=text,
        normalized_text=normalized_text,
        source_group=source_group,
        script_set=script_set,
    )
    if (
        has_relative_import_refs
        or has_absolute_script_import_refs
        or has_subprocess_module_refs
    ):
        discovered.extend(
            _discover_python_ast_refs(
                rel=rel,
                text=text,
                source_group=source_group,
                script_set=script_set,
            )
        )
    discovered.extend(
        _discover_dispatcher_module_refs_in_file(
            rel=rel,
            text=text,
            normalized_text=normalized_text,
            source_group=source_group,
            script_set=script_set,
        )
    )
    original_lines = text.splitlines()
    normalized_lines = normalized_text.splitlines()
    for line_no, (raw_line, normalized_line) in enumerate(
        zip(original_lines, normalized_lines, strict=True),
        start=1,
    ):
        if not _line_has_reference_candidate(normalized_line, basename_map):
            continue
        discovered.extend(
            _discover_refs_from_line(
                rel=rel,
                line_no=line_no,
                raw_line=raw_line,
                normalized_line=normalized_line,
                source_group=source_group,
                script_set=script_set,
                basename_map=basename_map,
            )
        )
    return discovered


def _has_dispatcher_module_refs(rel: str, normalized_text: str) -> bool:
    """Detect canonical command dispatcher module mappings."""
    if not rel.startswith(_SCRIPTS_PREFIX) or not rel.endswith("/__main__.py"):
        return False
    return "scripts." in normalized_text or "src.tools." in normalized_text


def _discover_dispatcher_module_refs_in_file(
    *,
    rel: str,
    text: str,
    normalized_text: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    """Resolve ``COMMAND_MODULES``-style dispatcher strings to script paths."""
    if not _has_dispatcher_module_refs(rel, normalized_text):
        return []

    discovered: list[tuple[str, RefEvidence]] = []
    for module_name in set(MODULE_STRING_REF_PATTERN.findall(normalized_text)):
        candidate_path = f"{module_name.replace('.', '/')}.py"
        if candidate_path not in script_set or rel == candidate_path:
            continue
        line_no, raw_line = _get_first_module_string_line(
            text=text,
            module_name=module_name,
        )
        discovered.append(
            (
                candidate_path,
                _make_ref_evidence(
                    rel=rel,
                    line_no=line_no,
                    raw_line=raw_line,
                    source_group=source_group,
                ),
            )
        )
    return discovered


def _get_first_module_string_line(*, text: str, module_name: str) -> tuple[int, str]:
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if module_name in raw_line:
            return line_no, raw_line
    return 1, ""


def _discover_module_command_refs_in_file(
    *,
    rel: str,
    text: str,
    normalized_text: str,
    source_group: str,
    script_set: set[str],
) -> list[tuple[str, RefEvidence]]:
    """Resolve dispatcher-style ``python -m scripts.* <command>`` references."""
    discovered: list[tuple[str, RefEvidence]] = []
    for module_name, command_map in MODULE_COMMAND_SCRIPT_ALIASES.items():
        if module_name not in normalized_text:
            continue
        for command_name, script_rel in command_map.items():
            if script_rel not in script_set or rel == script_rel:
                continue
            if not _has_module_command_reference(
                normalized_text=normalized_text,
                module_name=module_name,
                command_name=command_name,
            ):
                continue
            line_no, raw_line = _get_first_module_command_line(
                text=text,
                module_name=module_name,
                command_name=command_name,
            )
            discovered.append(
                (
                    script_rel,
                    _make_ref_evidence(
                        rel=rel,
                        line_no=line_no,
                        raw_line=raw_line,
                        source_group=source_group,
                    ),
                )
            )
    return discovered


def _has_module_command_reference(
    *,
    normalized_text: str,
    module_name: str,
    command_name: str,
) -> bool:
    if module_name not in normalized_text:
        return False
    command_pattern = rf"(?<![\w-]){re.escape(command_name)}(?![\w-])"
    return re.search(command_pattern, normalized_text) is not None


def _get_first_module_command_line(
    *,
    text: str,
    module_name: str,
    command_name: str,
) -> tuple[int, str]:
    module_line: tuple[int, str] | None = None
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        normalized_line = raw_line.replace("\\", "/")
        if module_line is None and module_name in normalized_line:
            module_line = (line_no, raw_line)
        if command_name in normalized_line:
            return line_no, raw_line
    return module_line or (1, "")


def _line_has_basename_script_candidate(
    normalized_text: str, basename_map: dict[str, tuple[str, ...]]
) -> bool:
    for match in BASENAME_REF_CANDIDATE_PATTERN.finditer(normalized_text):
        if match.group(0) in basename_map:
            return True
    return False


def _discover_refs_from_line(
    *,
    rel: str,
    line_no: int,
    raw_line: str,
    normalized_line: str,
    source_group: str,
    script_set: set[str],
    basename_map: dict[str, tuple[str, ...]],
) -> list[tuple[str, RefEvidence]]:
    discovered: list[tuple[str, RefEvidence]] = []
    discovered.extend(
        _discover_script_path_refs(
            rel=rel,
            line_no=line_no,
            raw_line=raw_line,
            normalized_line=normalized_line,
            source_group=source_group,
            script_set=script_set,
        )
    )
    discovered.extend(
        _discover_module_refs(
            rel=rel,
            line_no=line_no,
            raw_line=raw_line,
            normalized_line=normalized_line,
            source_group=source_group,
            script_set=script_set,
        )
    )
    discovered.extend(
        _discover_basename_refs(
            rel=rel,
            line_no=line_no,
            raw_line=raw_line,
            normalized_line=normalized_line,
            source_group=source_group,
            script_set=script_set,
            basename_map=basename_map,
        )
    )
    return discovered


def _resolve_basename_candidates(
    *,
    rel: str,
    basename: str,
    basename_map: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    candidates = basename_map.get(basename, ())
    if len(candidates) <= 1:
        return candidates

    rel_parent = Path(rel).parent.as_posix()
    same_parent = tuple(
        candidate
        for candidate in candidates
        if Path(candidate).parent.as_posix() == rel_parent
    )
    if same_parent:
        return same_parent
    return ()


def _dedupe_refs(refs: list[RefEvidence]) -> list[RefEvidence]:
    seen: set[tuple[str, int, str]] = set()
    result: list[RefEvidence] = []
    for item in refs:
        key = (item.path, item.line, item.text)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return sorted(result, key=lambda item: (item.path, item.line, item.text))


def _status_from_lifecycle_decision(decision: str | None) -> str | None:
    if decision == "active":
        return "active"
    if decision == "temporary_diagnostic":
        return "temporary_diagnostic"
    if decision in SUPPORTING_LIFECYCLE_DECISIONS:
        return "supporting"
    return None


def _load_lifecycle_registry_entries(root: Path) -> dict[str, dict[str, object]]:
    registry_path = root / LIFECYCLE_REGISTRY_DEFAULT
    if not registry_path.exists():
        return {}
    try:
        registry = _load_json(registry_path)
    except ValueError:
        return {}

    entries_raw = registry.get("entries")
    if not isinstance(entries_raw, dict):
        return {}

    entries: dict[str, dict[str, object]] = {}
    for path_value, meta in entries_raw.items():
        if isinstance(path_value, str) and isinstance(meta, dict):
            entries[path_value] = meta
    return entries


def _load_lifecycle_decision_map(root: Path) -> dict[str, str]:
    decisions: dict[str, str] = {}
    for path_value, meta in _load_lifecycle_registry_entries(root).items():
        decision = meta.get("decision")
        if isinstance(decision, str):
            decisions[path_value] = decision
    return decisions


def _is_legacy_script(script_rel: str) -> bool:
    legacy_status_sets = (
        LEGACY_MANUAL_OPS_SCRIPTS,
        LEGACY_ISSUE_SPECIFIC_OPS_SCRIPTS,
        LEGACY_INTERNAL_AI_LAUNCHERS,
        LEGACY_NAMED_SCRIPTS,
        LEGACY_SRC_TOOLS_WRAPPERS,
        DEPRECATED_LEGACY_PATHS,
    )
    return any(script_rel in candidates for candidates in legacy_status_sets)


def _status_without_refs(script_rel: str, lifecycle_status: str | None) -> str:
    if lifecycle_status is not None:
        return lifecycle_status
    return "legacy" if ("_tmp" in script_rel or "debug_" in script_rel) else "orphan"


def _status_from_ref_groups(groups: set[str], lifecycle_status: str | None) -> str:
    if groups & {"ci", "build", "skills", "tests", "scripts", "agents"}:
        return "active"
    if lifecycle_status is not None:
        return lifecycle_status
    return "unknown"


def _status_for(
    script_rel: str,
    refs: list[RefEvidence],
    lifecycle_decisions: dict[str, str],
) -> str:
    lifecycle_status = _status_from_lifecycle_decision(
        lifecycle_decisions.get(script_rel)
    )
    if lifecycle_status in {"supporting", "temporary_diagnostic"}:
        return lifecycle_status

    groups = {item.source_group for item in refs}
    if _is_legacy_script(script_rel):
        return "active" if groups & STRONG_ACTIVE_GROUPS else "legacy"
    if script_rel in ACTIVE_EXPLICIT_SCRIPTS:
        return "active"
    if not refs:
        return _status_without_refs(script_rel, lifecycle_status)
    return _status_from_ref_groups(groups, lifecycle_status)


def _agent_usage(refs: list[RefEvidence]) -> list[str]:
    usages: set[str] = set()
    for item in refs:
        if item.path.startswith(".codex/skills/"):
            parts = item.path.split("/")
            if len(parts) >= 4:
                usages.add(parts[2])
            continue
        if item.path.startswith(".codex/agents/"):
            agent_name = Path(item.path).stem
            if agent_name:
                usages.add(agent_name)
    return sorted(usages)


def _apply_lifecycle_meta(row: dict[str, object], lifecycle_meta: object) -> None:
    if not isinstance(lifecycle_meta, dict):
        return
    owner = lifecycle_meta.get("owner")
    decision = lifecycle_meta.get("decision")
    review_by = lifecycle_meta.get("review_by")
    next_step = lifecycle_meta.get("next_step")
    if isinstance(owner, str) and owner.strip():
        row["owner"] = owner
    if isinstance(decision, str) and decision.strip():
        row["lifecycle_decision"] = decision
    if isinstance(review_by, str) and review_by.strip():
        row["review_by"] = review_by
    if isinstance(next_step, str) and next_step.strip():
        row["next_step"] = next_step


def _script_inventory_row(
    *,
    script_rel: str,
    script: Path,
    refs: list[RefEvidence],
    status: str,
    lifecycle_meta: object,
) -> dict[str, object]:
    row: dict[str, object] = {
        "path": script_rel,
        "type": script.suffix.lstrip("."),
        "status": status,
        "agent_usage": _agent_usage(refs),
        "reference_count": len(refs),
        "references": [
            {
                "path": item.path,
                "line": item.line,
                "source_group": item.source_group,
                "text": item.text,
            }
            for item in refs[:8]
        ],
    }
    _apply_lifecycle_meta(row, lifecycle_meta)
    return row


def _build_inventory(root: Path) -> dict[str, object]:
    scripts = _iter_scripts(root)
    refs_map = _discover_refs(root, scripts)
    lifecycle_registry_entries = _load_lifecycle_registry_entries(root)
    lifecycle_decisions = _load_lifecycle_decision_map(root)
    rows: list[dict[str, object]] = []
    status_counts: Counter[str] = Counter()
    group_counts: Counter[str] = Counter()

    for script in scripts:
        script_rel = script.relative_to(root).as_posix()
        refs = _dedupe_refs(refs_map[script_rel])
        status = _status_for(script_rel, refs, lifecycle_decisions)
        status_counts[status] += 1
        for group in {item.source_group for item in refs}:
            group_counts[group] += 1
        rows.append(
            _script_inventory_row(
                script_rel=script_rel,
                script=script,
                refs=refs,
                status=status,
                lifecycle_meta=lifecycle_registry_entries.get(script_rel, {}),
            )
        )

    rows.sort(key=lambda item: str(item["path"]))
    summary = {
        "total_scripts": len(rows),
        "status_counts": dict(sorted(status_counts.items())),
        "reference_group_coverage": dict(sorted(group_counts.items())),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": summary,
        "scripts": rows,
    }


def _stable_manifest(data: dict[str, object]) -> dict[str, object]:
    normalized = dict(data)
    normalized.pop("generated_at", None)
    return normalized


def _summary_total_mismatches(
    summary: dict[str, object], scripts: list[object]
) -> list[str]:
    mismatches: list[str] = []
    summary_total = summary.get("total_scripts")
    if not isinstance(summary_total, int):
        mismatches.append("summary.total_scripts must be an int")
    elif summary_total != len(scripts):
        mismatches.append(
            "summary.total_scripts does not match scripts[] "
            f"({summary_total} != {len(scripts)})"
        )
    return mismatches


def _recompute_script_status_counts(
    scripts: list[object],
) -> tuple[Counter[str], list[str]]:
    mismatches: list[str] = []
    recomputed_counts: Counter[str] = Counter()
    for index, item in enumerate(scripts):
        if not isinstance(item, dict):
            mismatches.append(f"scripts[{index}] must be an object")
            continue
        status = item.get("status")
        if not isinstance(status, str) or not status.strip():
            mismatches.append(f"scripts[{index}].status must be a non-empty string")
            continue
        recomputed_counts[status] += 1
    return recomputed_counts, mismatches


def _normalize_status_counts(
    summary_counts_raw: dict[object, object],
) -> tuple[dict[str, int], list[str]]:
    mismatches: list[str] = []
    normalized_summary_counts: dict[str, int] = {}
    for key, value in sorted(summary_counts_raw.items(), key=lambda item: str(item[0])):
        if not isinstance(key, str) or not key.strip():
            mismatches.append("summary.status_counts keys must be non-empty strings")
            continue
        if not isinstance(value, int):
            mismatches.append(f"summary.status_counts[{key!r}] must be an int")
            continue
        normalized_summary_counts[key] = value
    return normalized_summary_counts, mismatches


def _manifest_summary_mismatches(payload: dict[str, object]) -> list[str]:
    summary = payload.get("summary")
    if not isinstance(summary, dict):
        return ["Inventory payload must contain object field 'summary'"]

    scripts = payload.get("scripts")
    if not isinstance(scripts, list):
        return ["Inventory payload must contain list field 'scripts'"]

    mismatches = _summary_total_mismatches(summary, scripts)
    summary_counts_raw = summary.get("status_counts")
    if not isinstance(summary_counts_raw, dict):
        mismatches.append("summary.status_counts must be an object")
        return mismatches

    recomputed_counts, status_mismatches = _recompute_script_status_counts(scripts)
    mismatches.extend(status_mismatches)
    normalized_summary_counts, count_mismatches = _normalize_status_counts(
        summary_counts_raw
    )
    mismatches.extend(count_mismatches)
    if mismatches:
        return mismatches

    expected_counts = dict(sorted(recomputed_counts.items()))
    if normalized_summary_counts != expected_counts:
        mismatches.append(
            "summary.status_counts does not match scripts[] statuses "
            f"({normalized_summary_counts} != {expected_counts})"
        )
    return mismatches


def _write_manifest(path: Path, payload: dict[str, object]) -> None:
    _write_text_atomic(path, _render_manifest(payload))


def _render_manifest(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _prepare_manifest_write(
    path: Path,
    payload: dict[str, object],
) -> tuple[dict[str, object], bool]:
    """Return the manifest payload to persist and whether a write is needed.

    When the committed manifest differs only by the volatile ``generated_at``
    field, preserve the existing timestamp and skip the rewrite entirely. This
    keeps the inventory sync command idempotent and avoids timestamp-only repo
    churn from write-capable guardrails.
    """

    if not path.exists():
        return payload, True

    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return payload, True

    if not isinstance(existing, dict):
        return payload, True

    prepared = dict(payload)
    if _stable_manifest(existing) == _stable_manifest(payload):
        existing_generated_at = existing.get("generated_at")
        if existing_generated_at is not None:
            prepared["generated_at"] = existing_generated_at

    rendered = _render_manifest(prepared)
    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        return prepared, True
    return prepared, current != rendered


def _write_text_atomic(path: Path, content: str) -> None:
    """Write text atomically to avoid readers observing partial files."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.parent / (f".{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with temp_path.open("w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def _check(manifest_path: Path, actual: dict[str, object]) -> int:
    if not manifest_path.exists():
        print(f"[FAIL] Manifest not found: {manifest_path}")
        print("Run with --update to create baseline manifest.")
        return 1

    actual_mismatches = _manifest_summary_mismatches(actual)
    if actual_mismatches:
        print("[FAIL] Generated inventory payload is internally inconsistent:")
        for item in actual_mismatches:
            print(f"  - {item}")
        return 1

    expected = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_mismatches = _manifest_summary_mismatches(expected)
    if expected_mismatches:
        print(f"[FAIL] Manifest summary drift detected inside: {manifest_path}")
        for item in expected_mismatches:
            print(f"  - {item}")
        print("Run with --update to refresh manifest.")
        return 1

    if _stable_manifest(expected) == _stable_manifest(actual):
        print(f"[OK] Scripts inventory is in sync: {manifest_path}")
        return 0

    print(f"[FAIL] Scripts inventory drift detected: {manifest_path}")
    _print_manifest_drift_summary(expected=expected, actual=actual)
    print("Run with --update to refresh manifest.")
    return 1


def _scripts_by_path(items: list[object]) -> dict[str, dict[str, object]]:
    mapped: dict[str, dict[str, object]] = {}
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            mapped[str(item["path"])] = item
    return mapped


def _first_field_drift(
    expected: dict[str, object],
    actual: dict[str, object],
) -> tuple[str, object, object] | None:
    """Return the first differing field (key, expected, actual) if any."""
    for key in sorted(set(expected) | set(actual)):
        if expected.get(key) != actual.get(key):
            return key, expected.get(key), actual.get(key)
    return None


def _print_path_set_drift(
    *,
    only_expected: list[str],
    only_actual: list[str],
) -> None:
    if only_expected:
        print(f"  - only in manifest ({len(only_expected)}): {only_expected[:10]}")
    if only_actual:
        print(f"  - only in live scan ({len(only_actual)}): {only_actual[:10]}")


def _print_field_drift_samples(
    *,
    expected_by_path: dict[str, dict[str, object]],
    actual_by_path: dict[str, dict[str, object]],
    sample_limit: int = 8,
) -> int:
    """Print up to sample_limit field-level drift samples; return total changed count."""
    changed = 0
    for path in sorted(set(expected_by_path) & set(actual_by_path)):
        if expected_by_path[path] == actual_by_path[path]:
            continue
        changed += 1
        if changed > sample_limit:
            continue
        drift = _first_field_drift(expected_by_path[path], actual_by_path[path])
        if drift is None:
            continue
        key, exp_value, act_value = drift
        print(f"  - {path}.{key}: expected={exp_value!r} actual={act_value!r}")
    return changed


def _print_manifest_drift_summary(
    *,
    expected: dict[str, object],
    actual: dict[str, object],
) -> None:
    """Emit a short, actionable summary of inventory drift for CI logs."""

    expected_scripts = expected.get("scripts")
    actual_scripts = actual.get("scripts")
    if not isinstance(expected_scripts, list) or not isinstance(actual_scripts, list):
        print("  - scripts[] type mismatch between expected and actual payloads")
        return

    expected_by_path = _scripts_by_path(expected_scripts)
    actual_by_path = _scripts_by_path(actual_scripts)
    only_expected = sorted(set(expected_by_path) - set(actual_by_path))
    only_actual = sorted(set(actual_by_path) - set(expected_by_path))
    _print_path_set_drift(only_expected=only_expected, only_actual=only_actual)

    changed = _print_field_drift_samples(
        expected_by_path=expected_by_path,
        actual_by_path=actual_by_path,
    )
    if changed:
        print(f"  - scripts with field drift: {changed}")
    expected_summary = expected.get("summary")
    actual_summary = actual.get("summary")
    if expected_summary != actual_summary:
        print(
            f"  - summary drift: expected={expected_summary!r} actual={actual_summary!r}"
        )


def _group_non_active_scripts(
    scripts: object,
) -> dict[str, list[dict[str, object]]]:
    assert isinstance(scripts, list)
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for item in scripts:
        assert isinstance(item, dict)
        status = str(item.get("status", "unknown"))
        if status in NON_ACTIVE_STATUSES:
            grouped[status].append(item)
    return grouped


def _deprecation_next_step(status: str) -> str:
    if status == "unknown":
        return "Validate runtime usage; promote to active or mark deprecated."
    if status == "orphan":
        return "Plan staged removal or add explicit compatibility call-site."
    if status == "temporary_diagnostic":
        return "Retain only while the bounded troubleshooting flow remains live."
    if status == "supporting":
        return "Retain as a supporting surface/helper until a canonical replacement exists."
    return "Archive/remove after freeze window if no active consumers."


def _reference_count(item: dict[str, object]) -> int:
    ref_count_raw = item.get("reference_count", 0)
    return int(ref_count_raw) if isinstance(ref_count_raw, (int, float, str)) else 0


def _render_deprecation_section(
    *,
    status: str,
    entries: list[dict[str, object]],
) -> list[str]:
    lines = [
        f"## {status} ({len(entries)})",
        "",
        "| Script Path | Type | Reference Count | Owner | Lifecycle Decision | Suggested Next Step |",
        "|---|---|---:|---|---|---|",
    ]
    default_next_step = _deprecation_next_step(status)
    for item in entries:
        path_value = str(item["path"])
        type_value = str(item["type"])
        owner = str(item.get("owner") or "")
        lifecycle_decision = str(item.get("lifecycle_decision") or "")
        next_step = str(item.get("next_step") or default_next_step)
        lines.append(
            f"| `{path_value}` | `{type_value}` | {_reference_count(item)} | "
            f"{owner} | `{lifecycle_decision}` | {next_step} |"
        )
    lines.append("")
    return lines


def _write_deprecation_report(path: Path, payload: dict[str, object]) -> None:
    grouped = _group_non_active_scripts(payload["scripts"])

    lines = [
        "# Scripts Deprecation Backlog",
        "",
        "Auto-generated from `scripts/check_scripts_inventory.py`.",
        "",
    ]

    for status in NON_ACTIVE_STATUSES:
        entries = sorted(grouped.get(status, []), key=lambda row: str(row["path"]))
        lines.extend(_render_deprecation_section(status=status, entries=entries))

    _write_text_atomic(path, "\n".join(lines).rstrip() + "\n")


def _load_json(path: Path) -> dict[str, object]:
    raw_text = path.read_text(encoding="utf-8")

    def _key_locations(key: str) -> str:
        encoded_key = json.dumps(key, ensure_ascii=False)
        matches = list(re.finditer(rf"{re.escape(encoded_key)}\s*:", raw_text))
        locations = []
        for match in matches:
            line = raw_text.count("\n", 0, match.start()) + 1
            last_newline = raw_text.rfind("\n", 0, match.start())
            column = match.start() - last_newline
            locations.append(f"line {line}, column {column}")
        return ", ".join(locations) or "location unavailable"

    def _reject_duplicate_keys(
        pairs: list[tuple[str, object]],
    ) -> dict[str, object]:
        payload: dict[str, object] = {}
        for key, value in pairs:
            if key in payload:
                raise ValueError(
                    f"Duplicate JSON object key {key!r} in {path}; "
                    f"occurrences: {_key_locations(key)}"
                )
            payload[key] = value
        return payload

    try:
        raw = json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return raw


def _check_lifecycle_registry(
    root: Path,
    payload: dict[str, object],
    registry_rel_path: str,
    forbid_evaluate_active: bool,
) -> int:
    registry_path = root / registry_rel_path
    if not registry_path.exists():
        print(f"[FAIL] Lifecycle registry not found: {registry_path}")
        return 1

    try:
        registry = _load_json(registry_path)
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 1

    entries_raw = _extract_registry_entries(registry, registry_path)
    if entries_raw is None:
        return 1
    script_map = _build_script_map(payload)
    target_statuses = set(NON_ACTIVE_STATUSES)
    missing, invalid, forbidden = _validate_target_registry_entries(
        script_map=script_map,
        entries_raw=entries_raw,
        target_statuses=target_statuses,
        forbid_evaluate_active=forbid_evaluate_active,
    )
    stale, stale_invalid = _validate_stale_registry_entries(
        script_map=script_map,
        entries_raw=entries_raw,
        target_statuses=target_statuses,
    )
    invalid.extend(stale_invalid)

    if missing or stale or invalid or forbidden:
        _print_lifecycle_validation_failures(
            registry_path=registry_path,
            missing=missing,
            stale=stale,
            invalid=invalid,
            forbidden=forbidden,
        )
        return 1

    print(f"[OK] Lifecycle registry covers non-active scripts: {registry_path}")
    return 0


def _extract_registry_entries(
    registry: dict[str, object], registry_path: Path
) -> dict[str, object] | None:
    entries_raw = registry.get("entries")
    if isinstance(entries_raw, dict):
        return entries_raw
    print(
        f"[FAIL] Lifecycle registry must contain object field 'entries': {registry_path}"
    )
    return None


def _build_script_map(payload: dict[str, object]) -> dict[str, dict[str, object]]:
    script_rows = payload["scripts"]
    assert isinstance(script_rows, list)
    return {str(item["path"]): item for item in script_rows if isinstance(item, dict)}


def _validate_registry_entry_fields(
    path: str, entry: dict[str, object], required: set[str]
) -> list[str]:
    invalid: list[str] = []
    absent = sorted(required - set(entry.keys()))
    if absent:
        invalid.append(f"{path}: missing fields {absent}")
    decision = entry.get("decision")
    if not isinstance(decision, str) or not decision.strip():
        invalid.append(f"{path}: decision must be a non-empty string")
    return invalid


def _decision_status_inconsistencies(
    path: str, status: str, decision: str
) -> list[str]:
    expected_status = _status_from_lifecycle_decision(decision)
    if status == "supporting" and decision not in SUPPORTING_LIFECYCLE_DECISIONS:
        return [
            f"{path}: supporting status requires decision in "
            f"{sorted(SUPPORTING_LIFECYCLE_DECISIONS)}"
        ]
    if status == "temporary_diagnostic" and decision != "temporary_diagnostic":
        return [
            f"{path}: temporary_diagnostic status requires decision=temporary_diagnostic"
        ]
    if expected_status is not None and expected_status != status:
        return [
            f"{path}: decision {decision!r} is inconsistent with inventory status {status!r}"
        ]
    return []


def _validate_target_registry_entries(
    *,
    script_map: dict[str, dict[str, object]],
    entries_raw: dict[str, object],
    target_statuses: Set[str],
    forbid_evaluate_active: bool,
) -> tuple[list[str], list[str], list[str]]:
    missing: list[str] = []
    invalid: list[str] = []
    forbidden: list[str] = []
    required = {"owner", "decision", "review_by", "next_step"}

    for path, row in script_map.items():
        status = str(row.get("status", "unknown"))
        if status not in target_statuses:
            continue
        entry = entries_raw.get(path)
        if not isinstance(entry, dict):
            missing.append(path)
            continue
        invalid.extend(_validate_registry_entry_fields(path, entry, required))
        decision = entry.get("decision")
        if not isinstance(decision, str) or not decision.strip():
            continue
        if forbid_evaluate_active and decision == "evaluate_active":
            forbidden.append(path)
        invalid.extend(_decision_status_inconsistencies(path, status, decision))

    return missing, invalid, forbidden


def _validate_stale_registry_entries(
    *,
    script_map: dict[str, dict[str, object]],
    entries_raw: dict[str, object],
    target_statuses: Set[str],
) -> tuple[list[str], list[str]]:
    stale: list[str] = []
    invalid: list[str] = []

    for path, entry_value in entries_raw.items():
        if not isinstance(entry_value, dict):
            invalid.append(f"{path}: entry must be object")
            continue
        row_value = script_map.get(path)
        if row_value is None:
            stale.append(f"{path}: script not found in current inventory")
            continue
        status = str(row_value.get("status", "unknown"))
        if status not in target_statuses:
            stale.append(f"{path}: status changed to {status}")

    return stale, invalid


def _print_lifecycle_validation_failures(
    *,
    registry_path: Path,
    missing: list[str],
    stale: list[str],
    invalid: list[str],
    forbidden: list[str],
) -> None:
    print(f"[FAIL] Lifecycle registry validation failed: {registry_path}")
    if missing:
        print("  Missing entries:")
        for item in missing:
            print(f"    - {item}")
    if forbidden:
        print("  Forbidden decision values (evaluate_active):")
        for item in forbidden:
            print(f"    - {item}")
    if invalid:
        print("  Invalid entries:")
        for item in invalid:
            print(f"    - {item}")
    if stale:
        print("  Stale entries:")
        for item in stale:
            print(f"    - {item}")


def build_review_expiry_report(
    registry: dict[str, object], *, today: date | None = None
) -> dict[str, object]:
    """Report all lifecycle decisions against one UTC date, without enforcement."""
    as_of = today if today is not None else datetime.now(UTC).date()
    if not isinstance(registry, dict):
        raise ValueError("Lifecycle registry must be a mapping")
    entries = registry.get("entries")
    if not isinstance(entries, dict):
        raise ValueError("Lifecycle registry entries must be a mapping")
    expired: list[dict[str, str]] = []
    missing: list[str] = []
    invalid: list[str] = []
    for path, entry in sorted(entries.items()):
        raw = entry.get("review_by") if isinstance(entry, dict) else None
        if raw is None or raw == "":
            missing.append(path)
            continue
        try:
            review_by = date.fromisoformat(raw)
            if review_by.isoformat() != raw:
                raise ValueError("Expected YYYY-MM-DD")
        except (TypeError, ValueError):
            invalid.append(path)
            continue
        if review_by < as_of:
            expired.append(
                {
                    "path": path,
                    "review_by": raw,
                    "decision": str(entry.get("decision", "")),
                    "owner": str(entry.get("owner", "")),
                }
            )
    return {
        "as_of": as_of.isoformat(),
        "total_entries": len(entries),
        "expired_review_by_count": len(expired),
        "expired_by_decision": dict(
            sorted(Counter(row["decision"] for row in expired).items())
        ),
        "expired_entries": expired,
        "missing_review_by": missing,
        "invalid_review_by": invalid,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scripts inventory drift checker")
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT,
        help="Path to inventory manifest JSON",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print generated inventory JSON to stdout",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Write/update manifest file",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate current inventory against manifest file",
    )
    parser.add_argument(
        "--deprecation-report",
        default="",
        help=(
            "Optional path to write markdown backlog for non-active scripts. "
            f"Use default path with --deprecation-report={DEPRECATION_REPORT_DEFAULT}"
        ),
    )
    parser.add_argument(
        "--lifecycle-registry",
        default=LIFECYCLE_REGISTRY_DEFAULT,
        help="Path to lifecycle registry JSON for non-active scripts",
    )
    parser.add_argument(
        "--review-expiry",
        choices=("off", "report"),
        default="off",
        help="Report expired lifecycle review dates without failing on existing debt",
    )
    parser.add_argument(
        "--check-lifecycle",
        action="store_true",
        help="Validate lifecycle registry coverage for non-active scripts",
    )
    parser.add_argument(
        "--forbid-evaluate-active",
        action="store_true",
        help="Fail lifecycle validation if any entry has decision=evaluate_active",
    )
    return parser.parse_args(argv)


def _can_fast_path_json(args: argparse.Namespace) -> bool:
    """Return True when stdout JSON can skip full reference discovery."""
    return (
        args.json
        and not args.update
        and not args.check
        and not args.check_lifecycle
        and not str(args.deprecation_report).strip()
    )


def _build_fast_stdout_payload(root: Path) -> dict[str, object]:
    """Build a lightweight stdout payload without repository-wide reference scans."""
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": {
            "total_scripts": len(_iter_scripts(root)),
            "status_counts": {},
            "reference_group_coverage": {},
        },
    }


def _run_review_expiry_request(
    *, root: Path, args: argparse.Namespace
) -> tuple[bool, int]:
    """Emit a requested report and return its standalone flag and exit code."""
    if args.review_expiry != "report":
        return False, 0
    try:
        report = build_review_expiry_report(_load_json(root / args.lifecycle_registry))
    except (OSError, ValueError) as exc:
        print(f"[FAIL] Review expiry report: {exc}", file=sys.stderr)
        result = 1
    else:
        _write_ascii_json_stdout(report)
        result = 0
    report_only = not (
        args.update or args.check or args.check_lifecycle or args.deprecation_report
    )
    return report_only, result


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass
    args = parse_args(argv or sys.argv[1:])
    root = _project_root()
    report_only, review_expiry_result = _run_review_expiry_request(root=root, args=args)
    if report_only:
        return review_expiry_result
    if _can_fast_path_json(args):
        _write_ascii_json_stdout(_build_fast_stdout_payload(root))
        return 0

    manifest_path = root / args.manifest
    payload = (
        _load_json(manifest_path)
        if _can_use_manifest_payload_for_lifecycle_check(args, manifest_path)
        else _build_inventory(root)
    )

    if args.update:
        prepared_payload, wrote_manifest = _prepare_manifest_write(
            manifest_path, payload
        )
        if wrote_manifest:
            _write_manifest(manifest_path, prepared_payload)
            print(f"[OK] Updated scripts inventory manifest: {manifest_path}")
        else:
            print(
                f"[OK] Scripts inventory manifest is already synchronized: {manifest_path}"
            )

    check_result = _run_requested_checks(
        root=root, args=args, payload=payload, manifest_path=manifest_path
    )
    if check_result != 0:
        return check_result

    report_path_text = str(args.deprecation_report).strip()
    if report_path_text:
        report_path = root / report_path_text
        _write_deprecation_report(report_path, payload)
        print(f"[OK] Updated scripts deprecation report: {report_path}")

    _print_payload(args=args, payload=payload)

    return review_expiry_result


def _can_use_manifest_payload_for_lifecycle_check(
    args: argparse.Namespace,
    manifest_path: Path,
) -> bool:
    return (
        bool(args.check_lifecycle)
        and not bool(args.update)
        and not bool(args.check)
        and not bool(str(args.deprecation_report).strip())
        and manifest_path.exists()
    )


def _run_requested_checks(
    *,
    root: Path,
    args: argparse.Namespace,
    payload: dict[str, object],
    manifest_path: Path,
) -> int:
    if args.check:
        result = _check(manifest_path, payload)
        if result != 0:
            return result

    if args.check_lifecycle:
        lifecycle_result = _check_lifecycle_registry(
            root=root,
            payload=payload,
            registry_rel_path=str(args.lifecycle_registry),
            forbid_evaluate_active=bool(args.forbid_evaluate_active),
        )
        if lifecycle_result != 0:
            return lifecycle_result
    return 0


def _coerce_int(value: object, *, default: int = 0) -> int:
    if isinstance(value, (int, float, str)):
        return int(value)
    return default


def _payload_status_counts(payload: dict[str, object]) -> tuple[int, dict[str, object]]:
    summary = payload.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("Inventory payload must contain object field 'summary'")
    total_scripts = _coerce_int(summary.get("total_scripts", 0))
    status_counts_raw = summary.get("status_counts", {})
    status_counts = status_counts_raw if isinstance(status_counts_raw, dict) else {}
    return total_scripts, status_counts


def _write_ascii_json_stdout(payload: dict[str, object]) -> None:
    """Write ASCII-only JSON bytes regardless of console codepage settings."""
    rendered = (
        json.dumps(
            payload,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        + "\n"
    )
    stdout_buffer = getattr(sys.stdout, "buffer", None)
    if stdout_buffer is not None:
        stdout_buffer.write(rendered.encode("ascii"))
        stdout_buffer.flush()
        return
    sys.stdout.write(rendered)


def _stdout_payload(payload: dict[str, object]) -> dict[str, object]:
    """Return a compact JSON payload suitable for console/stdout transport.

    The full inventory is still used for manifest updates and drift checks.
    For `--json` stdout we intentionally emit only summary-level data, which is
    sufficient for machine checks in this repository and avoids large captured
    subprocess payloads stalling on Windows codepage-constrained pipes.
    """
    return {
        "schema_version": payload.get("schema_version"),
        "generated_at": payload.get("generated_at"),
        "summary": payload.get("summary", {}),
    }


def _print_payload(*, args: argparse.Namespace, payload: dict[str, object]) -> None:
    if args.json:
        _write_ascii_json_stdout(_stdout_payload(payload))
        return

    total_scripts, status_counts = _payload_status_counts(payload)
    print(
        "[INFO] scripts={total} active={active} unknown={unknown} orphan={orphan} legacy={legacy}".format(
            total=total_scripts,
            active=status_counts.get("active", 0),
            unknown=status_counts.get("unknown", 0),
            orphan=status_counts.get("orphan", 0),
            legacy=status_counts.get("legacy", 0),
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
