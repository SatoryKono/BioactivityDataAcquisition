"""Regression tests for generating and consuming the expanded graph."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from memory import query as memory_query
from memory.graph import build_expanded
from memory.graph.importers.expanded_json import (
    default_expanded_graph_path,
    iter_graph_semantic_relation_records,
    load_entity_relation_index,
    load_file_relation_index,
    load_module_relation_index,
    query_entity_relations,
    query_file_relations,
    query_module_relations,
    write_expanded_graph_relation_artifacts,
)

pytestmark = pytest.mark.unit


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Graph test",
            "-c",
            "user.email=graph@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def source_repo(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    pkg = root / "src/bioetl"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "dependency.py").write_text("VALUE = 1\n", encoding="utf-8")
    (pkg / "consumer.py").write_text(
        "from .dependency import VALUE\nimport json\n", encoding="utf-8"
    )
    config = root / "configs/entities/example/record.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(
        "provider: example\nentity: record\npipeline:\n  pipeline_name: example_records\n",
        encoding="utf-8",
    )
    _git(root, "init", "-q")
    _git(root, "add", "src", "configs")
    _git(root, "commit", "-qm", "Fixture source")
    return root


def test_committed_sources_produce_queryable_relations(source_repo: Path) -> None:
    args = ["--root", str(source_repo)]
    assert build_expanded.main(args) == 0
    path = default_expanded_graph_path(source_repo)
    original = path.read_bytes()
    metadata = json.loads(original)["meta"]
    assert metadata["git_head_sha"] == _git(source_repo, "rev-parse", "HEAD")
    assert metadata["git_tree_sha"] == _git(source_repo, "rev-parse", "HEAD^{tree}")

    # Local files must not become inputs to a snapshot attributed to a commit.
    (source_repo / "src/bioetl/local.py").write_text(
        "from .consumer import VALUE\n", encoding="utf-8"
    )
    (source_repo / "src/bioetl/consumer.py").write_text("import os\n", encoding="utf-8")
    assert build_expanded.main(args) == 0
    assert path.read_bytes() == original
    assert build_expanded.main([*args, "--check"]) == 0

    stage = source_repo / "indexes-stage"
    _, _, summary = write_expanded_graph_relation_artifacts(
        path, stage, repo_root=source_repo
    )
    assert summary["ok"]
    indexes = stage / "graph/indexes"
    files = query_file_relations(
        load_file_relation_index(indexes / "file_relations.json"),
        "src/bioetl/consumer.py",
        direction="outbound",
    )
    assert {r["target_path"] for r in files["outbound"]} == {"src/bioetl/dependency.py"}
    modules = query_module_relations(
        load_module_relation_index(indexes / "module_relations.json"),
        "bioetl.consumer",
        direction="outbound",
    )
    assert {r["target_name"] for r in modules["outbound"]} == {"bioetl.dependency"}
    entity_index = load_entity_relation_index(indexes / "entity_relations.json")
    entities = query_entity_relations(
        entity_index,
        "pipeline:example_records",
        direction="outbound",
        relation="defined_by",
    )
    assert {r["target_path"] for r in entities["outbound"]} == {
        "configs/entities/example/record.yaml"
    }
    artifact = query_entity_relations(
        entity_index, "artifact:silver/example/record", direction="inbound"
    )
    assert {(r["source_id"], r["relation"]) for r in artifact["inbound"]} == {
        ("pipeline:example_records", "writes_to"),
        ("pipeline:example_records", "emits_artifact"),
    }
    assert artifact["entity"]["path"] == "data/output/silver/example/record"


@pytest.mark.parametrize(
    ("kind", "query", "parameter", "selector"),
    [
        ("file", memory_query.query_file_refs, "source_path", "src/bioetl/consumer.py"),
        ("module", memory_query.query_module_refs, "module_name", "bioetl.consumer"),
        (
            "entity",
            memory_query.query_entity_refs,
            "entity",
            "pipeline:example_records",
        ),
    ],
)
def test_managed_queries_require_current_index_but_keep_archive_readable(
    source_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    query: Callable[..., dict[str, Any]],
    parameter: str,
    selector: str,
) -> None:
    assert build_expanded.main(["--root", str(source_repo)]) == 0
    snapshot = default_expanded_graph_path(source_repo)
    output = source_repo / "active"
    write_expanded_graph_relation_artifacts(snapshot, output, repo_root=source_repo)
    index = output / "graph" / "indexes" / f"{kind}_relations.json"
    saved_index = index.read_bytes()
    old_revision = _git(source_repo, "rev-parse", "HEAD")
    old_tree = _git(source_repo, "rev-parse", "HEAD^{tree}")
    metadata = json.loads(saved_index)
    assert metadata["git_head_sha"] == old_revision
    assert metadata["git_tree_sha"] == old_tree
    monkeypatch.setattr(memory_query, f"DEFAULT_{kind.upper()}_RELATION_INDEX", index)
    options = {
        parameter: selector,
        "index_path": index,
        "refresh_repo_root": source_repo,
    }
    assert query(**options)["count"] > 0

    archive = source_repo / "archive.json"
    archive.write_bytes(saved_index)
    _git(source_repo, "commit", "--allow-empty", "-qm", "Advance source")
    with pytest.raises(FileNotFoundError, match="Stale or unversioned"):
        query(**options)
    assert query(**{**options, "index_path": archive})["count"] > 0

    refreshed = query(
        **options,
        auto_refresh=True,
        refresh_output_root=source_repo / "refresh",
    )
    assert refreshed["count"] > 0
    refreshed_index = Path(refreshed["index_path"])
    assert json.loads(refreshed_index.read_bytes())["git_head_sha"] == _git(
        source_repo, "rev-parse", "HEAD"
    )
    assert index.read_bytes() == saved_index
    assert json.loads(snapshot.read_bytes())["meta"]["git_head_sha"] == old_revision


def test_managed_query_rejects_index_without_source_revision(
    source_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert build_expanded.main(["--root", str(source_repo)]) == 0
    output = source_repo / "active"
    write_expanded_graph_relation_artifacts(
        default_expanded_graph_path(source_repo), output
    )
    index = output / "graph/indexes/entity_relations.json"
    payload = json.loads(index.read_bytes())
    payload.pop("git_head_sha")
    index.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(memory_query, "DEFAULT_ENTITY_RELATION_INDEX", index)
    with pytest.raises(FileNotFoundError, match="Stale or unversioned"):
        memory_query.query_entity_refs(
            entity="pipeline:example_records",
            index_path=index,
            refresh_repo_root=source_repo,
        )


def test_namespace_package_resolves_to_concrete_child(source_repo: Path) -> None:
    modules = source_repo / "src/bioetl"
    package = modules / "namespace"
    package.mkdir()
    (package / "child.py").write_text("VALUE = 1\n", encoding="utf-8")
    (modules / "consumer.py").write_text(
        "from bioetl.namespace import child\n", encoding="utf-8"
    )
    _git(source_repo, "add", "src")
    _git(source_repo, "commit", "-qm", "Import a child from a namespace package")
    snapshot = build_expanded.build_expanded_graph(source_repo)
    assert (
        "mod:bioetl.consumer|references|mod:bioetl.namespace.child" in snapshot["edges"]
    )
    assert snapshot["nodes"]["mod:bioetl.namespace"]["source_path"] == ""
    assert {
        edge["target"]
        for edge in snapshot["edges"].values()
        if edge["source"] == "file:src/bioetl/consumer.py"
    } == {"file:src/bioetl/namespace/child.py"}


def test_check_detects_stale_or_modified_snapshot_without_changing_it(
    source_repo: Path,
) -> None:
    staged = source_repo / "stage/custom.json"
    args = ["--root", str(source_repo), "--output", str(staged)]
    assert build_expanded.main(args) == 0
    previous = staged.read_bytes()
    (source_repo / "src/bioetl/dependency.py").write_text(
        "VALUE = 2\n", encoding="utf-8"
    )
    _git(source_repo, "commit", "-qam", "Revise dependency")
    assert build_expanded.main([*args, "--check"]) != 0
    assert staged.read_bytes() == previous

    assert build_expanded.main(args) == 0
    payload = json.loads(staged.read_bytes())
    payload["edges"].clear()
    altered = json.dumps(payload).encode()
    staged.write_bytes(altered)
    assert build_expanded.main([*args, "--check"]) != 0
    assert staged.read_bytes() == altered


def test_invalid_python_preserves_previous_snapshot(source_repo: Path) -> None:
    args = ["--root", str(source_repo)]
    assert build_expanded.main(args) == 0
    path = default_expanded_graph_path(source_repo)
    previous = path.read_bytes()
    (source_repo / "src/bioetl/consumer.py").write_text("def :\n", encoding="utf-8")
    _git(source_repo, "commit", "-qam", "Invalid source")
    assert build_expanded.main(args) != 0
    assert path.read_bytes() == previous


def test_composite_and_entity_edges_follow_configured_storage(
    source_repo: Path,
) -> None:
    base = source_repo / "configs/base/pipeline.yaml"
    base.parent.mkdir()
    base.write_text(
        "sink:\n  bronze:\n    path: custom/exports/raw\n  gold:\n    enabled: false\n",
        encoding="utf-8",
    )
    composite = source_repo / "configs/composites/example.yaml"
    composite.parent.mkdir()
    composite.write_text(
        "composite:\n"
        "  name: example_join\n"
        "  seed:\n"
        "    pipeline: example_records\n"
        "    silver_table: data/output/silver/example/record\n"
        "  merge:\n"
        "    output:\n"
        "      gold: data/output/gold/composite/example\n",
        encoding="utf-8",
    )
    contract = source_repo / "configs/entities/composite/example.yaml"
    contract.parent.mkdir()
    contract.write_text(
        "provider: composite\nentity: example\npipeline:\n  pipeline_name: example_join\n",
        encoding="utf-8",
    )
    _git(source_repo, "add", "configs")
    _git(source_repo, "commit", "-qm", "Add composite and base sink")
    graph = build_expanded.build_expanded_graph(source_repo)
    records = iter_graph_semantic_relation_records(graph, source_snapshot="fixture")
    edges = {
        (row["source_name"], row["relation"], row["target_name"]) for row in records
    }
    assert {
        row["target_path"]
        for row in records
        if row["source_name"] == "example_join" and row["relation"] == "defined_by"
    } == {"configs/composites/example.yaml", "configs/entities/composite/example.yaml"}
    assert ("example_join", "orchestrates", "example_records") in edges
    assert ("example_join", "reads_from", "silver/example/record") in edges
    assert ("example_join", "writes_to", "gold/composite/example") in edges
    assert ("example_join", "writes_to", "bronze/composite/example") not in edges
    assert ("example_records", "writes_to", "silver/example/record") in edges
    assert ("example_records", "writes_to", "custom/exports/raw") in edges
    assert ("example_records", "writes_to", "gold/example/record") not in edges


@pytest.mark.parametrize("original", [b'{"entries": []}', b"", b"{"])
def test_unrelated_output_is_preserved(source_repo: Path, original: bytes) -> None:
    output = source_repo / "local.json"
    output.write_bytes(original)
    args = ["--root", str(source_repo), "--output", str(output)]
    assert build_expanded.main(args) == 1
    assert output.read_bytes() == original


def test_staged_removal_still_protects_committed_output(source_repo: Path) -> None:
    output = source_repo / "graph.json"
    args = ["--root", str(source_repo), "--output", str(output)]
    assert build_expanded.main(args) == 0
    previous = output.read_bytes()
    _git(source_repo, "add", "graph.json")
    _git(source_repo, "commit", "-qm", "Track snapshot")
    _git(source_repo, "rm", "--cached", "graph.json")
    assert build_expanded.main(args) == 1
    assert output.read_bytes() == previous
