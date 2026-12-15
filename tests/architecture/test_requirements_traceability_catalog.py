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
"""REQ-DOC-001: docs/01-requirements and tests cite only catalog REQ-* IDs.

Row-level SSOT is requirements-traceability-crosswalk.csv. This guard stops
orphan markdown IDs (e.g. REQ-DASH-004 missing a CSV row) and invented test
aliases (REQ-ARCH family members past CSV 001-007, REQ-PERF-*, …).
"""

from __future__ import annotations

import ast
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.architecture

_ROOT = Path(__file__).resolve().parents[2]
_CSV = (
    _ROOT
    / "docs"
    / "01-requirements"
    / "traceability"
    / "requirements-traceability-crosswalk.csv"
)
_REQUIREMENTS = _ROOT / "docs" / "01-requirements" / "REQUIREMENTS.md"
_REQ_DOCS = _ROOT / "docs" / "01-requirements"
_TESTS = _ROOT / "tests"

# Catalog IDs are family + three-digit suffix (REQ-ARCH-001, REQ-DASH-004).
_REQ_ID_RE = re.compile(r"REQ-[A-Z]+(?:-[A-Z]+)*-\d{3}")
_ACTIVE_COUNT_RE = re.compile(r"\*\*(\d+) active requirements\*\*")
_MUST_COUNT_RE = re.compile(r"^-\s+(\d+)\s+`MUST`;", re.MULTILINE)


def _catalog_ids() -> list[str]:
    with _CSV.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    ids = [row["requirement_id"] for row in rows]
    assert ids, f"empty catalog: {_CSV}"
    duplicates = sorted({item for item in ids if ids.count(item) > 1})
    assert not duplicates, f"duplicate CSV requirement_id values: {duplicates}"
    return ids


def _ids_in_tree(root: Path, pattern: str) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for path in sorted(root.rglob(pattern)):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(_ROOT).as_posix()
        for match in _REQ_ID_RE.finditer(text):
            hits.setdefault(match.group(0), []).append(rel)
    return hits


def test_requirements_index_counts_match_crosswalk_csv() -> None:
    """REQUIREMENTS.md headline counts must equal the CSV row inventory."""
    ids = _catalog_ids()
    with _CSV.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    must_count = sum(1 for row in rows if row["modality"] == "MUST")

    text = _REQUIREMENTS.read_text(encoding="utf-8")
    active = _ACTIVE_COUNT_RE.search(text)
    must_claimed = _MUST_COUNT_RE.search(text)
    assert active is not None, "REQUIREMENTS.md must state active requirement count"
    assert must_claimed is not None, "REQUIREMENTS.md must state MUST count"
    assert int(active.group(1)) == len(ids), (
        f"REQUIREMENTS.md claims {active.group(1)} active rows; CSV has {len(ids)}"
    )
    assert int(must_claimed.group(1)) == must_count, (
        f"REQUIREMENTS.md claims {must_claimed.group(1)} MUST; CSV has {must_count}"
    )


_FAMILY_PREFIX_RE = re.compile(r"`(REQ-[A-Z]+(?:-[A-Z]+)*)-\*`")


def test_critical_architecture_family_prefixes_exist_in_crosswalk() -> None:
    """REQ-* family tokens in the critical table must have CSV rows (#14209)."""
    catalog_prefixes = {item.rsplit("-", 1)[0] for item in _catalog_ids()}
    text = _REQUIREMENTS.read_text(encoding="utf-8")
    start = text.find("## Critical architecture requirements")
    end = text.find("## ADR coverage")
    assert start != -1 and end != -1, "critical architecture section markers missing"
    table = text[start:end]
    prefixes = _FAMILY_PREFIX_RE.findall(table)
    assert prefixes, "critical architecture table must list REQ-* families"
    missing = sorted({prefix for prefix in prefixes if prefix not in catalog_prefixes})
    assert not missing, (
        "REQUIREMENTS.md critical architecture table cites REQ families "
        f"missing from the crosswalk CSV: {missing}"
    )


def test_composite_critical_pointer_uses_normative_contract() -> None:
    """Composite index row points at RULES §2.10 / ADR-026, not a fake prefix."""
    text = _REQUIREMENTS.read_text(encoding="utf-8")
    start = text.find("## Critical architecture requirements")
    end = text.find("## ADR coverage")
    table = text[start:end]
    assert "REQ-COMPOSITE" not in table
    row = next((line for line in table.splitlines() if "ADR-026" in line), None)
    assert row is not None, "critical architecture table must keep the ADR-026 row"
    assert "§2.10" in row
    assert "`configs/composites/`" in row
    assert "composite contract" in row


