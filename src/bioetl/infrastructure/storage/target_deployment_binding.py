"""Immutable deployment facts supplied by the real composition/config loader."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from iuphar_target_class.stage0.io import sha256_file

_SEAL_BINDING_FIELDS = (
    "sealed_profile_path",
    "sealed_profile_sha256",
    "sealed_acceptance_sha256",
    "sealed_meta_sha256",
    "sealed_scope_id",
    "sealed_biological_accuracy_accepted",
    "sealed_live_admitted",
)
_COMPOSITE_BINDING_FIELDS = (
    "composite_silver_path",
    "composite_gold_path",
    "composite_config_path",
    "composite_config_sha256",
    "candidate_composite_config_sha256",
)
_INVALID_REHEARSAL_DEPENDENCY = "invalid rehearsal dependency path"
_ERR_MIXED_ROLE = "unsupported or mixed target deployment binding role"
_ERR_COMPOSITE_CONFIGS = "composite binding requires both isolated configurations"
_ERR_COMPOSITE_OVERLAP = "composite configuration overlaps a migration resource"
_ERR_UNEXPECTED_COMPOSITE = "deployment binding contains unexpected composite paths"
_ERR_BINDING_MISMATCH = (
    "deployment binding differs from the actual migration paths/bytes"
)
_COMPOSITE_CONFIG_KEYS = ("composite_config", "candidate_composite_config")


@dataclass(frozen=True, slots=True)
class TargetDeploymentBinding:
    """Bind maintenance paths to the configuration actually loaded after cutover."""

    config_path: str
    original_config_sha256: str
    deployment_config_sha256: str
    silver_path: str
    gold_path: str
    profile_sha256: str
    settings_sha256: str
    role: str = "deployment"
    rehearsal_root: str = ""
    approved_workspace: str = ""
    qualification: str = ""
    sealed_profile_path: str = ""
    sealed_profile_sha256: str = ""
    sealed_acceptance_sha256: str = ""
    sealed_meta_sha256: str = ""
    sealed_scope_id: str = ""
    sealed_biological_accuracy_accepted: str = ""
    sealed_live_admitted: str = ""
    composite_silver_path: str = ""
    composite_gold_path: str = ""
    composite_config_path: str = ""
    composite_config_sha256: str = ""
    candidate_composite_config_sha256: str = ""

    def document(self) -> dict[str, str]:
        document = asdict(self)
        if not self.qualification:
            document.pop("qualification")
        for key in (*_SEAL_BINDING_FIELDS, *_COMPOSITE_BINDING_FIELDS):
            if not document.get(key):
                document.pop(key, None)
        if self.role == "deployment" and not (
            self.rehearsal_root or self.approved_workspace
        ):
            # Preserve historical production journal/plan identities.
            for key in ("role", "rehearsal_root", "approved_workspace"):
                document.pop(key)
        return document


def is_synthetic_rehearsal(binding: TargetDeploymentBinding | None) -> bool:
    """Identify the isolated, explicitly non-admitted qualification mode."""
    return (
        binding is not None
        and binding.role == "rehearsal"
        and binding.qualification == "synthetic"
    )


def sealed_profile_fields(binding: TargetDeploymentBinding) -> dict[str, str]:
    """Return the EX-013 seal pins carried by a synthetic rehearsal binding."""
    return {key: getattr(binding, key) for key in _SEAL_BINDING_FIELDS}


def validate_rehearsal_paths(
    paths: dict[str, Path], *, workspace: Path, rehearsal_root: Path
) -> Path:
    """Fence every mutable resource inside one unredirected local occurrence."""
    _unredirected_absolute(workspace)
    _unredirected_absolute(rehearsal_root)
    workspace = workspace.resolve(strict=True)
    root = rehearsal_root.resolve(strict=True)
    local = workspace / "reports" / "local"
    if root == local or not root.is_relative_to(local):
        raise ValueError("rehearsal root must be a dedicated reports/local occurrence")
    if any(
        path.resolve() == root or not path.resolve().is_relative_to(root)
        for path in paths.values()
    ):
        raise ValueError("all rehearsal resources must stay inside the rehearsal root")
    return root


def _unredirected_absolute(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("rehearsal needs explicit absolute workspace/root paths")
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise ValueError("rehearsal refuses symlink/junction paths")


def _require_disjoint_paths(paths: dict[str, Path]) -> None:
    overlaps = (
        path == other or path.is_relative_to(other)
        for name, path in paths.items()
        for key, other in paths.items()
        if key != name
    )
    if any(overlaps):
        raise ValueError("migration paths must be disjoint")


def migration_lock_root(
    paths: dict[str, Path],
    *,
    workspace: Path,
    binding: TargetDeploymentBinding | None,
) -> Path:
    """Choose the lock scope from caller-supplied facts, not the journal."""
    workspace = workspace.resolve(strict=True)
    local = workspace / "reports" / "local"
    is_isolated = all(
        paths[name].is_relative_to(local) for name in ("silver", "gold", "config")
    )
    if binding is None or binding.role != "rehearsal":
        if is_isolated:
            raise ValueError("isolated migration requires a rehearsal binding")
        return workspace
    if Path(binding.approved_workspace) != workspace:
        raise ValueError("rehearsal workspace differs from the binding")
    if is_synthetic_rehearsal(binding) and os.name == "nt":
        raise ValueError("secure V33 rehearsal renames are not available on Windows")
    validate_rehearsal_paths(
        paths, workspace=workspace, rehearsal_root=Path(binding.rehearsal_root)
    )
    # Different (including nested) occurrence roots can name the same physical
    # resources. Use one stable lock for every rehearsal in this workspace.
    return local


def _reject_relative_escape(relative: str) -> Path:
    """Reject absolute, empty, or parent-traversal dependency strings before join."""
    if not relative or relative.strip() != relative:
        raise ValueError(_INVALID_REHEARSAL_DEPENDENCY)
    part = Path(relative)
    if part.is_absolute() or not relative or ".." in part.parts:
        raise ValueError(_INVALID_REHEARSAL_DEPENDENCY)
    return part


def _lexical_under_root(relative: Path, *, approved: Path, root: Path) -> Path:
    """Join under the approved workspace and require lexical containment in root."""
    lexical = approved.joinpath(*relative.parts)
    if lexical == root or not lexical.is_relative_to(root):
        raise ValueError("rehearsal dependency escapes the rehearsal root")
    # Rebuild from the trusted root so later probes do not carry a tainted Path.
    return root.joinpath(*lexical.relative_to(root).parts)


def _probe_confined_dependency(path: Path, *, root: Path) -> None:
    """Run symlink/resolve probes only after lexical confinement; unify errors."""
    try:
        _unredirected_absolute(path)
        resolved = path.resolve()
    except OSError as exc:
        raise ValueError(_INVALID_REHEARSAL_DEPENDENCY) from exc
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError("rehearsal dependency escapes the rehearsal root")


def _require_supported_qualification(role: str, qualification: str) -> None:
    if qualification not in {"", "synthetic"} or (
        qualification and role != "rehearsal"
    ):
        raise ValueError("synthetic qualification is restricted to rehearsal")


def _require_deployment_or_rehearsal_role(
    role: str, *, rehearsal_root: str, approved_workspace: str
) -> None:
    if role == "rehearsal":
        return
    if role != "deployment" or rehearsal_root or approved_workspace:
        raise ValueError(_ERR_MIXED_ROLE)


def _validate_synthetic_seal(binding: TargetDeploymentBinding) -> None:
    seal_values = sealed_profile_fields(binding)
    has_seal = any(seal_values.values())
    if binding.qualification == "synthetic":
        if not all(seal_values.values()):
            raise ValueError("synthetic rehearsal requires the EX-013 seal pins")
        if (
            binding.sealed_biological_accuracy_accepted != "false"
            or binding.sealed_live_admitted != "false"
        ):
            raise ValueError(
                "synthetic rehearsal seal must remain biologically unadmitted"
            )
        return
    if has_seal:
        raise ValueError("EX-013 seal pins are restricted to synthetic rehearsal")


def validate_rehearsal_dependencies(
    paths: dict[str, Path],
    dependencies: Mapping[str, str],
    *,
    workspace: Path,
    binding: Mapping[str, str],
) -> None:
    """Keep files that rollback may restore within the isolated occurrence."""
    role = binding.get("role", "deployment")
    qualification = binding.get("qualification", "")
    _require_supported_qualification(role, qualification)
    _require_deployment_or_rehearsal_role(
        role,
        rehearsal_root=binding.get("rehearsal_root", ""),
        approved_workspace=binding.get("approved_workspace", ""),
    )
    if role != "rehearsal":
        return
    approved = Path(binding.get("approved_workspace", ""))
    try:
        if approved != workspace.resolve(strict=True):
            raise ValueError("rehearsal dependency workspace differs from the binding")
        root = validate_rehearsal_paths(
            paths,
            workspace=approved,
            rehearsal_root=Path(binding.get("rehearsal_root", "")),
        )
    except OSError as exc:
        raise ValueError(_INVALID_REHEARSAL_DEPENDENCY) from exc
    for relative in dependencies:
        part = _reject_relative_escape(relative)
        confined = _lexical_under_root(part, approved=approved, root=root)
        _probe_confined_dependency(confined, root=root)


def _validate_binding_role(
    paths: dict[str, Path], binding: TargetDeploymentBinding
) -> None:
    _require_supported_qualification(binding.role, binding.qualification)
    _validate_synthetic_seal(binding)
    _require_deployment_or_rehearsal_role(
        binding.role,
        rehearsal_root=binding.rehearsal_root,
        approved_workspace=binding.approved_workspace,
    )
    if binding.role == "rehearsal":
        validate_rehearsal_paths(
            paths,
            workspace=Path(binding.approved_workspace),
            rehearsal_root=Path(binding.rehearsal_root),
        )


def _config_overlaps_other_paths(
    config_path: Path, paths: dict[str, Path], name: str
) -> bool:
    return any(
        config_path == other.resolve()
        or config_path.is_relative_to(other.resolve())
        or other.resolve().is_relative_to(config_path)
        for key, other in paths.items()
        if key != name
    )


def _composite_binding_expectations(
    paths: dict[str, Path], binding: TargetDeploymentBinding
) -> dict[str, str]:
    if binding.role != "rehearsal" or not set(_COMPOSITE_CONFIG_KEYS).issubset(paths):
        raise ValueError(_ERR_COMPOSITE_CONFIGS)
    for name in _COMPOSITE_CONFIG_KEYS:
        config_path = paths[name]
        _unredirected_absolute(config_path)
        resolved = config_path.resolve()
        if _config_overlaps_other_paths(resolved, paths, name):
            raise ValueError(_ERR_COMPOSITE_OVERLAP)
    return {
        "composite_silver_path": str(paths["composite_silver"].resolve()),
        "composite_gold_path": str(paths["composite_gold"].resolve()),
        "composite_config_path": str(paths["composite_config"].resolve()),
        "composite_config_sha256": sha256_file(paths["composite_config"]),
        "candidate_composite_config_sha256": sha256_file(
            paths["candidate_composite_config"]
        ),
    }


def _reject_unexpected_composite_binding(binding: TargetDeploymentBinding) -> None:
    if any(getattr(binding, key) for key in _COMPOSITE_BINDING_FIELDS):
        raise ValueError(_ERR_UNEXPECTED_COMPOSITE)


def validate_deployment_binding(
    paths: dict[str, Path], binding: TargetDeploymentBinding | None
) -> None:
    """Fail before writes if the caller has not resolved the real deployment."""
    if binding is None:
        raise ValueError("target migration requires a resolved deployment binding")
    _validate_binding_role(paths, binding)
    expected = {
        "config_path": str(paths["config"].resolve()),
        "silver_path": str(paths["silver"].resolve()),
        "gold_path": str(paths["gold"].resolve()),
        "original_config_sha256": sha256_file(paths["config"]),
        "deployment_config_sha256": sha256_file(paths["candidate_config"]),
    }
    if "composite_config" in paths:
        expected.update(_composite_binding_expectations(paths, binding))
    else:
        _reject_unexpected_composite_binding(binding)
    if any(getattr(binding, key) != value for key, value in expected.items()):
        raise ValueError(_ERR_BINDING_MISMATCH)


__all__ = [
    "TargetDeploymentBinding",
    "is_synthetic_rehearsal",
    "migration_lock_root",
    "sealed_profile_fields",
    "validate_deployment_binding",
    "validate_rehearsal_dependencies",
    "validate_rehearsal_paths",
]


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
