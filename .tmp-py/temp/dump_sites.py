"""Dump context for every unreconciled acquisition site."""

import ast
import subprocess
from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
NEW = "9ad39f2b8b84b0361dd54a8e7973be43b85ce14d"


def _git(*args: str, data: bytes | None = None) -> bytes:
    import os

    env = dict(os.environ)
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = str(ROOT)
    return subprocess.check_output(["git", "-C", str(ROOT), *args], input=data, env=env)


def _snapshot(commit: str) -> dict[str, bytes]:
    out = _git("ls-tree", "-rz", commit, "--", "src/bioetl")
    oids: dict[str, str] = {}
    for entry in out.decode().split("\0"):
        if not entry:
            continue
        meta, name = entry.split("\t", 1)
        if name.endswith(".py"):
            oids[name] = meta.split()[2]
    raw = _git("cat-file", "--batch", data="".join(f"{v}\n" for v in oids.values()).encode())
    sources: dict[str, bytes] = {}
    offset = 0
    for rel, oid in oids.items():
        end = raw.index(b"\n", offset)
        actual, kind, size = raw[offset:end].decode().split()
        assert actual == oid, (rel, actual, oid)
        offset = end + 1
        sources[rel] = raw[offset : offset + int(size)]
        offset += int(size) + 1
    return sources


SITES = [
    ("src/bioetl/infrastructure/storage/target_classification_migration_preparation.py", [36, 38]),
    ("src/bioetl/infrastructure/storage/target_composite_candidate_io.py", [48]),
    ("src/bioetl/infrastructure/storage/target_composite_candidate_sources.py", [53, 153]),
    ("src/bioetl/infrastructure/storage/target_composite_candidates.py", [260, 333]),
    ("src/bioetl/infrastructure/storage/target_migration_composite.py", [134]),
    ("src/bioetl/infrastructure/storage/target_migration_composite_checks.py", [102]),
    ("src/bioetl/infrastructure/storage/target_migration_delta_history.py", [16, 42]),
    ("src/bioetl/infrastructure/storage/target_migration_dependencies.py", [171]),
    ("src/bioetl/infrastructure/storage/target_migration_ex013_seal.py", [118, 128]),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", [36, 39, 55, 57, 71, 105, 106, 107]),
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", [100, 103, 113, 120]),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", [136, 191, 217, 219, 293, 305, 317, 355, 373]),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal_access.py", [34]),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py", [110, 144]),
    ("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", [53, 57, 59, 121]),
    ("src/bioetl/infrastructure/storage/target_migration_synthetic.py", [42]),
    ("src/bioetl/infrastructure/storage/target_synthetic_rehearsal_binding.py", [66]),
]


def _scope(tree: ast.AST, line: int) -> str:
    scopes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.lineno <= line <= (n.end_lineno or line)
    ]
    return ".".join(n.name for n in sorted(scopes, key=lambda n: n.lineno))


new_src = _snapshot(NEW)
for path, lines in SITES:
    tree = ast.parse(new_src[path])
    for line in lines:
        node = next(
            (n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.lineno == line),
            None,
        )
        scope = _scope(tree, line)
        expr = ast.unparse(node)[:110] if node is not None else "<none?>"
        call = ast.unparse(node.func) if node is not None else "?"
        srclines = new_src[path].decode().splitlines()
        context = srclines[line - 1].strip()[:110]
        print(f"{path}:{line} | scope={scope} | call={call}")
        print(f"    src: {context}")
