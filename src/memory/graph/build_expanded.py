"""Build indexed file, module and pipeline relations from committed project sources."""

from __future__ import annotations

import argparse
import ast
import io
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from scripts.engineering.qa.import_graph_inventory import (
    RESOLUTION_RESOLVED,
    _collect_module_edges,
)

from memory.fs_confine import canonicalize_memory_path
from memory.graph.importers.expanded_json import default_expanded_graph_path
from memory.graph.sync_pkg.composite_pipeline_name import _composite_pipeline_name
from memory.graph.sync_pkg.entity_pipeline_identity import _entity_pipeline_identity
from memory.graph.sync_pkg.merge_storage_layer_config import (
    _entity_pipeline_sink_config,
    _merge_storage_layer_config,
    _storage_ref_from_output_path,
)
from memory.graph.sync_pkg.skip_entity_storage_layer import _skip_entity_storage_layer
from memory.storage import StorageConflictError, atomic_write_json, content_digest

_SOURCE_ROOTS = ("src/bioetl", "src/memory", "tests")
_CONFIG_ROOTS = ("configs/base/pipeline.yaml", "configs/entities", "configs/composites")


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], input=data, capture_output=True, check=True
    ).stdout


def _source_file(path: PurePosixPath) -> bool:
    if any(part.casefold().startswith(".env") for part in path.parts):
        return False
    if path.parts[0] == "configs":
        return (
            path.as_posix() == _CONFIG_ROOTS[0]
            or path.match("configs/entities/*/*.yaml")
            or path.match("configs/composites/*.yaml")
        )
    return path.suffix in {".py", ".pyi"}


def _committed_sources(root: Path, commit: str) -> dict[PurePosixPath, bytes]:
    listing = _git(root, "ls-tree", "-rz", commit, "--", *_SOURCE_ROOTS, *_CONFIG_ROOTS)
    objects: dict[PurePosixPath, bytes] = {}
    for row in listing.split(b"\0"):
        if not row:
            continue
        header, filename = row.split(b"\t", 1)
        mode, _, oid = header.split()
        path = PurePosixPath(filename.decode("utf-8"))
        if _source_file(path):
            if mode not in {b"100644", b"100755"}:
                raise ValueError(f"unsupported source file mode at {path}")
            objects[path] = oid
    # One Git process reads every blob from the pinned revision, including on Windows.
    unique = dict.fromkeys(objects.values())
    stream = io.BytesIO(
        _git(
            root,
            "cat-file",
            "--batch",
            data=b"\n".join(unique) + b"\n" if unique else b"",
        )
    )
    blobs: dict[bytes, bytes] = {}
    for oid in unique:
        actual, kind, length = stream.readline().split()
        if actual != oid or kind != b"blob":
            raise ValueError("unexpected Git object in snapshot input")
        blobs[oid] = stream.read(int(length))
        if stream.read(1) != b"\n":
            raise ValueError("incomplete Git blob stream")
    return {path: blobs[oid] for path, oid in objects.items()}


class _Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: dict[str, dict[str, Any]] = {}

    def node(self, key: str, kind: str, label: str, path: str = "", **meta: str) -> str:
        node = {
            "id": key,
            "node_type": kind,
            "label": label,
            "source_path": path,
            "meta": meta,
        }
        if self.nodes.setdefault(key, node) != node:
            raise ValueError(f"conflicting definitions for {key}")
        return key

    def edge(self, source: str, relation: str, target: str) -> None:
        key = f"{source}|{relation}|{target}"
        self.edges[key] = {"source": source, "edge_type": relation, "target": target}

    def storage(self, pipeline: str, relation: str, output_path: object) -> None:
        if not isinstance(output_path, str) or not output_path.strip():
            raise ValueError(f"invalid storage path for {pipeline}")
        path = output_path.strip()
        ref = _storage_ref_from_output_path(path)
        if path.startswith(("bronze/", "silver/", "gold/")):
            path = f"data/output/{path}"
        target = self.node(f"artifact:{ref}", "Storage", ref, path)
        self.edge(pipeline, relation, target)


