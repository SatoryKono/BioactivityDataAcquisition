"""Find all inventory refs needing explicit relocation for the PR #13730 delta."""

import ast
import json
import subprocess
from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
OLD = "5c6ff50142a34012fe74d58a710d86215e4ab4d1"
NEW = "9ad39f2b8b84b0361dd54a8e7973be43b85ce14d"


def _git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.check_output(
        ["git", "-C", str(ROOT), *args], input=data
    )


def _snapshot(commit: str) -> dict[str, bytes]:
    entries = _git("ls-tree", "-rz", commit, "--", "src/bioetl").split(b"\0")
    sources: dict[str, bytes] = {}
    oids: dict[str, str] = {}
    for entry in filter(None, entries):
        meta, name = entry.split(b"\t", 1)
        path = name.decode()
        if path.endswith(".py"):
            oids[path] = meta.decode().split()[2]
    raw = _git(
        "cat-file",
        "--batch",
        data="".join(f"{v}\n" for v in oids.values()).encode(),
    )
    offset = 0
    for rel, oid in oids.items():
        end = raw.index(b"\n", offset)
        actual, kind, size = raw[offset:end].decode().split()
        assert actual == oid, (rel, actual, oid)
        offset = end + 1
        sources[rel] = raw[offset : offset + int(size)]
        offset += int(size) + 1
    return sources


old_src = _snapshot(OLD)
new_src = _snapshot(NEW)
changed = {
    p
    for p in set(old_src) | set(new_src)
    if old_src.get(p) != new_src.get(p)
}

cat = json.loads((ROOT / "configs/quality/external_resource_inventory.json").read_text(encoding="utf-8"))
resources: list = list(cat.get("resources", []))
for part in cat.get("resource_parts", []):
    resources.extend(json.loads((ROOT / part["file"]).read_text(encoding="utf-8"))["resources"])
delegations: list = list(cat.get("delegations_and_exclusions", []))


def _scope(tree: ast.AST, line: int) -> str:
    scopes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.lineno <= line <= (n.end_lineno or n.lineno)
    ]
    return ".".join(n.name for n in sorted(scopes, key=lambda n: n.lineno))


def _expression_candidates(ref, new_tree, scope):
    out = []
    for node in ast.walk(new_tree):
        if not isinstance(node, ast.Call):
            continue
        if ast.unparse(node.func) != ref["call"]:
            continue
        if _scope(new_tree, node.lineno) != scope:
            continue
        if "expression" in ref and ast.unparse(node) != ref["expression"]:
            continue
        out.append(node.lineno)
    return out


def _segment_candidates(ref, old_bytes, new_bytes, new_tree, scope):
    wanted = ref["source_segment"].strip()
    lines = [
        i
        for i, text in enumerate(new_bytes.decode().splitlines(), 1)
        if text.strip() == wanted and _scope(new_tree, i) == scope
    ]
    return lines


def _check_ref(row_id: str, field: str, ref: dict) -> None:
    if not isinstance(ref, dict) or ref.get("file") not in changed:
        return
    path = ref["file"]
    old_tree = ast.parse(old_src[path])
    scope = _scope(old_tree, int(ref["line"]))
    new_tree = ast.parse(new_src[path])
    if "expression" in ref:
        cands = _expression_candidates(ref, new_tree, scope)
    else:
        cands = _segment_candidates(ref, old_src[path], new_src[path], new_tree, scope)
    if len(cands) != 1:
        problems.append((row_id, field, path, ref.get("line"), ref.get("expression", ref.get("source_segment", ""))[:70], scope, cands))


problems: list[tuple] = []
for row in resources:
    for field in ("creation_sites", "production_binding", "cleanup_sources"):
        for ref in row.get(field, []) or []:
            _check_ref(row.get("identity"), field, ref)
for ref in delegations:
    _check_ref("delegation", "delegations", ref)

print(f"changed files: {len(changed)}")
print(f"problem refs: {len(problems)}")
for ident, field, path, line, expr, scope, cands in problems:
    print(f"{ident} | {field} | {path}:{line} | scope={scope} | cands={cands}")
    print(f"   expr: {expr}")
