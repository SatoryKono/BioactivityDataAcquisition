"""Publish or verify a synthetic V33 rehearsal receipt from an independent binding."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import fields
from pathlib import Path

from bioetl.composition.bootstrap.cli.metrics import (
    _protect_active_resources,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _reject_environment,
    _reject_links,
)
from bioetl.infrastructure.storage.target_migration_rehearsal_receipt import (
    build_v33_rehearsal_receipt,
    verify_v33_rehearsal_receipt,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from scripts.engineering.common.repo_paths import confined_io_path

_REPO = Path(__file__).resolve().parents[2]
_PATH_FIELDS = {field.name for field in fields(TargetMigrationPaths)}
_DEPLOYMENT_PATH_FIELDS = (
    "config_path",
    "silver_path",
    "gold_path",
    "rehearsal_root",
    "approved_workspace",
)


def code_digest(repo: Path = _REPO) -> str:
    """Bind Python sources, test procedures, ops entry points and the lock."""
    files = sorted(
        [
            *repo.joinpath("src").rglob("*.py"),
            *repo.joinpath("tests").rglob("*.py"),
            *repo.joinpath("scripts/ops").rglob("*.py"),
        ]
        + [repo / "pyproject.toml", repo / "uv.lock"]
    )
    digest = hashlib.sha256()
    for path in files:
        _reject_links(path)
        name = path.relative_to(repo).as_posix().encode()
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _assert_explicit_path(path: Path, *, label: str) -> Path:
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{label} must be an explicit absolute path")
    _reject_environment(path)
    _reject_links(path)
    return path


def _assert_workspace_path(
    path: Path, workspace: Path, *, label: str, must_exist: bool = False
) -> Path:
    _assert_explicit_path(path, label=label)
    resolved = path.resolve(strict=must_exist)
    root = workspace.resolve(strict=True)
    if resolved != root and not resolved.is_relative_to(root):
        raise ValueError(f"{label} escapes the approved workspace")
    return confined_io_path(resolved, root=root)


def _spec_workspace(values: dict[str, object], path: Path) -> Path:
    workspace_value = values.get("workspace")
    if not isinstance(workspace_value, str) or not workspace_value:
        raise ValueError("receipt path workspace must be a nonempty string")
    workspace = _assert_workspace_path(
        Path(workspace_value),
        Path(workspace_value),
        label="receipt path workspace",
        must_exist=True,
    )
    _assert_workspace_path(path, workspace, label="receipt spec", must_exist=True)
    return workspace


def _spec_path(
    values: dict[str, object], workspace: Path, name: str
) -> Path:
    value = values.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"receipt path {name} must be a nonempty string")
    return _assert_workspace_path(Path(value), workspace, label=f"receipt path {name}")


def _spec_paths(
    values: dict[str, object], workspace: Path
) -> TargetMigrationPaths:
    def optional(name: str) -> Path | None:
        return None if values.get(name) is None else _spec_path(values, workspace, name)

    return TargetMigrationPaths(
        workspace=workspace,
        silver=_spec_path(values, workspace, "silver"),
        gold=_spec_path(values, workspace, "gold"),
        assay=_spec_path(values, workspace, "assay"),
        config=_spec_path(values, workspace, "config"),
        candidate_silver=_spec_path(values, workspace, "candidate_silver"),
        candidate_gold=_spec_path(values, workspace, "candidate_gold"),
        candidate_config=_spec_path(values, workspace, "candidate_config"),
        backup=_spec_path(values, workspace, "backup"),
        composite_silver=optional("composite_silver"),
        composite_gold=optional("composite_gold"),
        candidate_composite_silver=optional("candidate_composite_silver"),
        candidate_composite_gold=optional("candidate_composite_gold"),
    )


def _spec_deployment(
    deployment: object, workspace: Path
) -> TargetDeploymentBinding:
    if not isinstance(deployment, dict):
        raise ValueError("receipt deployment binding must be an object")
    for name in _DEPLOYMENT_PATH_FIELDS:
        value = deployment.get(name)
        if not isinstance(value, str) or not value:
            raise ValueError(f"receipt deployment {name} must be a nonempty string")
        _assert_workspace_path(
            Path(value), workspace, label=f"receipt deployment {name}"
        )
    return TargetDeploymentBinding(**deployment)


def _load_spec(path: Path) -> tuple[TargetMigrationPaths, TargetDeploymentBinding]:
    _assert_explicit_path(path, label="receipt spec")
    # Pre-workspace sanitizer for the CLI/LLM path; re-confined under workspace below.
    peek = confined_io_path(path, allow_external_absolute=True)
    document = json.loads(
        peek.read_bytes()
    )  # NOSONAR - confined_io_path
    if not isinstance(document, dict) or set(document) != {"paths", "deployment"}:
        raise ValueError(
            "receipt spec requires paths and an independent deployment binding"
        )
    values = document["paths"]
    if not isinstance(values, dict):
        raise ValueError("receipt paths must be an object")
    if set(values) - _PATH_FIELDS:
        raise ValueError("receipt paths contain unknown fields")
    workspace = _spec_workspace(values, path)
    return _spec_paths(values, workspace), _spec_deployment(
        document["deployment"], workspace
    )


def _receipt_path(
    output: Path, paths: TargetMigrationPaths, binding: TargetDeploymentBinding
) -> Path:
    if paths.workspace.resolve(strict=True) != _REPO.resolve(strict=True):
        raise ValueError("receipt workspace differs from the active checkout")
    output = _assert_workspace_path(output, paths.workspace, label="receipt path")
    checked = paths.checked(allow_composite=True)
    root = validate_rehearsal_paths(
        {"receipt": output},
        workspace=paths.workspace,
        rehearsal_root=Path(binding.rehearsal_root),
    )
    active_configs = resolve_configs_root().resolve()
    if active_configs.parent != paths.workspace.resolve():
        raise ValueError("receipt workspace differs from the active config root")
    _protect_active_resources(
        {"rehearsal_root": root, "receipt": output}, active_configs
    )
    resolved = output.resolve()
    if any(
        resolved == path
        or resolved.is_relative_to(path)
        or path.is_relative_to(resolved)
        for path in checked.values()
    ):
        raise ValueError("receipt must not overlap a migration resource")
    if resolved == root:
        raise ValueError("receipt must be a file within the rehearsal occurrence")
    return resolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("write", "verify"))
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    _assert_explicit_path(args.spec, label="receipt spec")
    _assert_explicit_path(args.receipt, label="receipt path")
    # Visible S8707 sanitizer before any filesystem sink; workspace re-confines below.
    spec = confined_io_path(args.spec, allow_external_absolute=True)
    receipt_arg = confined_io_path(args.receipt, allow_external_absolute=True)
    paths, binding = _load_spec(spec)
    spec = confined_io_path(spec, root=paths.workspace)
    receipt_arg = confined_io_path(receipt_arg, root=paths.workspace)
    output = _receipt_path(receipt_arg, paths, binding)
    code = code_digest()
    if args.action == "write":
        receipt = build_v33_rehearsal_receipt(
            paths, deployment=binding, code_sha256=code
        )
        if not publish_bytes_if_absent(
            output,
            canonical_json_bytes(receipt),
            trusted_base=Path(binding.rehearsal_root),
        ):
            raise ValueError("receipt already exists; refusing to overwrite evidence")
    else:
        receipt = json.loads(
            output.read_bytes()
        )  # NOSONAR - confined_io_path
        verify_v33_rehearsal_receipt(
            receipt, paths, deployment=binding, code_sha256=code
        )
    print(
        json.dumps(
            {
                "status": "verified" if args.action == "verify" else "written",
                "receipt": str(output),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
