"""Prepare, promote, roll back, or report classification acceptance.

The isolated Target 4.0.0 candidate pairs with Composite Target 2.0.0.
For --synthetic-rehearsal, the plan must be in one reports/local occurrence.
Alongside the usual paths, profiles and legacy_include_fields it contains:

* deployment: the independent TargetDeploymentBinding.document() obtained from
  bind_target_synthetic_v33_rehearsal before preparation, not from the journal;
* rehearsal_data_dir: the isolated data root used to resolve the binding again;
* rehearsal_evidence: all CompositeRehearsalEvidence fields: input_manifest,
  standalone_manifest, composite_manifest and each corresponding _sha256 pin,
  composite_attempt_id, classification_oracle and source_anchor_oracle.

All four composite paths must be present. Manifest paths may be absolute or
workspace-relative; mutable resources and dependencies must be in the occurrence.
Keep the original binding after promotion: rollback does not rebind the moved
config as if it were unchanged and does not require rehearsal_evidence. Promotion
and rollback require a recovery-aware trusted binder. This mode is not live
admission.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import date
from pathlib import Path

import yaml
from pydantic_settings import SettingsConfigDict
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_scope_release import (
        VerifiedRF113Scope,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_release import (
        VerifiedRF113Reserve,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
        OwnerAIReviewArtifacts,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
        OwnerReviewArtifacts,
    )
    from bioetl.domain.normalization.target_owner_qualification import (
        OwnerQualification,
    )

from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    build_composite_runtime_policy,
)
from bioetl.composition.bootstrap.cli.metrics import (
    bind_target_deployment,
    bind_target_rehearsal,
    bind_target_rehearsal_recovery,
    build_target_rehearsal_from_replay,
    _protect_active_resources,
)
from bioetl.infrastructure.storage import (
    target_synthetic_rehearsal_binding as target_synthetic_rehearsal_binding,
)
from bioetl.domain.config.target_classification import TARGET_GOLD_PAIRS
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.settings_api import Settings, get_settings
from bioetl.infrastructure.storage.target_candidates import (
    TargetCandidateBuildRequest,
    build_target_candidates,
    freeze_target_inputs,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_destinations,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    _tree_hashes,
    TargetMigrationJournal,
    TargetMigrationPaths,
    migration_status,
    prepare_target_migration,
    promote_target_migration,
    resolve_target_migration_transition,
    rollback_target_migration,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_dependencies,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import _local_path
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
    StandaloneRehearsalEvidence,
)
from scripts.engineering.common.repo_paths import confined_io_path
from scripts.ops.target_classification_contour import (
    REPO_ROOT,
    ContourEvidenceError,
    ContourMeasurementPaths,
    apply_measurements,
    evaluate_main_contour,
    inspect_repository,
    parse_evidence,
    write_contour_report,
)


_CANDIDATE_V4 = "reference/iuphar/candidate-v4"
_OWNER_DECISIONS = "owner-decisions-v1.jsonl"
_CANDIDATE_ADMISSION = "admission-v1.json"
_RESTORATION_ACTIONS = frozenset({"freeze-inputs", "prepare"})
_REHEARSAL_ACTIONS = frozenset(
    {
        "rehearsal-freeze-inputs",
        "rehearsal-build-candidates",
        "rehearsal-build-composite",
        "rehearsal-cycle",
        "rehearsal-recover",
    }
)
_REHEARSAL_TABLES = ("silver", "gold", "composite_silver", "composite_gold")
_JOURNAL_JSON = "journal.json"


class _RehearsalSettings(Settings):
    """Do not load the active dotenv into the isolated copy's settings."""

    model_config = SettingsConfigDict(env_file=None)


_SYNTHETIC_ACTIONS = frozenset({"prepare", "promote", "rollback"})
_COMPOSITE_PATHS = (
    "composite_silver",
    "composite_gold",
    "candidate_composite_silver",
    "candidate_composite_gold",
)
_SHA256_HEX = re.compile(r"[a-f0-9]{64}")
_ATTEMPT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
_BINDING_PATH_FIELDS = (
    "config_path",
    "silver_path",
    "gold_path",
    "rehearsal_root",
    "approved_workspace",
)
_BINDING_DIGEST_FIELDS = (
    "original_config_sha256",
    "deployment_config_sha256",
    "profile_sha256",
    "settings_sha256",
)
_EVIDENCE_KEYS = frozenset(
    {
        "input_manifest",
        "input_manifest_sha256",
        "standalone_manifest",
        "standalone_manifest_sha256",
        "composite_manifest",
        "composite_manifest_sha256",
        "composite_attempt_id",
        "classification_oracle",
        "source_anchor_oracle",
    }
)
_EVIDENCE_MANIFESTS = ("input_manifest", "standalone_manifest", "composite_manifest")


class _OptionalCandidateArgs(TypedDict, total=False):
    offline_candidate: tuple[Path, str]


def _load_plan(
    parser: argparse.ArgumentParser,
    plan: Path,
    *,
    action: str,
    synthetic_rehearsal: bool = False,
) -> tuple[Path, TargetMigrationPaths, dict[str, Any], str, str]:
    active_root = resolve_configs_root().resolve().parent
    document = json.loads(confined_io_path(plan, root=active_root).read_bytes())
    source_profile, destination_profile = _plan_profiles(
        parser,
        document,
        synthetic_rehearsal=synthetic_rehearsal,
        isolated_rehearsal=action in _REHEARSAL_ACTIONS
        and not (
            action == "rehearsal-recover"
            and document.get("destination_profile") == "V31"
        ),
    )
    if (
        action == "promote"
        and not synthetic_rehearsal
        and document.get("cutover_authority") != "RF-013"
    ):
        parser.error(
            "canonical table promotion is reserved for RF-013; "
            "plan has no cutover authority"
        )
    if synthetic_rehearsal and (
        not isinstance(document.get("paths"), dict)
        or any(
            not isinstance(document["paths"].get(name), str)
            or not document["paths"][name].strip()
            for name in _COMPOSITE_PATHS
        )
    ):
        parser.error("synthetic rehearsal requires all four composite paths")
    paths = TargetMigrationPaths(
        **{key: Path(value) for key, value in document["paths"].items()}
    )
    if paths.workspace.resolve() != active_root:
        parser.error("plan workspace must be the active repository/configs root")
    return active_root, paths, document, source_profile, destination_profile


def _binding_paths_complete(binding: TargetDeploymentBinding) -> bool:
    return all(
        isinstance(getattr(binding, name), str) and getattr(binding, name).strip()
        for name in _BINDING_PATH_FIELDS
    )


def _binding_digests_complete(binding: TargetDeploymentBinding) -> bool:
    return all(
        isinstance(getattr(binding, name), str)
        and _SHA256_HEX.fullmatch(getattr(binding, name)) is not None
        for name in _BINDING_DIGEST_FIELDS
    )


def _synthetic_binding(
    parser: argparse.ArgumentParser,
    document: dict[str, Any],
    paths: TargetMigrationPaths,
) -> TargetDeploymentBinding:
    """Parse and validate the independent synthetic deployment binding."""
    if "cutover_authority" in document:
        parser.error("synthetic rehearsal does not accept cutover authority")
    if any(getattr(paths, name) is None for name in _COMPOSITE_PATHS):
        parser.error("synthetic rehearsal requires all four composite paths")
    binding_document = document.get("deployment")
    if not isinstance(binding_document, dict):
        parser.error("synthetic rehearsal requires an independent deployment binding")
    try:
        binding = TargetDeploymentBinding(**binding_document)
    except TypeError as error:
        parser.error(f"invalid synthetic deployment binding: {error}")
    if binding.role != "rehearsal" or binding.qualification != "synthetic":
        parser.error(
            "synthetic rehearsal requires role=rehearsal and qualification=synthetic"
        )
    if not _binding_paths_complete(binding) or not _binding_digests_complete(binding):
        parser.error("synthetic rehearsal deployment binding is incomplete")
    return binding