def _module_name(path: PurePosixPath) -> str:
    parts = path.with_suffix("").parts
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _importable_names(by_name: dict[str, PurePosixPath]) -> frozenset[str]:
    # A namespace package participates in import resolution even without __init__.py.
    packages = set(by_name)
    for name in by_name:
        parent = name.rpartition(".")[0]
        while parent and parent not in packages:
            packages.add(parent)
            parent = parent.rpartition(".")[0]
    return frozenset(packages)


def _add_imports(graph: _Graph, sources: dict[PurePosixPath, bytes]) -> None:
    modules = {
        path: _module_name(path) for path in sources if path.suffix in (".py", ".pyi")
    }
    # Implementation and stub can share a module; callers resolve to the implementation.
    by_name = {name: path for path, name in sorted(modules.items(), reverse=True)}
    existing = _importable_names(by_name)
    prefixes = frozenset(name.split(".", 1)[0] for name in existing)
    for name, primary in by_name.items():
        graph.node(f"mod:{name}", "Module", name, primary.as_posix())
    for path, name in modules.items():
        file = graph.node(f"file:{path}", "File", path.name, str(path))
        imports = _collect_module_edges(
            ast.parse(sources[path], filename=str(path)),
            source=name,
            file=str(path),
            is_package=path.stem == "__init__",
            is_stub=path.suffix == ".pyi",
            existing=existing,
            prefixes=prefixes,
        )
        for edge in imports:
            if edge.resolution != RESOLUTION_RESOLVED:
                continue
            target = by_name.get(edge.target)
            if target is None:
                graph.node(f"mod:{edge.target}", "Module", edge.target)
            else:
                graph.edge(file, "references_file", f"file:{target}")
            graph.edge(f"mod:{name}", "references", f"mod:{edge.target}")


def _entity_relations(
    graph: _Graph,
    path: PurePosixPath,
    payload: dict[str, Any],
    base: dict[str, Any],
) -> str:
    provider, entity, name, _ = _entity_pipeline_identity(Path(path), payload)
    key = f"pipeline:{name}"
    # A composite's entity contract describes the pipeline already created by its merge config.
    if provider == "composite" and key in graph.nodes:
        return key
    graph.node(key, "Pipeline", name, str(path), provider=provider, entity=entity)
    sink = _entity_pipeline_sink_config(payload)
    for layer in ("bronze", "silver", "gold"):
        effective = _merge_storage_layer_config(base, sink, layer)
        if not _skip_entity_storage_layer(layer, effective):
            graph.storage(
                key, "writes_to", effective.get("path", f"{layer}/{provider}/{entity}")
            )
    return key


def _composite_relations(graph: _Graph, key: str, spec: dict[str, Any]) -> None:
    output = spec.get("merge", {}).get("output", {})
    for layer in ("silver", "gold"):
        if path := output.get(layer):
            graph.storage(key, "writes_to", path)
    for member in [
        spec.get("seed"),
        *spec.get("dependencies", []),
        *spec.get("enrichers", []),
    ]:
        if not isinstance(member, dict):
            continue
        pipeline = f"pipeline:{member.get('pipeline')}"
        if pipeline in graph.nodes:
            graph.edge(key, "orchestrates", pipeline)
        if table := member.get("silver_table"):
            graph.storage(key, "reads_from", table)


def _add_pipelines(graph: _Graph, sources: dict[PurePosixPath, bytes]) -> None:
    configs = {}
    for path, content in sources.items():
        if path.suffix == ".yaml":
            payload = yaml.safe_load(content)
            if not isinstance(payload, dict):
                raise ValueError(f"expected configuration mapping at {path}")
            configs[path] = payload
    base = configs.pop(PurePosixPath(_CONFIG_ROOTS[0]), {}).get("sink", {})
    composites = {}
    # Sorted config paths register composite nodes before their entity contracts.
    for path, payload in sorted(configs.items()):
        if path.parts[1] == "composites":
            spec = payload.get("composite")
            if not isinstance(spec, dict):
                raise ValueError(f"expected composite mapping at {path}")
            name = _composite_pipeline_name(Path(path), spec)
            key = graph.node(f"pipeline:{name}", "CompositePipeline", name, str(path))
            composites[key] = spec
        else:
            key = _entity_relations(graph, path, payload, base)
        graph.edge(
            key,
            "configured_by",
            graph.node(f"config:{path}", "Config", path.name, str(path)),
        )
    for key, spec in composites.items():
        _composite_relations(graph, key, spec)