def test_requirement_ids_in_docs_are_in_crosswalk_csv() -> None:
    """Every REQ-*-NNN in docs/01-requirements must have a CSV row."""
    catalog = set(_catalog_ids())
    found = _ids_in_tree(_REQ_DOCS, "*.md")
    orphans = sorted(req_id for req_id in found if req_id not in catalog)
    assert not orphans, (
        "docs/01-requirements cites REQ IDs missing from the crosswalk CSV:\n"
        + "\n".join(f"  {req_id}: {sorted(set(found[req_id]))}" for req_id in orphans)
    )


def test_requirement_ids_in_tests_are_in_crosswalk_csv() -> None:
    """Every REQ-*-NNN in tests/ must be a catalog ID (no invented aliases)."""
    catalog = set(_catalog_ids())
    found = _ids_in_tree(_TESTS, "*.py")
    invented = sorted(req_id for req_id in found if req_id not in catalog)
    assert not invented, (
        "tests/ cites REQ IDs missing from the crosswalk CSV:\n"
        + "\n".join(f"  {req_id}: {sorted(set(found[req_id]))}" for req_id in invented)
    )


def test_requirement_ids_in_rules_adr_and_src_are_in_crosswalk_csv() -> None:
    """RULES, accepted ADR, and src/bioetl must not invent REQ-* IDs (#9803)."""
    catalog = set(_catalog_ids())
    rules = _ROOT / "docs" / "00-project" / "RULES.md"
    adr_root = _ROOT / "docs" / "02-architecture" / "decisions"
    src_root = _ROOT / "src" / "bioetl"
    found: dict[str, list[str]] = {}
    for path in [
        rules,
        *sorted(adr_root.glob("ADR-*.md")),
        *sorted(src_root.rglob("*.py")),
    ]:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(_ROOT).as_posix()
        for match in _REQ_ID_RE.finditer(text):
            found.setdefault(match.group(0), []).append(rel)
    invented = sorted(req_id for req_id in found if req_id not in catalog)
    assert not invented, (
        "RULES/ADR/src cite REQ IDs missing from the crosswalk CSV:\n"
        + "\n".join(f"  {req_id}: {sorted(set(found[req_id]))}" for req_id in invented)
    )


def test_req_arch_040_041_protocol_headings_present_in_rules() -> None:
    """REQ-ARCH-040/041 protocol headings must remain in RULES.md."""
    text = (_ROOT / "docs" / "00-project" / "RULES.md").read_text(encoding="utf-8")
    assert "Обязательная Двойная Верификация (REQ-ARCH-040)" in text
    assert "Причины Ложных Утверждений (REQ-ARCH-041)" in text


_SURFACE_PATH_RE = re.compile(
    r"(?:`)?("
    r"(?:tests|src|scripts|docs|configs|grafana|\.github|reports)/[A-Za-z0-9_./\-]+"
    r"|(?:pyproject\.toml|uv\.lock|\.importlinter|\.pre-commit-config\.yaml|"
    r"\.gitignore|\.env\.example|\.gitleaks\.toml|docker-compose\.yml|"
    r"Dockerfile(?:\.[A-Za-z0-9_\-]+)?|Makefile|mkdocs\.yml)"
    r")(?:`)?"
)
_ROOT_SURFACE_FILES = {
    "pyproject.toml",
    "uv.lock",
    ".importlinter",
    ".pre-commit-config.yaml",
    ".gitignore",
    ".env.example",
    ".gitleaks.toml",
    "docker-compose.yml",
    "Makefile",
    "mkdocs.yml",
}


