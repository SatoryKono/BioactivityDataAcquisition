"""Path confinement and role checks for target deployment bindings."""

from __future__ import annotations

from pathlib import Path

import pytest

from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_dependencies,
    _validate_binding_role,
)

pytestmark = pytest.mark.unit


def _workspace(tmp_path: Path) -> tuple[Path, Path, dict[str, Path]]:
    workspace = tmp_path.resolve()
    root = workspace / "reports" / "local" / "occurrence"
    root.mkdir(parents=True)
    paths = {
        "silver": root / "silver",
        "gold": root / "gold",
        "config": root / "config.yaml",
        "candidate_config": root / "candidate.yaml",
    }
    for path in paths.values():
        if path.suffix:
            path.write_text("x", encoding="utf-8")
        else:
            path.mkdir()
    return workspace, root, paths


def _rehearsal_binding(workspace: Path, root: Path) -> dict[str, str]:
    return {
        "role": "rehearsal",
        "qualification": "synthetic",
        "approved_workspace": str(workspace),
        "rehearsal_root": str(root),
    }


def test_validate_rehearsal_dependencies_accepts_confined_relative(
    tmp_path: Path,
) -> None:
    workspace, root, paths = _workspace(tmp_path)
    dependency = root / "artifact.json"
    dependency.write_text("{}", encoding="utf-8")
    relative = dependency.relative_to(workspace).as_posix()
    validate_rehearsal_dependencies(
        paths,
        {relative: "a" * 64},
        workspace=workspace,
        binding=_rehearsal_binding(workspace, root),
    )


@pytest.mark.parametrize(
    "relative",
    [
        "",
        "/etc/passwd",
        "../escape.json",
        "nested/../../escape.json",
    ],
)
def test_validate_rehearsal_dependencies_rejects_string_escapes(
    tmp_path: Path, relative: str
) -> None:
    workspace, root, paths = _workspace(tmp_path)
    with pytest.raises(ValueError, match="invalid rehearsal dependency path|escapes"):
        validate_rehearsal_dependencies(
            paths,
            {relative: "a" * 64},
            workspace=workspace,
            binding=_rehearsal_binding(workspace, root),
        )


def test_validate_rehearsal_dependencies_rejects_lexical_escape(tmp_path: Path) -> None:
    workspace, root, paths = _workspace(tmp_path)
    outside = workspace / "reports" / "local" / "other" / "artifact.json"
    outside.parent.mkdir(parents=True)
    outside.write_text("{}", encoding="utf-8")
    # Relative path stays under the approved workspace but leaves the occurrence root.
    with pytest.raises(ValueError, match="escapes the rehearsal root"):
        validate_rehearsal_dependencies(
            paths,
            {"reports/local/other/artifact.json": "a" * 64},
            workspace=workspace,
            binding=_rehearsal_binding(workspace, root),
        )


def test_validate_binding_role_requires_unadmitted_synthetic_seal(
    tmp_path: Path,
) -> None:
    workspace, root, paths = _workspace(tmp_path)
    binding = TargetDeploymentBinding(
        config_path=str(paths["config"]),
        original_config_sha256="a" * 64,
        deployment_config_sha256="b" * 64,
        silver_path=str(paths["silver"]),
        gold_path=str(paths["gold"]),
        profile_sha256="c" * 64,
        settings_sha256="d" * 64,
        role="rehearsal",
        qualification="synthetic",
        rehearsal_root=str(root),
        approved_workspace=str(workspace),
        sealed_profile_path=str(root / "profile.json"),
        sealed_profile_sha256="e" * 64,
        sealed_acceptance_sha256="f" * 64,
        sealed_meta_sha256="1" * 64,
        sealed_scope_id="scope",
        sealed_biological_accuracy_accepted="true",
        sealed_live_admitted="false",
    )
    with pytest.raises(ValueError, match="biologically unadmitted"):
        _validate_binding_role(paths, binding)