def _pin_evidence_manifest(
    parser: argparse.ArgumentParser,
    payload: dict[str, Any],
    workspace: Path,
    name: str,
    dependencies: dict[str, str],
) -> None:
    value, digest = payload[name], payload[f"{name}_sha256"]
    if (
        not isinstance(value, str)
        or not value.strip()
        or not isinstance(digest, str)
        or _SHA256_HEX.fullmatch(digest) is None
    ):
        parser.error(f"synthetic rehearsal requires a pinned {name}")
    path = _local_path(workspace, value, base=workspace)
    dependencies[path.relative_to(workspace).as_posix()] = digest
    payload[name] = path


def _oracle_entry_valid(value: object) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    for field, item in value.items():
        if not isinstance(field, str) or not field:
            return False
        if item is not None and not isinstance(item, str):
            return False
    return True


def _classification_oracle_valid(oracle: object) -> bool:
    if not isinstance(oracle, dict) or not oracle:
        return False
    return all(
        isinstance(key, str) and key and _oracle_entry_valid(value)
        for key, value in oracle.items()
    )


def _source_anchor_oracle_valid(anchors: object) -> bool:
    if not isinstance(anchors, dict) or not anchors:
        return False
    return all(
        isinstance(key, str)
        and key
        and isinstance(value, str)
        and _SHA256_HEX.fullmatch(value) is not None
        for key, value in anchors.items()
    )


def _synthetic_evidence(
    parser: argparse.ArgumentParser,
    document: dict[str, Any],
    workspace: Path,
) -> tuple[dict[str, str], CompositeRehearsalEvidence]:
    """Parse pinned rehearsal evidence paths, digests and independent oracles."""
    payload = document.get("rehearsal_evidence")
    if not isinstance(payload, dict) or set(payload) != _EVIDENCE_KEYS:
        parser.error("synthetic rehearsal requires complete rehearsal_evidence")
    dependencies: dict[str, str] = {}
    for name in _EVIDENCE_MANIFESTS:
        _pin_evidence_manifest(parser, payload, workspace, name, dependencies)
    attempt = payload["composite_attempt_id"]
    if not isinstance(attempt, str) or _ATTEMPT_ID.fullmatch(attempt) is None:
        parser.error("synthetic rehearsal requires a valid composite_attempt_id")
    if not _classification_oracle_valid(
        payload["classification_oracle"]
    ) or not _source_anchor_oracle_valid(payload["source_anchor_oracle"]):
        parser.error("synthetic rehearsal requires complete independent oracles")
    return dependencies, CompositeRehearsalEvidence(**payload)


def _synthetic_rollback_protection(
    workspace: Path,
    checked: dict[str, Path],
    binding: TargetDeploymentBinding,
    protected_paths: dict[str, Path],
    active_configs_root: Path,
) -> None:
    """Validate recovery journal dependency pins and extend active-path guards."""
    journal_path = _local_path(
        workspace, str(checked["backup"] / _JOURNAL_JSON), base=workspace
    )
    journal = json.loads(journal_path.read_bytes())
    if not isinstance(journal, dict):
        raise ValueError("invalid rehearsal recovery journal")
    recovery_dependencies: dict[str, str] = {}
    for name in ("dependencies", "dependency_backups"):
        section = journal.get(name)
        if not isinstance(section, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in section.items()
        ):
            raise ValueError("invalid rehearsal recovery dependencies")
        recovery_dependencies.update(section)
    validate_rehearsal_dependencies(
        checked,
        recovery_dependencies,
        workspace=workspace,
        binding=binding.document(),
    )
    protected_paths.update(
        {f"recovery:{name}": workspace / name for name in recovery_dependencies}
    )
    _protect_active_resources(protected_paths, active_configs_root)


def _synthetic_trusted_binding(
    parser: argparse.ArgumentParser,
    document: dict[str, Any],
    workspace: Path,
    paths: TargetMigrationPaths,
    binding: TargetDeploymentBinding,
    checked: dict[str, Path],
    *,
    action: str,
    root: Path,
    active_configs_root: Path,
) -> TargetDeploymentBinding:
    """Isolate rehearsal settings and re-resolve the trusted synthetic binding."""
    data_dir = document.get("rehearsal_data_dir")
    if not isinstance(data_dir, str) or not data_dir.strip():
        parser.error("synthetic rehearsal requires rehearsal_data_dir")
    data_dir_path = _local_path(workspace, data_dir, base=workspace)
    validate_rehearsal_paths(
        {"data_dir": data_dir_path}, workspace=workspace, rehearsal_root=root
    )
    isolated_settings = get_settings().model_copy(
        update={"test_mode": True, "data_dir": data_dir_path}
    )
    recovery_resolver = getattr(
        target_synthetic_rehearsal_binding,
        "bind_target_synthetic_v33_recovery",
        None,
    )
    if action in {"promote", "rollback"} and not callable(recovery_resolver):
        raise ValueError(f"synthetic {action} requires a recovery-aware trusted binder")
    if action == "rollback" and callable(recovery_resolver):
        resolver = recovery_resolver
    else:
        resolver = (
            target_synthetic_rehearsal_binding.bind_target_synthetic_v33_rehearsal
        )
    resolved = resolver(
        paths,
        rehearsal_root=root,
        configs_root=checked["config"].parents[2],
        settings=isolated_settings,
        active_configs_root=active_configs_root,
        **({"recovery_binding": binding} if action == "rollback" else {}),
    )
    if not isinstance(resolved, TargetDeploymentBinding) or resolved != binding:
        raise ValueError("synthetic deployment binding differs from trusted resolution")
    return resolved


def _synthetic_inputs(
    parser: argparse.ArgumentParser,
    plan: Path,
    workspace: Path,
    paths: TargetMigrationPaths,
    document: dict[str, Any],
    *,
    action: str,
) -> tuple[TargetDeploymentBinding, CompositeRehearsalEvidence | None]:
    """Read caller-supplied pins, never reconstructing a binding from the journal."""
    binding = _synthetic_binding(parser, document, paths)
    checked = paths.checked(allow_composite=True)
    plan_path = _local_path(workspace, str(plan), base=workspace)
    validate_rehearsal_paths(
        {"plan": plan_path},
        workspace=workspace,
        rehearsal_root=Path(binding.rehearsal_root),
    )
    dependencies: dict[str, str] = {}
    evidence = None
    if action != "rollback":
        dependencies, evidence = _synthetic_evidence(parser, document, workspace)
    # Reuse the storage guards for the plan and each independent evidence path.
    # The engine separately checks all migration resources and dependency bytes.
    validate_rehearsal_dependencies(
        checked, dependencies, workspace=workspace, binding=binding.document()
    )
    # An operator-supplied binding is not itself proof that the active data dir
    # or canonical target/assay destinations have remained outside this root.
    active_configs_root = resolve_configs_root().resolve()
    protected_paths = dict(checked)
    protected_paths["plan"] = plan_path
    protected_paths["rehearsal_root"] = Path(binding.rehearsal_root).resolve()
    protected_paths.update(
        {f"evidence:{name}": workspace / name for name in dependencies}
    )
    _protect_active_resources(protected_paths, active_configs_root)
    root = Path(binding.rehearsal_root).resolve()
    active_data = get_settings().data_dir.resolve()
    if (
        root == active_data
        or root.is_relative_to(active_data)
        or active_data.is_relative_to(root)
    ):
        raise ValueError("synthetic rehearsal overlaps the active data directory")
    if action == "rollback":
        _synthetic_rollback_protection(
            workspace, checked, binding, protected_paths, active_configs_root
        )
    resolved = _synthetic_trusted_binding(
        parser,
        document,
        workspace,
        paths,
        binding,
        checked,
        action=action,
        root=root,
        active_configs_root=active_configs_root,
    )
    return resolved, evidence


