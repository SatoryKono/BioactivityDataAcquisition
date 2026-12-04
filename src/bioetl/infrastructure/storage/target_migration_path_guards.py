"""Workspace path guards and migration resource naming."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TargetMigrationPaths:
    """Explicit approved workspace and disjoint physical table/config paths."""

    workspace: Path
    silver: Path
    gold: Path
    assay: Path
    config: Path
    candidate_silver: Path
    candidate_gold: Path
    candidate_config: Path
    backup: Path
    composite_silver: Path | None = None
    composite_gold: Path | None = None
    candidate_composite_silver: Path | None = None
    candidate_composite_gold: Path | None = None
    composite_config: Path | None = None
    candidate_composite_config: Path | None = None

    def checked(
        self, *, allow_composite: bool = False, isolated_rehearsal: bool = False
    ) -> dict[str, Path]:
        table_composite = {
            "composite_silver": self.composite_silver,
            "composite_gold": self.composite_gold,
            "candidate_composite_silver": self.candidate_composite_silver,
            "candidate_composite_gold": self.candidate_composite_gold,
        }
        config_composite = {
            "composite_config": self.composite_config,
            "candidate_composite_config": self.candidate_composite_config,
        }
        if isolated_rehearsal:
            _check_composite_paths(
                {**table_composite, **config_composite},
                isolated_rehearsal=True,
            )
            selected = {**table_composite, **config_composite}
        else:
            has_tables = _check_composite_selection(
                tuple(table_composite.values()), allow_composite
            )
            if any(path is not None for path in config_composite.values()):
                raise ValueError(
                    "composite configuration paths require isolated_rehearsal=True"
                )
            selected = table_composite if has_tables else {}
        root = self.workspace.resolve(strict=True)
        paths = {
            name: getattr(self, name).absolute()
            for name in (
                "silver",
                "gold",
                "assay",
                "config",
                "candidate_silver",
                "candidate_gold",
                "candidate_config",
                "backup",
            )
        }
        paths.update(
            {
                name: path.absolute()
                for name, path in selected.items()
                if path is not None
            }
        )
        for path in paths.values():
            _check_path(path, root)
        # Canonicalize only after inspecting the caller's path and ancestors.
        # Otherwise lexical '..' aliases can hide a backup nested in a table.
        paths = {name: path.resolve() for name, path in paths.items()}
        _assert_disjoint_paths(paths)
        return paths


def _check_composite_selection(
    composite: tuple[Path | None, ...], allow_composite: bool
) -> bool:
    has_composite = any(path is not None for path in composite)
    if has_composite:
        if any(path is None for path in composite):
            raise ValueError("composite migration requires all four composite paths")
        if not allow_composite:
            raise ValueError(
                "four-table promotion is disabled: composite Delta version, history, "
                "binding and maintenance authority validation are not integrated"
            )
    return has_composite


def _check_composite_paths(
    composite: dict[str, Path | None], *, isolated_rehearsal: bool
) -> None:
    if any(path is not None for path in composite.values()):
        if any(path is None for path in composite.values()):
            raise ValueError(
                "composite migration requires all four table paths and both configs"
            )
        if not isolated_rehearsal:
            raise ValueError(
                "four-table promotion is disabled: composite Delta version, history, "
                "binding and maintenance authority validation are not integrated"
            )
    elif isolated_rehearsal:
        raise ValueError(
            "isolated V33 rehearsal requires all four table paths and both configs"
        )


def _assert_disjoint_paths(paths: dict[str, Path]) -> None:
    for name, path in paths.items():
        if any(
            path == other or path.is_relative_to(other)
            for key, other in paths.items()
            if key != name
        ):
            raise ValueError("migration paths must be disjoint")


def _check_path(path: Path, root: Path) -> None:
    if path.resolve() == root or not path.resolve().is_relative_to(root):
        raise ValueError("migration path escapes the approved workspace")
    for part in (path, *path.parents):
        if part == root.parent:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError("migration refuses symlink/junction paths")
    if (
        path.name == ".env"
        or path.name.startswith(".env.")
        or path.name.endswith(".env")
    ):
        raise ValueError("environment files cannot enter a migration bundle")


def _migration_resource_names(paths: Mapping[str, Path]) -> tuple[str, ...]:
    """Keep config last while preserving the journal's exact table order."""
    composite = ("composite_silver", "composite_gold")
    if any(name in paths for name in composite):
        if not all(name in paths for name in composite):
            raise ValueError("migration requires both composite tables")
        return ("silver", "gold", *composite, "config")
    return ("silver", "gold", "config")
