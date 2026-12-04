"""Immutable deployment facts supplied by the real composition/config loader."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from iuphar_target_class.stage0.io import sha256_file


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
    composite_silver_path: str = ""
    composite_gold_path: str = ""
    composite_config_path: str = ""
    composite_config_sha256: str = ""
    candidate_composite_config_sha256: str = ""

    def document(self) -> dict[str, str]:
        document = asdict(self)
        for key in (
            "composite_silver_path",
            "composite_gold_path",
            "composite_config_path",
            "composite_config_sha256",
            "candidate_composite_config_sha256",
        ):
            if not document[key]:
                document.pop(key)
        if self.role == "deployment" and not (
            self.rehearsal_root or self.approved_workspace
        ):
            # Preserve historical production journal/plan identities.
            for key in ("role", "rehearsal_root", "approved_workspace"):
                document.pop(key)
        return document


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


_ERR_MIXED_ROLE = "unsupported or mixed target deployment binding role"
_ERR_COMPOSITE_CONFIGS = "composite binding requires both isolated configurations"
_ERR_COMPOSITE_OVERLAP = "composite configuration overlaps a migration resource"
_ERR_UNEXPECTED_COMPOSITE = "deployment binding contains unexpected composite paths"
_ERR_BINDING_MISMATCH = (
    "deployment binding differs from the actual migration paths/bytes"
)
_COMPOSITE_CONFIG_KEYS = ("composite_config", "candidate_composite_config")


def _validate_binding_role(
    paths: dict[str, Path], binding: TargetDeploymentBinding
) -> None:
    if binding.role == "rehearsal":
        validate_rehearsal_paths(
            paths,
            workspace=Path(binding.approved_workspace),
            rehearsal_root=Path(binding.rehearsal_root),
        )
        return
    if (
        binding.role != "deployment"
        or binding.rehearsal_root
        or binding.approved_workspace
    ):
        raise ValueError(_ERR_MIXED_ROLE)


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
    if any(
        (
            binding.composite_silver_path,
            binding.composite_gold_path,
            binding.composite_config_path,
            binding.composite_config_sha256,
            binding.candidate_composite_config_sha256,
        )
    ):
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
    if "composite_silver" in paths:
        expected.update(_composite_binding_expectations(paths, binding))
    else:
        _reject_unexpected_composite_binding(binding)
    if any(getattr(binding, key) != value for key, value in expected.items()):
        raise ValueError(_ERR_BINDING_MISMATCH)


__all__ = [
    "TargetDeploymentBinding",
    "validate_deployment_binding",
    "validate_rehearsal_paths",
]
