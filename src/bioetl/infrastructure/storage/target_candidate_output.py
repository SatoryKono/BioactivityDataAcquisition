"""Contain candidate evidence outputs away from preserved resources."""

from __future__ import annotations

from pathlib import Path

from deltalake import DeltaTable

from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _tree_hashes,
)
from iuphar_target_class.stage0.io import sha256_file


def _input_facts(paths: dict[str, Path]) -> dict[str, object]:
    """Capture Delta identities, versions, file hashes, and config digest."""
    facts: dict[str, object] = {}
    names = ["silver", "gold", "assay"]
    if "composite_silver" in paths:
        names.extend(("composite_silver", "composite_gold"))
    for name in names:
        table = DeltaTable(str(paths[name]))
        _assert_local_files(table, paths[name])
        facts[name] = {
            "uri": paths[name].as_uri(),
            "version": table.version(),
            "table_id": table.metadata().id,
            "files": _tree_hashes(paths[name]),
        }
    facts["config"] = {
        "uri": paths["config"].as_uri(),
        "sha256": sha256_file(paths["config"]),
    }
    return facts


def _assert_local_files(table: DeltaTable, root: Path) -> None:
    """Reject external or linked Delta data files before resolving paths."""
    from bioetl.infrastructure.storage.delta.table_ops import resolve_parquet_file_uri

    for uri in table.file_uris():
        path = Path(resolve_parquet_file_uri(uri))
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("target bundle has external Delta data-file references")
        for part in (path, *path.parents):
            if part.is_symlink() or part.is_junction():
                raise ValueError("target bundle refuses linked Delta data-file paths")


def _safe_output(path: Path, paths: TargetMigrationPaths, *, directory: bool) -> None:
    """Validate output containment, disjointness, and occurrence freshness."""
    resolved = path.resolve()
    if (
        path.name == ".env"
        or path.name.startswith(".env.")
        or path.name.endswith(".env")
    ):
        raise ValueError("candidate outputs cannot be environment files")
    if (
        not resolved.is_relative_to(paths.workspace.resolve())
        or resolved == paths.workspace.resolve()
    ):
        raise ValueError("candidate output escapes the approved workspace")
    _assert_output_disjoint(resolved, paths)
    if path.exists() and (not directory or any(path.iterdir())):
        raise ValueError("candidate output occurrence already exists")
    _assert_no_path_links(path)


def _assert_output_disjoint(resolved: Path, paths: TargetMigrationPaths) -> None:
    """Reject output paths that overlap preserved or candidate resources."""
    for original in (
        paths.silver,
        paths.gold,
        paths.assay,
        paths.config,
        paths.backup,
        paths.candidate_silver,
        paths.candidate_gold,
        paths.candidate_config,
        paths.composite_silver,
        paths.composite_gold,
        paths.candidate_composite_silver,
        paths.candidate_composite_gold,
    ):
        if original is None:
            continue
        source = original.resolve()
        if (
            resolved == source
            or resolved.is_relative_to(source)
            or source.is_relative_to(resolved)
        ):
            raise ValueError("candidate evidence output overlaps a preserved resource")


def _assert_no_path_links(path: Path) -> None:
    """Reject symlink and junction ancestors before creating output."""
    for parent in (path, *path.parents):
        if parent.is_symlink() or parent.is_junction():
            raise ValueError("candidate output refuses symlink/junction paths")