def _synthetic_migrate(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    workspace: Path,
    paths: TargetMigrationPaths,
    document: dict[str, Any],
    source_profile: str,
    destination_profile: str,
) -> None:
    binding, evidence = _synthetic_inputs(
        parser, args.plan, workspace, paths, document, action=args.action
    )
    runtime_policy = build_composite_runtime_policy()
    if args.action == "prepare":
        state = prepare_target_migration(
            paths,
            legacy_include_fields=tuple(document["legacy_include_fields"]),
            deployment=binding,
            rehearsal_evidence=evidence,
            source_profile=source_profile,
            destination_profile=destination_profile,
            runtime_policy=runtime_policy,
        )
    elif args.action == "promote":
        state = promote_target_migration(
            paths,
            deployment=binding,
            rehearsal_evidence=evidence,
            source_profile=source_profile,
            destination_profile=destination_profile,
            runtime_policy=runtime_policy,
        )
    else:
        state = rollback_target_migration(
            paths,
            deployment=binding,
            source_profile=source_profile,
            destination_profile=destination_profile,
        )
    _print_migration_status(state, paths)


def _restoration_manifest(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    active_root: Path,
) -> Path | None:
    manifest = args.restoration_manifest
    if manifest is None:
        return None
    if args.action not in _RESTORATION_ACTIONS:
        parser.error("--restoration-manifest applies to freeze-inputs and prepare")
    return confined_io_path(manifest, root=active_root)


def _freeze_inputs(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    paths: TargetMigrationPaths,
    fields: tuple[str, ...],
    restoration: Path | None,
    source_profile: str,
    deployment: TargetDeploymentBinding | None = None,
) -> None:
    if args.output is None:
        parser.error("freeze-inputs requires --output NEW_MANIFEST_PATH")
    freeze_target_inputs(
        paths,
        legacy_include_fields=fields,
        output=args.output,
        restoration_manifest=restoration,
        source_profile=source_profile,
        deployment=deployment,
    )
    print(json.dumps({"status": "frozen", "manifest": str(args.output)}))


def _build_candidates(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    paths: TargetMigrationPaths,
    fields: tuple[str, ...],
    source_profile: str,
    deployment: TargetDeploymentBinding | None = None,
) -> None:
    if not all(
        (
            args.input_manifest,
            args.input_manifest_sha256,
            args.output,
            args.run_id,
            args.run_started_at,
        )
    ):
        parser.error(
            "build-candidates requires pinned input manifest, output directory and run identity"
        )
    build_target_candidates(
        TargetCandidateBuildRequest(
            paths,
            args.input_manifest,
            args.input_manifest_sha256,
            args.output,
            fields,
            args.run_id,
            args.run_started_at,
            deployment or bind_target_deployment(paths),
            source_profile=source_profile,
        )
    )
    print(json.dumps({"status": "complete", "output": str(args.output)}))


def _migrate(
    args: argparse.Namespace,
    paths: TargetMigrationPaths,
    fields: tuple[str, ...],
    restoration: Path | None,
    source_profile: str,
    destination_profile: str,
    offline_candidate: tuple[Path, str] | None,
) -> None:
    if args.action == "prepare":
        candidate_args: _OptionalCandidateArgs = {}
        if offline_candidate is not None:
            candidate_args["offline_candidate"] = offline_candidate
        state = prepare_target_migration(
            paths,
            legacy_include_fields=fields,
            deployment=bind_target_deployment(paths),
            restoration_manifest=restoration,
            source_profile=source_profile,
            destination_profile=destination_profile,
            **candidate_args,
        )
    elif args.action == "promote":
        state = promote_target_migration(
            paths,
            deployment=bind_target_deployment(paths),
            source_profile=source_profile,
            destination_profile=destination_profile,
            cutover_authority="RF-013",
        )
    else:
        state = rollback_target_migration(
            paths,
            source_profile=source_profile,
            destination_profile=destination_profile,
        )
    _print_migration_status(state, paths)


def _print_migration_status(
    state: TargetMigrationJournal, paths: TargetMigrationPaths
) -> None:
    print(
        json.dumps(
            {
                "phase": state["phase"],
                "journal": str(paths.backup / _JOURNAL_JSON),
                **migration_status(state),
            }
        )
    )