def _executable_surface_paths(surface: str) -> list[str]:
    """Extract checkout-relative path tokens from a CSV executable_surface cell."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _SURFACE_PATH_RE.finditer(surface):
        token = match.group(1).split("::", 1)[0].rstrip("/")
        if token not in seen:
            seen.add(token)
            found.append(token)
    for chunk in re.split(r"[;+]", surface):
        chunk = chunk.strip().strip("`").split("::", 1)[0].strip()
        if chunk.startswith(
            ("tests/", "src/", "scripts/", "docs/", "configs/", "grafana/", ".github/")
        ):
            token = chunk.rstrip("/")
        elif chunk in _ROOT_SURFACE_FILES or chunk.startswith("Dockerfile"):
            token = chunk
        else:
            continue
        if token not in seen:
            seen.add(token)
            found.append(token)
    return found


def test_executable_surface_paths_exist() -> None:
    """REQ-ARCH-041: confirmed CSV surfaces must cite paths that exist (#9940)."""
    with _CSV.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    missing: list[str] = []
    for row in rows:
        req_id = row["requirement_id"]
        surface = row.get("executable_surface") or ""
        for rel in _executable_surface_paths(surface):
            if not (_ROOT / rel).exists():
                missing.append(f"{req_id}: {rel}")
    assert not missing, (
        "crosswalk executable_surface cites paths missing from checkout:\n"
        + "\n".join(f"  {item}" for item in missing)
    )


def _python_symbol_exists(path: Path, symbol: str) -> bool:
    """Resolve a qualified definition in its lexical module/class scope."""
    scope = ast.parse(path.read_text(encoding="utf-8")).body
    for part in symbol.split("."):
        definition = next(
            (
                node
                for node in scope
                if isinstance(
                    node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                )
                and node.name == part
            ),
            None,
        )
        if definition is None:
            return False
        scope = definition.body
    return True


def test_named_source_symbols_resolve() -> None:
    """Explicit Python source selectors must name definitions in their module."""
    with _CSV.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    missing = []
    for row in rows:
        for match in re.finditer(
            r"(src/[A-Za-z0-9_./-]+\.py)::([^\s;+`]+)",
            row.get("executable_surface") or "",
        ):
            path, symbol = match.groups()
            if not (_ROOT / path).is_file() or not _python_symbol_exists(
                _ROOT / path, symbol
            ):
                missing.append(f"{row['requirement_id']}: {path}::{symbol}")
    assert not missing, "unresolved source symbols:\n" + "\n".join(missing)


def test_source_symbol_resolution_respects_scope() -> None:
    path = _ROOT / "src/bioetl/domain/medallion.py"
    assert _python_symbol_exists(path, "MedallionPolicy.for_run_type")
    assert not _python_symbol_exists(path, "for_run_type")
    assert not _python_symbol_exists(path, "MedallionPolicy.missing")


def test_named_source_symbols_reject_malformed_selector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = tmp_path / "crosswalk.csv"
    catalog.write_text(
        "requirement_id,executable_surface\n"
        "example,src/bioetl/domain/medallion.py::MedallionPolicy.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "_CSV", catalog)
    with pytest.raises(AssertionError, match=r"MedallionPolicy\."):
        test_named_source_symbols_resolve()


def _collect_selectors(*selectors: str) -> subprocess.CompletedProcess[str]:
    if not selectors:
        raise ValueError("an explicit pytest selector is required")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            *selectors,
            "--collect-only",
            "--artifact-selection=all",
            "--no-cov",
            "-q",
        ],
        cwd=_ROOT,
        env={**os.environ, "PYTEST_ADDOPTS": ""},
        capture_output=True,
        text=True,
        check=False,
    )


def test_named_pytest_selectors_resolve() -> None:
    """Named pytest nodes in the crosswalk must actually collect."""
    with _CSV.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    selectors = [
        (row["requirement_id"], match.group())
        for row in rows
        for match in re.finditer(
            r"tests/[A-Za-z0-9_./-]+\.py(?:::[A-Za-z0-9_\[\].-]+)+",
            " ".join(
                (
                    row.get("executable_surface") or "",
                    row.get("verification_method") or "",
                )
            ),
        )
    ]
    unique_selectors = tuple(dict.fromkeys(selector for _, selector in selectors))
    if not unique_selectors:
        return

    batch = _collect_selectors(*unique_selectors)
    if batch.returncode == 0:
        return

    # Keep requirement IDs and isolate each failed selector on the rare error path.
    results = {selector: _collect_selectors(selector) for selector in unique_selectors}
    failures = [
        f"{req_id}: {selector}\n{results[selector].stdout}{results[selector].stderr}"
        for req_id, selector in selectors
        if results[selector].returncode != 0
    ]
    pytest.fail(
        "unresolvable pytest selectors:\n" + "\n".join(failures)
        if failures
        else f"batch selector collection failed:\n{batch.stdout}{batch.stderr}"
    )


def test_selector_collection_rejects_missing_nodes() -> None:
    """A valid selector in the same batch must not hide a missing test."""
    module = Path(__file__).resolve().relative_to(_ROOT).as_posix()
    result = _collect_selectors(
        f"{module}::test_named_pytest_selectors_resolve",
        "tests/architecture/test_domain_purity.py::test_nonexistent_selector",
    )
    assert result.returncode != 0
    assert "test_nonexistent_selector" in result.stderr
    assert "not found" in result.stderr
