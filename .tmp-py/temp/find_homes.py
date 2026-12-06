"""Locate candidate new homes for moved inventory refs."""

import ast
import subprocess
from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
NEW = "9ad39f2b8b84b0361dd54a8e7973be43b85ce14d"


def _git(*args: str, data: bytes | None = None) -> bytes:
    env = None
    import os

    env = dict(os.environ)
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = str(ROOT)
    return subprocess.check_output(["git", "-C", str(ROOT), *args], input=data, env=env)


def _snapshot(commit: str) -> dict[str, bytes]:
    entries = _git("ls-tree", "-rz", commit, "--", "src/bioetl").split(b"\0")
    oids: dict[str, str] = {}
    for entry in filter(None, entries):
        meta, name = entry.split(b"\t", 1)
        path = name.decode()
        if path.endswith(".py"):
            oids[path] = meta.decode().split()[2]
    raw = _git(
        "cat-file", "--batch", data="".join(f"{v}\n" for v in oids.values()).encode()
    )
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


def _scope(tree: ast.AST, line: int) -> str:
    scopes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.lineno <= line <= (n.end_lineno or line)
    ]
    return ".".join(n.name for n in sorted(scopes, key=lambda n: n.lineno))


new_src = _snapshot(NEW)

QUERIES = [
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", None, "rglob"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", None, "write_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", None, "os.open"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", None, "fdopen"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", None, "locking"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", None, "flock"),
    ("src/bioetl/infrastructure/storage/target_candidates.py", None, "read_bytes"),
    ("src/bioetl/infrastructure/storage/target_candidates.py", None, "iterdir"),
    ("src/bioetl/infrastructure/storage/target_candidates.py", None, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_candidates.py", None, "write_deltalake"),
    ("src/bioetl/infrastructure/storage/target_candidates.py", "freeze_target_inputs", None),
    ("src/bioetl/infrastructure/storage/target_migration_dependencies.py", "_DependencyCollector.add", "read_bytes"),
]

for path, scope_filter, call_sub in QUERIES:
    tree = ast.parse(new_src[path])
    print(f"== {path} scope={scope_filter} call~{call_sub}")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        scope = _scope(tree, node.lineno)
        if scope_filter is not None and scope != scope_filter:
            continue
        func = ast.unparse(node.func)
        if call_sub is not None and call_sub not in func:
            continue
        print(f"  L{node.lineno} scope={scope} call={func}")
        print(f"    expr={ast.unparse(node)[:100]}")