def _run_migration(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.plan is None:
        parser.error("migration actions require --plan")
    active_root, paths, document, source_profile, destination_profile = _load_plan(
        parser,
        args.plan,
        action=args.action,
        synthetic_rehearsal=args.synthetic_rehearsal,
    )
    if args.synthetic_rehearsal:
        _synthetic_migrate(
            parser,
            args,
            active_root,
            paths,
            document,
            source_profile,
            destination_profile,
        )
        return
    if args.action == "rehearsal-build-composite":
        if destination_profile != "V33":
            parser.error("Composite rehearsal requires a V33 destination")
        _build_composite_rehearsal(parser, args, active_root, paths)
        return
    fields = tuple(document["legacy_include_fields"])
    if args.action in _REHEARSAL_ACTIONS:
        _dispatch_rehearsal(
            parser,
            args,
            active_root,
            paths,
            fields,
            source_profile,
            destination_profile,
        )
        return
    restoration = _restoration_manifest(parser, args, active_root)
    offline_candidate = None
    if args.offline_candidate is not None:
        candidate = args.offline_candidate.expanduser()
        confined_io_path(candidate, root=active_root)
        # Retain the lexical path so storage can reject symlinks and traversal.
        candidate = candidate if candidate.is_absolute() else active_root / candidate
        offline_candidate = (candidate, args.offline_candidate_sha256)
    if args.action == "freeze-inputs":
        _freeze_inputs(parser, args, paths, fields, restoration, source_profile)
        return
    if args.action == "build-candidates":
        _build_candidates(parser, args, paths, fields, source_profile)
        return
    _migrate(
        args,
        paths,
        fields,
        restoration,
        source_profile,
        destination_profile,
        offline_candidate,
    )


def _dispatch_rehearsal(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    active_root: Path,
    paths: TargetMigrationPaths,
    fields: tuple[str, ...],
    source_profile: str,
    destination_profile: str,
) -> None:
    if args.action in {"rehearsal-freeze-inputs", "rehearsal-build-candidates"}:
        if destination_profile != "V34":
            parser.error("standalone rehearsal candidate actions require V31 to V34")
        binding = _bind_rehearsal(parser, args, active_root, paths)
        if args.action == "rehearsal-freeze-inputs":
            _freeze_inputs(parser, args, paths, fields, None, source_profile, binding)
        else:
            _build_candidates(parser, args, paths, fields, source_profile, binding)
        return
    if args.action == "rehearsal-cycle":
        binding = _bind_rehearsal(parser, args, active_root, paths)
        evidence = _standalone_pins(parser, args, active_root, destination_profile)
        _run_rehearsal_cycle(
            paths, binding, fields, source_profile, destination_profile, evidence
        )
        return
    if args.action == "rehearsal-recover":
        binding = _bind_rehearsal(parser, args, active_root, paths, recovery=True)
        _recover_rehearsal(paths, binding, source_profile, destination_profile)


def _local_rehearsal_path(path: Path, active_root: Path) -> Path:
    candidate = path.expanduser()
    candidate = candidate if candidate.is_absolute() else active_root / candidate
    confined_io_path(candidate, root=active_root)
    # Preserve the lexical path so the rehearsal binding can reject links.
    return candidate.absolute()


def _bind_rehearsal(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    active_root: Path,
    paths: TargetMigrationPaths,
    *,
    recovery: bool = False,
) -> TargetDeploymentBinding:
    if not all((args.rehearsal_root, args.rehearsal_configs, args.rehearsal_data)):
        parser.error("rehearsal requires root, configs and data paths")
    occurrence = _local_rehearsal_path(args.rehearsal_root, active_root)
    configs = _local_rehearsal_path(args.rehearsal_configs, active_root)
    data = _local_rehearsal_path(args.rehearsal_data, active_root)
    settings = _RehearsalSettings(test_mode=True, data_dir=data)
    bind = bind_target_rehearsal_recovery if recovery else bind_target_rehearsal
    return bind(
        paths, rehearsal_root=occurrence, configs_root=configs, settings=settings
    )


def _build_composite_rehearsal(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    active_root: Path,
    paths: TargetMigrationPaths,
) -> None:
    if (
        not all(
            (
                args.rehearsal_root,
                args.rehearsal_configs,
                args.rehearsal_data,
                args.replay_bundle,
                args.replay_sha256,
                args.output,
            )
        )
        or args.max_replay_rows is None
        or args.max_replay_rows < 1
    ):
        parser.error(
            "rehearsal-build-composite requires all rehearsal and replay options"
        )
    if re.fullmatch(r"[a-f0-9]{64}", args.replay_sha256) is None:
        parser.error("--replay-sha256 must be a lowercase SHA-256")

    bundle = _local_rehearsal_path(args.replay_bundle, active_root)
    output = _local_rehearsal_path(args.output, active_root)
    binding = _bind_rehearsal(parser, args, active_root, paths)
    result = asyncio.run(
        build_target_rehearsal_from_replay(
            bundle,
            args.replay_sha256,
            output,
            paths=paths,
            deployment=binding,
            max_rows=args.max_replay_rows,
        )
    )
    print(json.dumps(result, sort_keys=True))


def _verify_rehearsal_versions(
    paths: TargetMigrationPaths,
    state: TargetMigrationJournal,
    *,
    candidate: bool,
) -> dict[str, dict[str, object]]:
    from deltalake import DeltaTable

    tables = (
        _REHEARSAL_TABLES if paths.composite_config is not None else ("silver", "gold")
    )
    configs = (
        ("composite_config", "config")
        if paths.composite_config is not None
        else ("config",)
    )
    pins = state.get("rehearsal_table_pins", state["table_versions"])
    hashes = state["candidate_hashes" if candidate else "original_hashes"]
    for name in (*tables, *configs):
        if _tree_hashes(getattr(paths, name)) != hashes[name]:
            raise ValueError(f"rehearsal published bytes differ: {name}")

    observed: dict[str, dict[str, object]] = {}
    for name in tables:
        table = DeltaTable(str(getattr(paths, name)))
        actual: dict[str, object] = {
            "table_id": table.metadata().id,
            "version": table.version(),
        }
        if paths.composite_config is None:
            expected = {
                "table_id": pins[name]["table_id"],
                "version": int(pins[name]["version"]) + int(candidate),
            }
        else:
            expected = pins[("candidate_" if candidate else "") + name]
        if any(actual[key] != expected[key] for key in actual):
            raise ValueError(f"rehearsal table identity or version differs: {name}")
        observed[name] = actual
    return observed


def _standalone_pins(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    active_root: Path,
    destination: str,
) -> StandaloneRehearsalEvidence | None:
    paths = (args.input_manifest, args.standalone_manifest)
    digests = (args.input_manifest_sha256, args.standalone_manifest_sha256)
    if destination != "V34":
        if any(value is not None for value in (*paths, *digests)):
            parser.error("standalone manifest pins require a V34 rehearsal")
        return None
    if not all(paths) or not all(
        digest and _SHA256_HEX.fullmatch(digest) for digest in digests
    ):
        parser.error("V34 requires pinned source and standalone build manifests")
    return StandaloneRehearsalEvidence(
        _local_rehearsal_path(args.input_manifest, active_root),
        args.input_manifest_sha256,
        _local_rehearsal_path(args.standalone_manifest, active_root),
        args.standalone_manifest_sha256,
    )


def _run_rehearsal_cycle(
    paths: TargetMigrationPaths,
    binding: TargetDeploymentBinding,
    fields: tuple[str, ...],
    source_profile: str,
    destination_profile: str,
    evidence: StandaloneRehearsalEvidence | None = None,
) -> None:
    prepared = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile=source_profile,
        destination_profile=destination_profile,
        standalone_evidence=evidence,
    )
    try:
        promote_target_migration(
            paths,
            deployment=binding,
            source_profile=source_profile,
            destination_profile=destination_profile,
        )
        promoted = _verify_rehearsal_versions(paths, prepared, candidate=True)
    except BaseException as error:
        journal_path = paths.backup / _JOURNAL_JSON
        try:
            journal = json.loads(journal_path.read_bytes())
            if journal["phase"] in {"promoting", "promoted"}:
                rollback_target_migration(
                    paths,
                    deployment=binding,
                    source_profile=source_profile,
                    destination_profile=destination_profile,
                )
        except Exception as recovery_error:
            error.add_note(
                f"Rehearsal recovery failed ({type(recovery_error).__name__}: "
                f"{recovery_error}). Journal preserved at {journal_path}."
            )
        raise
    rollback_target_migration(
        paths,
        deployment=binding,
        source_profile=source_profile,
        destination_profile=destination_profile,
    )
    restored = _verify_rehearsal_versions(paths, prepared, candidate=False)
    print(
        json.dumps(
            {
                "status": "rolled_back",
                "scope": (
                    "isolated V34 rehearsal; production admission pending"
                    if evidence is not None
                    else "isolated four-table rehearsal"
                ),
                "journal": str(paths.backup / _JOURNAL_JSON),
                "promoted": promoted,
                "restored": restored,
            },
            sort_keys=True,
        )
    )


def _recover_rehearsal(
    paths: TargetMigrationPaths,
    binding: TargetDeploymentBinding,
    source_profile: str,
    destination_profile: str,
) -> None:
    state = rollback_target_migration(
        paths,
        deployment=binding,
        source_profile=source_profile,
        destination_profile=destination_profile,
    )
    restored = (
        _verify_rehearsal_versions(paths, state, candidate=False)
        if paths.composite_config is not None or destination_profile == "V34"
        else {
            name: state["original_hashes"][name]
            for name in ("silver", "gold", "config")
        }
    )
    print(
        json.dumps(
            {
                "status": "rolled_back",
                "scope": "isolated recovery; not production admission",
                "journal": str(paths.backup / _JOURNAL_JSON),
                "restored": restored,
            },
            sort_keys=True,
        )
    )


def _add_cli_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "action",
        choices=(
            "freeze-inputs",
            "build-candidates",
            "rehearsal-freeze-inputs",
            "rehearsal-build-candidates",
            "rehearsal-build-composite",
            "rehearsal-cycle",
            "rehearsal-recover",
            "prepare",
            "promote",
            "rollback",
            "contour-report",
        ),
    )
    parser.add_argument("--input-manifest", type=Path)
    parser.add_argument("--input-manifest-sha256")
    parser.add_argument("--standalone-manifest", type=Path)
    parser.add_argument("--standalone-manifest-sha256")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--run-started-at")
    parser.add_argument("--rehearsal-root", type=Path)
    parser.add_argument("--rehearsal-configs", type=Path)
    parser.add_argument("--rehearsal-data", type=Path)
    parser.add_argument("--replay-bundle", type=Path)
    parser.add_argument("--replay-sha256")
    parser.add_argument("--max-replay-rows", type=int)
    parser.add_argument(
        "--offline-candidate",
        type=Path,
        help="Pinned offline candidate profile (prepare only)",
    )
    parser.add_argument(
        "--offline-candidate-sha256",
        help="Externally pinned candidate SHA-256 (prepare only)",
    )
    parser.add_argument(
        "--restoration-manifest",
        type=Path,
        help="Validated assay/target FK restoration manifest",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        help=(
            "JSON: explicit paths, source_profile, destination_profile "
            "and frozen legacy_include_fields"
        ),
    )
    parser.add_argument(
        "--synthetic-rehearsal",
        action="store_true",
        help="Run an isolated synthetic V33 rehearsal",
    )
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--repo-root", type=Path)
    parser.add_argument("--discrepancy-report", type=Path)
    parser.add_argument("--expectations", type=Path)
    parser.add_argument("--shadow-table", type=Path)
    parser.add_argument("--shadow-classification", type=Path)
    parser.add_argument("--table", type=Path)
    parser.add_argument("--repeat-table", type=Path)
    parser.add_argument("--xlsx", type=Path)
    parser.add_argument("--isolated-silver", type=Path)
    parser.add_argument("--isolated-gold", type=Path)
    parser.add_argument("--silver", type=Path)
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--assay", type=Path)
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Exit 1 unless promotion_decision is READY or LIVE_ACCEPTED",
    )