def build_expanded_graph(root: Path) -> dict[str, Any]:
    """Build the importer-compatible snapshot of the current commit, ignoring working edits."""
    root = root.resolve()
    if (
        Path(_git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
        != root
    ):
        raise ValueError("snapshot root must be the Git worktree root")
    commit, tree, timestamp = (
        _git(root, "show", "-s", "--format=%H%n%T%n%cI", "HEAD").decode().splitlines()
    )
    sources = _committed_sources(root, commit)
    graph = _Graph()
    _add_imports(graph, sources)
    _add_pipelines(graph, sources)
    if not graph.nodes:
        raise ValueError("no supported project sources at target revision")
    return {
        "meta": {
            "generator_version": 1,
            "git_head_sha": commit,
            "git_tree_sha": tree,
            "generated_at": timestamp,
            "source_roots": [*_SOURCE_ROOTS, *_CONFIG_ROOTS],
        },
        "nodes": graph.nodes,
        "edges": graph.edges,
    }


def _previous_snapshot_digest(output: Path) -> str:
    try:
        data = output.read_bytes()
    except FileNotFoundError:
        return content_digest(b"")
    payload = json.loads(data)
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if not (
        isinstance(meta, dict)
        and meta.get("generator_version") == 1
        and meta.get("source_roots") == [*_SOURCE_ROOTS, *_CONFIG_ROOTS]
        and isinstance(meta.get("git_head_sha"), str)
        and isinstance(meta.get("git_tree_sha"), str)
        and isinstance(payload.get("nodes"), dict)
        and isinstance(payload.get("edges"), dict)
    ):
        raise ValueError("existing output is not a generated expanded graph snapshot")
    return content_digest(data)


def main(argv: list[str] | None = None) -> int:
    """Generate a snapshot atomically or verify its content and revision."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--output", type=Path, help="Snapshot JSON under the repository."
    )
    parser.add_argument(
        "--check", action="store_true", help="Verify an existing snapshot."
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        output = canonicalize_memory_path(
            root / args.output if args.output else default_expanded_graph_path(root),
            root=root,
        )
        relative = output.relative_to(root)
        protected = any(
            part.casefold() == ".git" or part.casefold().startswith(".env")
            for part in relative.parts
        )
        if output.suffix != ".json" or protected:
            raise ValueError("snapshot output requires a JSON artifact path")
        if _git(
            root,
            "ls-files",
            "--with-tree=HEAD",
            "-z",
            "--",
            f":(literal){relative.as_posix()}",
        ):
            raise ValueError("snapshot output must be an untracked generated artifact")
        previous_digest = None if args.check else _previous_snapshot_digest(output)
        snapshot = build_expanded_graph(root)
        if (
            _git(root, "rev-parse", "HEAD").decode().strip()
            != snapshot["meta"]["git_head_sha"]
        ):
            raise ValueError("target revision changed during snapshot generation")
        if args.check:
            if not output.is_file() or json.loads(output.read_bytes()) != snapshot:
                raise ValueError("snapshot missing or differs from committed sources")
        else:
            atomic_write_json(output, snapshot, expected_digest=previous_digest)
        print(
            f"Verified source {snapshot['meta']['git_head_sha']}: {len(snapshot['edges'])} edges"
        )
    except (
        ValueError,
        OSError,
        SyntaxError,
        subprocess.CalledProcessError,
        yaml.YAMLError,
        StorageConflictError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
