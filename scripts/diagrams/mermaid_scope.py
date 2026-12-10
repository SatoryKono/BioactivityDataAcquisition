"""Select syntax validation inputs from an immutable Git comparison."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal

_FENCE = re.compile(r"^\x60{3}\s*mermaid\s*$", re.IGNORECASE)
_DECL = re.compile(
    r"^\s*(flowchart|graph|stateDiagram|classDiagram|sequenceDiagram|erDiagram|"
    r"mindmap|gantt|pie|xychart|C4Context|C4Container|C4Component|C4Dynamic)\b",
    re.IGNORECASE,
)
_SKIP = {"99-archive", "reports", "site"}
_SHARED = (
    "scripts/diagrams/",
    ".github/actions/setup-mermaid/",
    "docs/02-architecture/diagrams/theme/",
    "docs/02-architecture/diagrams/tooling/",
    "docs/02-architecture/diagrams/manifests/",
    "docs/assets/",
    "docs/overrides/",
)
Mode = Literal["none", "affected", "full"]
Blocks = list[tuple[int, str]]


def embedded_blocks(source: str) -> Iterator[tuple[int, str]]:
    """Keep the existing recognized-block grammar for full and targeted runs."""
    block: list[str] | None = None
    start = 0
    for number, line in enumerate(source.splitlines(), start=1):
        if block is None:
            if _FENCE.fullmatch(line.strip()):
                block = []
                start = number
        elif line.strip().startswith(chr(96) * 3):
            body = "\n".join(block).strip()
            if body and any(_DECL.match(item) for item in block):
                yield start, body
            block = None
        else:
            block.append(line)
    if block is not None and any(_DECL.match(item) for item in block):
        raise ValueError(f"Unterminated Mermaid block starting at line {start}")


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", os.fspath(root), *args])


def _revision(root: Path, sha: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Mermaid scope requires a full commit SHA")
    return _git(root, "rev-parse", "--verify", f"{sha}^{{commit}}").decode().strip()


def _markdown(path: PurePosixPath) -> bool:
    return (
        path.parts[0] == "docs"
        and path.suffix == ".md"
        and not _SKIP.intersection(path.parts[1:-1])
    )


def _standalone(path: PurePosixPath) -> bool:
    return (
        path.parts[0] == "docs"
        and path.suffix in {".mmd", ".mermaid"}
        and path.parts[1:2] != ("99-archive",)
    )


def _changed_paths(root: Path, base: str, tip: str) -> Iterator[tuple[str, str]]:
    diff = _git(root, "diff", "--no-renames", "--name-status", "-z", base, tip, "--")
    tokens = diff.split(b"\0")
    if tokens.pop() != b"" or len(tokens) % 2:
        raise ValueError("Incomplete Git diff while selecting Mermaid inputs")
    for status, name in zip(tokens[::2], tokens[1::2], strict=True):
        yield status.decode("ascii"), os.fsdecode(name)


def _needs_full(status: str, name: str) -> bool:
    shared_files = {
        "mkdocs.yml",
        ".github/workflows/docs.yml",
        ".gitattributes",
        ".gitmodules",
    }
    return (
        status not in {"A", "M", "D"}
        or name.startswith(_SHARED)
        or name in shared_files
        or re.fullmatch(r"tests/architecture/test_diagram[^/]*\.py", name) is not None
    )


def _regular_blob(root: Path, tip: str, name: str) -> bool:
    entry = _git(root, "ls-tree", "-z", tip, "--", f":(literal){name}")
    return entry.startswith((b"100644 blob ", b"100755 blob "))


def _changed_blocks(root: Path, base: str, tip: str, name: str, status: str) -> Blocks:
    source = _git(root, "show", f"{tip}:{name}").decode("utf-8")
    prior = (
        _git(root, "show", f"{base}:{name}").decode("utf-8") if status == "M" else ""
    )
    unchanged = Counter(body for _, body in embedded_blocks(prior))
    changed: Blocks = []
    for line, body in embedded_blocks(source):
        if unchanged[body]:
            unchanged[body] -= 1
        else:
            changed.append((line, body))
    return changed


def _mode(
    root: Path, base: str, tip: str
) -> tuple[Mode, list[Path], dict[Path, Blocks]]:
    base, tip = _revision(root, base), _revision(root, tip)
    sources: list[Path] = []
    markdown: dict[Path, Blocks] = {}
    for status, name in _changed_paths(root, base, tip):
        if _needs_full(status, name):
            return "full", [], {}
        if status == "D":
            continue  # Source deletions are checked independently by SVG drift.
        path = PurePosixPath(name)
        standalone, embedded = _standalone(path), _markdown(path)
        if not any((standalone, embedded)):
            continue
        if not _regular_blob(root, tip, name):
            return "full", [], {}
        if standalone:
            sources.append(root / name)
            continue
        changed = _changed_blocks(root, base, tip, name, status)
        if changed:
            markdown[root / name] = changed
    return ("affected" if any((sources, markdown)) else "none"), sources, markdown


def _markdown_paths(root: Path) -> Iterator[Path]:
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [name for name in subdirs if name not in _SKIP]
        for filename in sorted(files):
            if filename.endswith(".md"):
                yield Path(directory) / filename


def _emit_embedded(
    documents: Iterable[tuple[Path, Iterable[tuple[int, str]]]], stream: BinaryIO
) -> None:
    """Emit label and body pairs; this helper owns no filesystem writes."""
    for path, blocks in documents:
        for number, body in blocks:
            if "\0" in body:
                raise ValueError(f"NUL in Mermaid diagram input: {path}:{number}")
            label = os.fsencode(f"{path.as_posix()}:{number}")
            stream.write(label + b"\0" + body.encode("utf-8") + b"\0")


def main(argv: list[str] | None = None) -> int:
    """Expose classification and the shared extractor to the Docs workflow."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("scope", "sources", "embedded"):
        cmd = commands.add_parser(command)
        cmd.add_argument("--base")
        cmd.add_argument("--tip")
        if command == "embedded":
            cmd.add_argument("docs_root", type=Path)
    args = parser.parse_args(argv)
    if bool(args.base) != bool(args.tip) or (
        args.command != "embedded" and not args.base
    ):
        parser.error("both --base and --tip are required for Git-scoped inputs")
    root = Path(__file__).resolve().parents[2]
    mode, sources, markdown = (
        _mode(root, args.base, args.tip) if args.base else ("full", [], {})
    )
    if args.command == "scope":
        print(mode)
    elif args.command == "sources":
        for path in sources:
            sys.stdout.buffer.write(os.fsencode(path) + b"\0")
    else:
        documents = (
            (
                (path, embedded_blocks(path.read_text(encoding="utf-8")))
                for path in _markdown_paths(args.docs_root)
            )
            if mode == "full"
            else markdown.items()
        )
        _emit_embedded(documents, sys.stdout.buffer)
    return 0


# The trusted 6b0bfeba7d9 Docs workflow invokes this file directly.
if __name__ == "__main__":
    raise SystemExit(main())