def _validate_rehearsal_cli_options(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    rehearsal_options = (
        args.rehearsal_root,
        args.rehearsal_configs,
        args.rehearsal_data,
        args.replay_bundle,
        args.replay_sha256,
        args.max_replay_rows,
    )
    if args.action not in _REHEARSAL_ACTIONS and any(
        value is not None for value in rehearsal_options
    ):
        parser.error("rehearsal and replay options apply only to rehearsal actions")
    if args.action not in _REHEARSAL_ACTIONS:
        return
    allowed = {
        "action",
        "plan",
        "rehearsal_root",
        "rehearsal_configs",
        "rehearsal_data",
    }
    if args.action == "rehearsal-build-composite":
        allowed.update({"output", "replay_bundle", "replay_sha256", "max_replay_rows"})
    elif args.action == "rehearsal-freeze-inputs":
        allowed.add("output")
    elif args.action == "rehearsal-build-candidates":
        allowed.update(
            {
                "input_manifest",
                "input_manifest_sha256",
                "output",
                "run_id",
                "run_started_at",
            }
        )
    elif args.action == "rehearsal-cycle":
        allowed.update(
            {
                "input_manifest",
                "input_manifest_sha256",
                "standalone_manifest",
                "standalone_manifest_sha256",
            }
        )
    if any(
        value is not None and value is not False
        for name, value in vars(args).items()
        if name not in allowed
    ):
        parser.error("unrelated options do not apply to this rehearsal action")


_TARGET = Path("entities/chembl/target.yaml")
_COMPOSITE = Path("composites/target.yaml")
_GOLD_VERSIONS = TARGET_GOLD_PAIRS


def _stage_v4_contracts(configs: Path) -> None:
    """Apply only the pinned qualification pair to a private config copy."""
    from bioetl.infrastructure.adapters.iuphar import load_profile
    from bioetl.infrastructure.config.target_candidate_admission import (
        validate_qualification_admission,
    )

    preset = json.loads(
        (configs / _CANDIDATE_V4 / "qualification-v1.json").read_bytes()
    )
    target = yaml.safe_load((configs / _TARGET).read_bytes())
    composite = yaml.safe_load((configs / _COMPOSITE).read_bytes())
    source = target["pipeline"]["target_classification"]
    binding = preset["target_classification"]
    if (
        source.get("mode") != "enrich"
        or source.get("table_contract") != "3.7.0"
        or composite["composite"].get("gold_contract_version", "1.7.0") != "1.7.0"
        or binding != {**source, "table_contract": "4.0.0"}
    ):
        raise ValueError("V4 requires the pinned legacy Target configuration")
    reference = configs / "reference/iuphar"
    path = reference / "2026.3.1/profile-gold-family-v3.1.json"
    if binding["snapshot_manifest"] != path.relative_to(configs.parent).as_posix():
        raise ValueError("Unexpected V4 source profile")
    profile = load_profile(
        path, binding["snapshot_manifest_sha256"], require_acceptance=True
    )
    validate_qualification_admission(
        profile,
        root=reference,
        table_contract=binding["table_contract"],
        composite=True,
        composite_contract=preset["gold_contract_version"],
    )
    target["pipeline"]["target_classification"] = binding
    composite["composite"]["gold_contract_version"] = preset["gold_contract_version"]
    for name, data in ((_TARGET, target), (_COMPOSITE, composite)):
        (configs / name).write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )


def _prepare_v4_config(argv: list[str]) -> int:
    """Create an isolated config root, without running ETL or changing defaults."""
    parser = argparse.ArgumentParser(
        description="Stage Target V4 qualification configs"
    )
    parser.add_argument("--attempt-root", type=Path, required=True)
    root = parser.parse_args(argv).attempt_root
    destination = root / "configs"
    try:
        validate_rehearsal_paths(
            {"configs": destination}, workspace=REPO_ROOT, rehearsal_root=root
        )
        if destination.exists() or destination.is_symlink():
            raise ValueError("V4 requires a fresh configs directory")
        source = REPO_ROOT / "configs"
        if any(p.is_symlink() or p.is_junction() for p in (source, *source.rglob("*"))):
            raise ValueError("Redirected configuration inputs are not allowed")
        with tempfile.TemporaryDirectory(dir=root) as temp:
            staged = Path(temp) / "configs"
            shutil.copytree(
                source, staged, ignore=shutil.ignore_patterns(".env", ".env.*")
            )
            _stage_v4_contracts(staged)
            _qualification_table_contract("composite", staged)
            staged.rename(destination)
    except (OSError, KeyError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    return 0


def _qualification_table_contract(kind: str, configs: Path) -> str:
    """Resolve the admitted physical versions for an isolated probe."""
    target = yaml.safe_load((configs / _TARGET).read_bytes())["pipeline"][
        "target_classification"
    ]
    physical = target.get("table_contract")
    if (
        target.get("mode") != "enrich"
        or not isinstance(physical, str)
        or physical not in _GOLD_VERSIONS
    ):
        raise ValueError(
            "qualification requires an isolated enrich config with target 3.6.0, 3.7.0 or 4.0.0"
        )
    if kind != "composite":
        return physical
    composite = yaml.safe_load((configs / _COMPOSITE).read_bytes())["composite"]
    expected_gold = _GOLD_VERSIONS[physical]
    inferred_gold = _GOLD_VERSIONS["3.7.0"] if physical == "3.6.0" else expected_gold
    if composite.get("gold_contract_version", inferred_gold) != expected_gold:
        raise ValueError(f"Composite qualification requires Gold {expected_gold}")
    return physical


def _qualification_layout(
    root: Path,
) -> tuple[dict[str, Path], dict[str, tuple[Path, Path]]]:
    data = root / "data"
    output = data / "output"
    destinations = {
        owner: (
            output / "silver" / owner / "target",
            output / "gold" / owner / "target",
        )
        for owner in ("chembl", "composite")
    }
    layout = {
        "configs": root / "configs",
        "data": data,
        "reports": root / "run-reports",
        "archive": root / "archive",
        "bronze": output / "bronze",
        "marker": root / ".target-subclass-qualification",
    }
    return layout, destinations


def _validate_qualification_root(
    root: Path,
    layout: dict[str, Path],
    destinations: dict[str, tuple[Path, Path]],
) -> None:
    paths = (
        *layout.values(),
        *(path for pair in destinations.values() for path in pair),
    )
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(paths)},
        workspace=REPO_ROOT,
        rehearsal_root=root,
    )
    if any(
        path.is_symlink() or path.is_junction()
        for item in paths
        for path in (item, *item.parents)
    ):
        raise ValueError("qualification paths cannot use symlinks or junctions")
    if not layout["bronze"].is_dir() or not layout["configs"].is_dir():
        raise ValueError("prepare local configs and data/output/bronze first")
    if any(
        path.exists()
        for path in (
            layout["reports"],
            layout["archive"],
            *destinations["chembl"],
            *destinations["composite"],
        )
    ):
        raise ValueError(
            "qualification requires fresh output tables, reports and archive"
        )


