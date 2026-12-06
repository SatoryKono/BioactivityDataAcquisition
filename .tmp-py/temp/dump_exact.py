"""Dump exact flagged acquisition nodes with scope."""

import ast
import subprocess
from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
NEW = "9ad39f2b8b84b0361dd54a8e7973be43b85ce14d"

FLAGGED = [
    ("src/bioetl/infrastructure/storage/target_classification_migration_preparation.py", 36, "shutil.copytree"),
    ("src/bioetl/infrastructure/storage/target_classification_migration_preparation.py", 38, "shutil.copyfile"),
    ("src/bioetl/infrastructure/storage/target_composite_candidate_io.py", 48, "write_deltalake"),
    ("src/bioetl/infrastructure/storage/target_composite_candidate_sources.py", 53, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_composite_candidate_sources.py", 153, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_composite_candidates.py", 260, "asyncio.to_thread"),
    ("src/bioetl/infrastructure/storage/target_composite_candidates.py", 333, "shutil.copytree"),
    ("src/bioetl/infrastructure/storage/target_migration_composite.py", 134, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_composite_checks.py", 102, "log.open"),
    ("src/bioetl/infrastructure/storage/target_migration_delta_history.py", 16, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_delta_history.py", 42, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_dependencies.py", 171, "source_config.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_ex013_seal.py", 118, "meta.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_ex013_seal.py", 128, "acceptance.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 36, "os.open"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 39, "os.open"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 55, "os.open"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 57, "os.fdopen"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 71, "tempfile.NamedTemporaryFile"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 105, "fcntl.flock"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 106, "os.open"),
    ("src/bioetl/infrastructure/storage/target_migration_journal_io.py", 107, "os.fdopen"),
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", 100, "tempfile.TemporaryDirectory"),
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", 103, "tempfile.TemporaryDirectory"),
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", 113, "path.write_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", 120, "(source / 'content').write_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 136, "path.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 191, "(attempt / 'outcome.json').read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 217, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 219, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 293, "paths['config'].read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 305, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 317, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 355, "paths['candidate_config'].read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", 373, "attempt.rglob"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal_access.py", 34, "journal.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py", 110, "(checked['backup'] / 'journal.json').read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py", 144, "DeltaTable"),
    ("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", 53, "tempfile.TemporaryDirectory"),
    ("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", 57, "shutil.copyfile"),
    ("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", 59, "shutil.copytree"),
    ("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", 121, "source.read_bytes"),
    ("src/bioetl/infrastructure/storage/target_migration_synthetic.py", 42, "paths['candidate_config'].read_bytes"),
    ("src/bioetl/infrastructure/storage/target_synthetic_rehearsal_binding.py", 66, "path.read_bytes"),
]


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


def _scope(tree: ast.AST, line: int) -> str:
    scopes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.lineno <= line <= (n.end_lineno or line)
    ]
    return ".".join(n.name for n in sorted(scopes, key=lambda n: n.lineno))


new_src = _snapshot(NEW)
for path, line, call in FLAGGED:
    tree = ast.parse(new_src[path])
    matches = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and n.lineno == line and ast.unparse(n.func) == call
    ]
    scope = _scope(tree, line)
    exprs = [ast.unparse(n)[:100] for n in matches]
    print(f"{path}:{line} | scope={scope} | call={call} | matches={len(matches)}")
    for e in exprs:
        print(f"    expr={e}")
