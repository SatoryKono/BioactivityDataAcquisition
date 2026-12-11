"""Keep the domain parent-structure surface free of any chemistry toolkit.

The no-op parent-structure port must answer without RDKit, and the domain
layer must never import a toolkit: a domain import would make the opt-in
parent pipeline depend on an optional chemistry extra.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.architecture

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DOMAIN_ROOT = _REPO_ROOT / "src" / "bioetl" / "domain"
_TOOLKIT_ROOTS = frozenset({"rdkit"})


def _imported_modules(path: Path) -> set[str]:
    """Return the module names imported by one source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


def test_domain_layer_never_imports_a_chemistry_toolkit() -> None:
    """The domain layer must not import RDKit directly."""
    offenders: list[str] = []
    for path in sorted(_DOMAIN_ROOT.rglob("*.py")):
        for module in _imported_modules(path):
            if module.split(".", 1)[0] in _TOOLKIT_ROOTS:
                relative = path.relative_to(_REPO_ROOT).as_posix()
                offenders.append(f"{relative}: {module}")
    assert not offenders, "Domain modules import a chemistry toolkit:\n" + "\n".join(
        offenders
    )


def test_noop_port_facade_loads_no_toolkit_in_a_clean_interpreter() -> None:
    """Importing the no-op port facade must not pull RDKit into the process."""
    statement = (
        "import sys\n"
        "import bioetl.domain.ports.noop\n"
        "loaded = sorted(name for name in sys.modules "
        "if name == 'rdkit' or name.startswith('rdkit.'))\n"
        "assert not loaded, f'rdkit modules imported: {loaded}'\n"
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(_REPO_ROOT / "src"), environment.get("PYTHONPATH")))
    )
    completed = subprocess.run(
        [sys.executable, "-c", statement],
        capture_output=True,
        text=True,
        cwd=_REPO_ROOT,
        env=environment,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