def _qualification_command(
    kind: str, physical: str, bronze_date: date, *, full_cohort: bool = False
) -> list[str]:
    command = (
        ["workflow", "run", "chembl_target"]
        if kind == "workflow"
        else [
            "run-composite",
            "--composite",
            "target",
            "--cached-bronze-dependencies",
            "--no-health-server",
        ]
    )
    # Historical limited rehearsals retain their command matrix. RF-007 can
    # explicitly qualify the full selected Bronze cache for the V40 candidate.
    if physical not in _GOLD_VERSIONS:
        raise ValueError(
            "qualification command requires physical target 3.6.0, 3.7.0 or 4.0.0"
        )
    if full_cohort and physical == "3.6.0":
        raise ValueError("Full-cohort qualification requires Target 3.7.0 or 4.0.0")
    if physical != "3.7.0" and not full_cohort:
        command += ["--limit", "1000"]
    command += [
        "--use-cached-bronze",
        "--cached-bronze-date",
        bronze_date.isoformat(),
        "--required-persistence-profile",
        "degraded_observable",
        "--no-ensure-observability-backend",
    ]
    return command


def _owner_receipt_path(
    root: Path, name: str, *, folder: str = "owner-review-v2"
) -> Path:
    """Read only the explicitly prepared owner receipt inside the fresh attempt."""
    path = root / folder / name
    if not path.is_file() or any(
        part.is_symlink() or part.is_junction() for part in (path, *path.parents)
    ):
        raise ValueError("Owner receipt must be a regular local qualification file")
    return path


def _owner_blinded_cards(raw: bytes) -> bytes:
    """Extract the unique declared blank CSV from the exact supplied ZIP bytes."""
    from io import BytesIO
    from zipfile import BadZipFile, ZipFile

    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sorted(archive.namelist()) != [
                "blind-review-v4.csv",
                "review-protocol-v4.md",
            ]:
                raise ValueError("Unexpected blinded reviewer ZIP members")
            return archive.read("blind-review-v4.csv")
    except BadZipFile as exc:
        raise ValueError("Invalid blinded reviewer ZIP") from exc


def _read_owner_review_artifacts(
    read: Callable[[str], bytes], reviewer_kind: str, review_pin: str
) -> tuple[bytes, OwnerReviewArtifacts | OwnerAIReviewArtifacts]:
    """Read and bind the explicit independent authority and its immutable source packet."""
    from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
        OwnerAIReviewArtifacts,
        read_ai_review_artifacts,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
        OwnerReviewArtifacts,
        strict_json,
    )

    ai_review = reviewer_kind == "ai-source-bound-independent"
    review_raw = read("independent-review.json")
    if hashlib.sha256(review_raw).hexdigest() != review_pin:
        raise ValueError("Owner review SHA-256 differs from the approved receipt")
    review = strict_json(review_raw)
    blinded = read("blinded-intake.zip")
    if not isinstance(review, dict) or hashlib.sha256(
        blinded
    ).hexdigest() != review.get("blinded_archive_sha256"):
        raise ValueError("Blinded archive SHA-256 differs from the approved review")
    if review.get("reviewer_kind") != reviewer_kind:
        raise ValueError(
            "Owner receipt does not match the explicit review authority kind"
        )
    artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts
    if ai_review:
        artifacts = read_ai_review_artifacts(read)
    else:
        artifacts = OwnerReviewArtifacts(
            blinded_archive=blinded,
            blinded_cards_csv=_owner_blinded_cards(blinded),
            signed_result=read("signed-result.csv"),
            signed_statement=read("signed-statement.bin"),
            case_map=read("private-case-map.json"),
            access_log=read("access-log.bin"),
            authority_evidence=read("authority-evidence.json"),
        )
    return review_raw, artifacts


def _owner_qualification_context(
    root: Path,
    configs: Path,
    physical: str,
    pins: tuple[str, str] | None,
    *,
    reviewer_kind: str = "human-formal-independent",
    scope_pins: tuple[str, str] | None = None,
    reserve_pins: tuple[str, str] | None = None,
) -> AbstractContextManager[OwnerQualification | None]:
    """Bind the separate formal review and write gate before any runtime writes."""
    if reviewer_kind not in {"human-formal-independent", "ai-source-bound-independent"}:
        raise ValueError("Unknown owner review authority kind")
    if (scope_pins is not None or reserve_pins is not None) and (
        pins is None or reviewer_kind != "ai-source-bound-independent"
    ):
        raise ValueError(
            "RF113 scope requires the independently verified base AI release"
        )
    if pins is None:
        if reviewer_kind != "human-formal-independent":
            raise ValueError(
                "AI owner qualification requires both review and write receipt pins"
            )
        candidate = configs / _CANDIDATE_V4
        registry = candidate / _OWNER_DECISIONS
        if physical == "4.0.0" and registry.is_file():
            from bioetl.domain.normalization.target_candidate_policy import (
                CandidatePolicy,
            )
            from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
                human_owner_qualification,
            )

            policy = CandidatePolicy((candidate / _CANDIDATE_ADMISSION).read_bytes())
            return human_owner_qualification(registry.read_bytes(), policy)
        return nullcontext()
    if physical != "4.0.0":
        raise ValueError("Owner admission is available only in isolated Target 4.0.0")
    from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        owner_qualification,
        verify_owner_release,
    )

    candidate = configs / _CANDIDATE_V4
    policy = CandidatePolicy((candidate / _CANDIDATE_ADMISSION).read_bytes())
    review_pin, write_pin = pins
    ai_review = reviewer_kind == "ai-source-bound-independent"
    folder = "owner-review-ai-v1" if ai_review else "owner-review-v2"

    def read(name: str) -> bytes:
        return _owner_receipt_path(root, name, folder=folder).read_bytes()

    review_raw, artifacts = _read_owner_review_artifacts(
        read, reviewer_kind, review_pin
    )
    owner_raw = (candidate / _OWNER_DECISIONS).read_bytes()
    authorized = verify_owner_release(
        owner_raw,
        policy,
        review_raw=review_raw,
        review_sha256=review_pin,
        write_raw=read("write-admission.json"),
        write_sha256=write_pin,
        artifacts=artifacts,
    )
    rf113_scope = _load_rf113_scope(root, authorized, owner_raw, policy, scope_pins)
    rf113_reserve = _load_rf113_reserve(
        root, authorized, policy, review_raw, artifacts, reserve_pins
    )
    return owner_qualification(
        authorized, rf113_scope=rf113_scope, rf113_reserve=rf113_reserve
    )


def _read_rf113_scope_files(
    root: Path,
    prefix: str,
    evidence_reader: Callable[[Callable[[str], bytes]], dict[str, bytes]],
) -> dict[str, bytes]:
    def read(name: str) -> bytes:
        return _owner_receipt_path(
            root, name, folder=f"owner-rf113-{prefix}-v1"
        ).read_bytes()

    files = evidence_reader(read)
    for name in ("review", "attestation", "write-admission"):
        filename = f"{prefix}-{name}.json"
        files[filename] = read(filename)
    return files


def _load_rf113_scope(
    root: Path,
    authorized: VerifiedOwnerRelease,
    owner_raw: bytes,
    policy: CandidatePolicy,
    pins: tuple[str, str] | None,
) -> VerifiedRF113Scope | None:
    if pins is None:
        return None
    from bioetl.infrastructure.adapters.iuphar.target_owner_scope_release import (
        VerifiedRF113Scope,
        read_scope_evidence,
    )

    return VerifiedRF113Scope(
        authorized,
        owner_raw,
        policy,
        _read_rf113_scope_files(root, "scope", read_scope_evidence),
        review_sha256=pins[0],
        write_sha256=pins[1],
    )


def _load_rf113_reserve(
    root: Path,
    authorized: VerifiedOwnerRelease,
    policy: CandidatePolicy,
    review_raw: bytes,
    artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts,
    pins: tuple[str, str] | None,
) -> VerifiedRF113Reserve | None:
    if pins is None:
        return None
    from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
        OwnerAIReviewArtifacts,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_release import (
        VerifiedRF113Reserve,
        read_reserve_evidence,
    )

    if not isinstance(artifacts, OwnerAIReviewArtifacts):
        raise ValueError("RF113 reserve requires its original independent AI artifacts")
    return VerifiedRF113Reserve(
        authorized,
        policy,
        review_raw,
        artifacts,
        _read_rf113_scope_files(root, "reserve", read_reserve_evidence),
        review_sha256=pins[0],
        write_sha256=pins[1],
    )


def _write_owner_qualification_audit(
    root: Path,
    scope: OwnerQualification,
    pins: tuple[str, str],
    exit_code: int,
    kind: str,
    scope_pins: tuple[str, str] | None = None,
    reserve_pins: tuple[str, str] | None = None,
) -> None:
    """Record actual per-layer dispositions after the isolated invocation."""
    from bioetl.domain.normalization.target_owner_projection import (
        owner_review_verdict_evidence,
    )

    layers = ["target_silver", "target_gold"]
    if kind == "composite":
        layers.extend(
            (
                "composite_silver_classification_projection",
                "composite_gold_classification_projection",
            )
        )
    dispositions = {
        layer: {
            key: scope.dispositions.get(layer, {}).get(
                key,
                {
                    "disposition": "NOT_OBSERVED",
                    "decision_id": scope.authorizations[key].decision_id,
                    "formal_reason": scope.authorizations[key].reason,
                    "formal_verdict": scope.authorizations[key].formal_verdict,
                    **owner_review_verdict_evidence(scope.authorizations[key]),
                    "reconciliation_reason": scope.authorizations[
                        key
                    ].reconciliation_reason,
                    "supersedes": scope.authorizations[key].supersedes,
                    "historical_reason": scope.authorizations[key].historical_reason,
                    "blocked_evidence": [
                        scope.authorizations[key].source_evidence_sha256
                    ],
                },
            )
            for key in scope.authorizations
        }
        for layer in layers
    }
    scope_audit = _rf113_scope_audit(
        scope, layers, scope_pins, "scope", "rf113-qualification-v1"
    )
    scope_audit.update(
        _rf113_scope_audit(
            scope, layers, reserve_pins, "reserve", "rf113-original-rf004-reserve-v1"
        )
    )
    with (root / "owner-admission-audit.json").open("x", encoding="utf-8") as stream:
        json.dump(
            {
                "schema": "bioetl_owner_qualification_audit_v2",
                "review_release_sha256": pins[0],
                "write_admission_sha256": pins[1],
                "exit_code": exit_code,
                "production_cutover": False,
                "physical_readback": "NOT_RUN",
                "dispositions": dispositions,
                **scope_audit,
            },
            stream,
            indent=2,
            sort_keys=True,
        )
        stream.write("\n")


def _rf113_scope_audit(
    scope: OwnerQualification,
    layers: list[str],
    pins: tuple[str, str] | None,
    prefix: str,
    scope_version: str,
) -> dict[str, object]:
    if pins is None:
        return {}
    return {
        f"rf113_{prefix}_review_sha256": pins[0],
        f"rf113_{prefix}_write_sha256": pins[1],
        f"rf113_{prefix}_dispositions": {
            layer: {
                target: scope.scope_dispositions.get(layer, {}).get(
                    target,
                    {
                        "disposition": "NOT_OBSERVED"
                        if layer in correction.layers
                        else "NOT_IN_NATIVE_LAYER",
                        "decision_id": correction.request.decision_id,
                        "reason": correction.reason,
                    },
                )
                for target, correction in scope.scope_authorizations.items()
                if correction.scope_version == scope_version
            }
            for layer in layers
        },
    }


def _coerce_cli_exit_code(code: object) -> int:
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    return 1


def _invoke_qualification_cli(cli_runner: Any, command: list[str]) -> int:
    try:
        return int(cli_runner.main(args=command, standalone_mode=False) or 0)
    except SystemExit as exc:  # NOSONAR - intentional CLI exit-code bridge
        # Composite CLI exits the process; keep the live owner scope so
        # the isolated qualification audit is still written.
        return _coerce_cli_exit_code(exc.code)


def _record_owner_qualification_audit(
    root: Path,
    configs_root: Path,
    owner_scope: object | None,
    owner_pins: tuple[str, str] | None,
    exit_code: int,
    kind: str,
    scope_pins: tuple[str, str] | None,
    reserve_pins: tuple[str, str] | None,
) -> None:
    if owner_scope is None:
        return
    from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
    from bioetl.domain.normalization.target_owner_review import owner_reviews
    from bioetl.domain.normalization.target_owner_rf003 import qualification_sha256

    audit_pins = owner_pins
    if audit_pins is None:
        candidate = configs_root / _CANDIDATE_V4
        policy = CandidatePolicy((candidate / _CANDIDATE_ADMISSION).read_bytes())
        digest = qualification_sha256(
            owner_reviews(
                (candidate / _OWNER_DECISIONS).read_bytes(),
                policy,
                layer="target_gold",
            )
        )
        audit_pins = (digest, digest)
    _write_owner_qualification_audit(
        root, owner_scope, audit_pins, exit_code, kind, scope_pins, reserve_pins
    )


def _run_subclass_qualification(
    kind: str,
    root: Path,
    bronze_date: date,
    *,
    full_cohort: bool = False,
    owner_pins: tuple[str, str] | None = None,
    owner_review_kind: str = "human-formal-independent",
    scope_pins: tuple[str, str] | None = None,
    reserve_pins: tuple[str, str] | None = None,
) -> int:
    if (scope_pins is not None or reserve_pins is not None) and kind != "workflow":
        raise ValueError(
            "RF113 scope lacks an independently qualified Composite before-state"
        )
    layout, destinations = _qualification_layout(root)
    _validate_qualification_root(root, layout, destinations)
    physical = _qualification_table_contract(kind, layout["configs"])
    owner_context = _owner_qualification_context(
        root,
        layout["configs"],
        physical,
        owner_pins,
        reviewer_kind=owner_review_kind,
        scope_pins=scope_pins,
        reserve_pins=reserve_pins,
    )
    command = _qualification_command(
        kind, physical, bronze_date, full_cohort=full_cohort
    )
    layout["marker"].mkdir()
    os.environ.update(
        BIOETL_CONFIGS_ROOT=str(layout["configs"]),
        BIOETL_DATA_DIR=str(layout["data"]),
        BIOETL_REPORT_ROOT=str(layout["reports"]),
        BIOETL_ARCHIVE_ROOT=str(layout["archive"]),
    )
    # Delay CLI imports until the isolated configuration is installed.
    from bioetl.interfaces.cli.main import cli

    from bioetl.infrastructure.storage.target_v40_qualification import (
        isolated_target_qualification_destinations,
    )

    composite = destinations["composite"] if kind == "composite" else None
    if physical == "3.6.0":
        qualification = isolated_target_v36_destinations(
            workspace=REPO_ROOT,
            rehearsal_root=root,
            standalone=destinations["chembl"],
            composite=composite,
        )
    else:
        qualification = isolated_target_qualification_destinations(
            workspace=REPO_ROOT,
            rehearsal_root=root,
            standalone=destinations["chembl"],
            composite=composite,
            table_contract=physical,
        )
    with qualification, owner_context as owner_scope:
        exit_code = _invoke_qualification_cli(cli, command)
        _record_owner_qualification_audit(
            root,
            layout["configs"],
            owner_scope,
            owner_pins,
            exit_code,
            kind,
            scope_pins,
            reserve_pins,
        )
        return exit_code


def _receipt_pin_pair(
    parser: argparse.ArgumentParser, review: str | None, write: str | None, error: str
) -> tuple[str, str] | None:
    if review is None and write is None:
        return None
    if not review or not write:
        parser.error(error)
    return review, write


def _qualify_subclasses(argv: list[str]) -> int:
    """Parse the requested run and report isolation or CLI errors."""
    parser = argparse.ArgumentParser(
        description="Qualify target subclasses on a local Bronze copy"
    )
    parser.add_argument("kind", choices=("workflow", "composite"))
    parser.add_argument("--attempt-root", type=Path, required=True)
    parser.add_argument("--bronze-date", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--full-cohort",
        action="store_true",
        help="Process the full selected local Bronze cache for Target 3.7.0 or 4.0.0",
    )
    parser.add_argument(
        "--owner-review-sha256",
        help="Separately approved formal independent-review receipt SHA-256",
    )
    parser.add_argument(
        "--owner-write-admission-sha256",
        help="Separately owner-approved qualification write-admission receipt SHA-256",
    )
    parser.add_argument(
        "--owner-review-kind",
        choices=("human-formal-independent", "ai-source-bound-independent"),
        default="human-formal-independent",
        help="Select the separate versioned review authority protocol",
    )
    parser.add_argument(
        "--rf113-scope-review-sha256",
        help="Separate RF113 scope review receipt SHA-256",
    )
    parser.add_argument(
        "--rf113-scope-write-sha256",
        help="Separate RF113 scope qualification write gate SHA-256",
    )
    parser.add_argument(
        "--rf113-reserve-review-sha256",
        help="Separate RF113 original RF004 reserve review receipt SHA-256",
    )
    parser.add_argument(
        "--rf113-reserve-write-sha256",
        help="Separate RF113 reserve Silver qualification write gate SHA-256",
    )
    args = parser.parse_args(argv)
    pins = _receipt_pin_pair(
        parser,
        args.owner_review_sha256,
        args.owner_write_admission_sha256,
        "Owner qualification requires both independently approved receipt pins",
    )
    scope_pins = _receipt_pin_pair(
        parser,
        args.rf113_scope_review_sha256,
        args.rf113_scope_write_sha256,
        "RF113 scope requires both independent receipt pins",
    )
    reserve_pins = _receipt_pin_pair(
        parser,
        args.rf113_reserve_review_sha256,
        args.rf113_reserve_write_sha256,
        "RF113 reserve requires both independent receipt pins",
    )
    try:
        return _run_subclass_qualification(
            args.kind,
            args.attempt_root,
            args.bronze_date,
            full_cohort=args.full_cohort,
            owner_pins=pins,
            owner_review_kind=args.owner_review_kind,
            scope_pins=scope_pins,
            reserve_pins=reserve_pins,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def _migration_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _add_cli_arguments(parser)
    args = parser.parse_args(argv)
    _validate_rehearsal_cli_options(parser, args)
    if args.synthetic_rehearsal:
        if args.action not in _SYNTHETIC_ACTIONS:
            parser.error(
                "--synthetic-rehearsal supports prepare, promote, and rollback only"
            )
        if any(
            value is not None
            for value in (
                args.offline_candidate,
                args.offline_candidate_sha256,
                args.restoration_manifest,
            )
        ):
            parser.error(
                "synthetic rehearsal does not accept offline or restoration inputs"
            )
    if args.offline_candidate is not None or args.offline_candidate_sha256 is not None:
        if args.action != "prepare":
            parser.error(
                "--offline-candidate and --offline-candidate-sha256 apply only to prepare"
            )
        if args.offline_candidate is None or args.offline_candidate_sha256 is None:
            parser.error(
                "--offline-candidate and --offline-candidate-sha256 must be supplied together"
            )
        if _SHA256_HEX.fullmatch(args.offline_candidate_sha256) is None:
            parser.error("--offline-candidate-sha256 must be a lowercase SHA-256")
    if args.action == "contour-report":
        return _contour_report(parser, args)
    _run_migration(parser, args)
    return 0


def _contour_report(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.evidence is None or args.output is None:
        parser.error("contour-report requires --evidence and --output")
    try:
        evidence_path = confined_io_path(args.evidence, allow_external_absolute=True)
        payload = json.loads(
            evidence_path.read_text(encoding="utf-8")
        )  # NOSONAR - confined_io_path
        evidence = parse_evidence(payload)
        observations = apply_measurements(
            inspect_repository(args.repo_root or REPO_ROOT),
            evidence,
            ContourMeasurementPaths(
                discrepancy_report=args.discrepancy_report,
                expectations=args.expectations,
                shadow_table=args.shadow_table,
                shadow_classification=args.shadow_classification,
                table=args.table,
                repeat_table=args.repeat_table,
                xlsx=args.xlsx,
                isolated_silver=args.isolated_silver,
                isolated_gold=args.isolated_gold,
                silver=args.silver,
                gold=args.gold,
                assay=args.assay,
            ),
        )
        report = evaluate_main_contour(evidence, observations)
        write_contour_report(
            report,
            confined_io_path(args.output, allow_external_absolute=True),
        )
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        ContourEvidenceError,
        ValueError,
    ) as exc:
        parser.exit(2, f"{exc}\n")
    decision = str(report["promotion_decision"])
    print(
        json.dumps(
            {
                "promotion_decision": decision,
                "report": str(args.output),
                "rollback_required": report["rollback_required"],
            },
            sort_keys=True,
        )
    )
    if report["rollback_required"] is True:
        return 1
    if args.require_ready and decision not in {"READY", "LIVE_ACCEPTED"}:
        return 1
    return 0


def _plan_profiles(
    parser: argparse.ArgumentParser,
    document: dict[str, object],
    *,
    synthetic_rehearsal: bool = False,
    isolated_rehearsal: bool = False,
) -> tuple[str, str]:
    """Require an explicit executable transition; do not infer 3.2.0."""
    source = document.get("source_profile")
    destination = document.get("destination_profile")
    if not isinstance(source, str) or not isinstance(destination, str):
        parser.error("plan requires explicit source_profile and destination_profile")
    if synthetic_rehearsal and (source not in {"V31", "V32"} or destination != "V33"):
        parser.error("synthetic rehearsal supports only V31/V32 -> V33")
    try:
        resolve_target_migration_transition(
            source,
            destination,
            synthetic_rehearsal=synthetic_rehearsal,
            isolated_rehearsal=isolated_rehearsal,
        )
    except ValueError as error:
        parser.error(str(error))
    return source, destination


def _recover_composite_pair(argv: list[str]) -> int:
    """Restore a sealed partial write after verifying its profile and destinations."""
    from dataclasses import asdict

    from bioetl.infrastructure.adapters.iuphar import (
        LocalTargetClassificationEvidenceStore,
    )
    from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
    from bioetl.infrastructure.storage.composite_target_pair_recovery import (
        recover_composite_target_pair,
    )

    parser = argparse.ArgumentParser(
        description="Restore an interrupted local Composite Target pair"
    )
    parser.add_argument("--silver-path", type=Path, required=True)
    parser.add_argument("--gold-path", type=Path, required=True)
    parser.add_argument(
        "--gold-contract-version", choices=("1.7.0", "2.0.0"), default="1.7.0"
    )
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--recovery-root", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--profile-sha256", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt-id", required=True)
    args = parser.parse_args(argv)
    try:
        profile = load_profile(
            args.profile, args.profile_sha256, require_acceptance=True
        )
        store = LocalTargetClassificationEvidenceStore(
            args.evidence_root,
            mode="enrich",
            snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
            profile_sha256=profile.profile_sha256,
            normalization_version=profile.normalization_version,
            rules_version=profile.rules_version,
            classification_schema_version=profile.classification_schema_version,
            matching_policy_version=profile.matching_policy_version,
        )
        v40_recovery = args.gold_contract_version == "2.0.0"
        result = recover_composite_target_pair(
            silver_path=args.silver_path,
            gold_path=args.gold_path,
            silver_table="composite/target",
            gold_table="composite/target",
            evidence_store=store,
            run_id=args.run_id,
            attempt_id=args.attempt_id,
            recovery_root=args.recovery_root,
            gold_contract_version=args.gold_contract_version,
            v40_profile=profile if v40_recovery else None,
            v40_evidence_root=args.evidence_root if v40_recovery else None,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(asdict(result), default=str, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Dispatch isolated qualification or an existing migration action."""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["recover-composite-pair"]:
        return _recover_composite_pair(args[1:])
    if args[:1] == ["prepare-v4-config"]:
        return _prepare_v4_config(args[1:])
    if args[:1] == ["qualify-subclasses"]:
        return _qualify_subclasses(args[1:])
    return _migration_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
