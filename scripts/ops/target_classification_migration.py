"""Prepare, promote, roll back, or report main-contour classification acceptance."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

from pydantic_settings import SettingsConfigDict

from bioetl.composition.bootstrap.cli.metrics import (
    bind_target_deployment,
    bind_target_rehearsal,
    bind_target_rehearsal_recovery,
    build_target_rehearsal_from_replay,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage.target_candidates import (
    TargetCandidateBuildRequest,
    build_target_candidates,
    freeze_target_inputs,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationJournal,
    TargetMigrationPaths,
    _tree_hashes,
    migration_status,
    prepare_target_migration,
    promote_target_migration,
    resolve_target_migration_transition,
    rollback_target_migration,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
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


_RESTORATION_ACTIONS = frozenset({"freeze-inputs", "prepare"})
_REHEARSAL_ACTIONS = frozenset(
    {"rehearsal-build-composite", "rehearsal-cycle", "rehearsal-recover"}
)
_REHEARSAL_TABLES = ("silver", "gold", "composite_silver", "composite_gold")
_JOURNAL_JSON = "journal.json"


class _RehearsalSettings(Settings):
    """Do not load the active dotenv into the isolated copy's settings."""

    model_config = SettingsConfigDict(env_file=None)


def _load_plan(
    parser: argparse.ArgumentParser, plan: Path, *, action: str
) -> tuple[Path, TargetMigrationPaths, dict[str, Any], str, str]:
    active_root = resolve_configs_root().resolve().parent
    document = json.loads(confined_io_path(plan, root=active_root).read_bytes())
    source_profile, destination_profile = _plan_profiles(
        parser, document, isolated_rehearsal=action in _REHEARSAL_ACTIONS
    )
    if action == "promote" and document.get("cutover_authority") != "RF-013":
        parser.error(
            "canonical table promotion is reserved for RF-013; "
            "plan has no cutover authority"
        )
    paths = TargetMigrationPaths(
        **{key: Path(value) for key, value in document["paths"].items()}
    )
    if paths.workspace.resolve() != active_root:
        parser.error("plan workspace must be the active repository/configs root")
    return active_root, paths, document, source_profile, destination_profile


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
) -> None:
    if args.output is None:
        parser.error("freeze-inputs requires --output NEW_MANIFEST_PATH")
    freeze_target_inputs(
        paths,
        legacy_include_fields=fields,
        output=args.output,
        restoration_manifest=restoration,
        source_profile=source_profile,
    )
    print(json.dumps({"status": "frozen", "manifest": str(args.output)}))


def _build_candidates(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    paths: TargetMigrationPaths,
    fields: tuple[str, ...],
    source_profile: str,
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
            bind_target_deployment(paths),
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
        candidate_args = (
            {"offline_candidate": offline_candidate} if offline_candidate else {}
        )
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
        parser, args.plan, action=args.action
    )
    if args.action == "rehearsal-build-composite":
        _build_composite_rehearsal(parser, args, active_root, paths)
        return
    fields = tuple(document["legacy_include_fields"])
    if args.action == "rehearsal-cycle":
        binding = _bind_rehearsal(parser, args, active_root, paths)
        _run_rehearsal_cycle(
            paths, binding, fields, source_profile, destination_profile
        )
        return
    if args.action == "rehearsal-recover":
        binding = _bind_rehearsal(parser, args, active_root, paths, recovery=True)
        _recover_rehearsal(paths, binding, source_profile, destination_profile)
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

    pins = state["rehearsal_table_pins"]
    hashes = state["candidate_hashes" if candidate else "original_hashes"]
    for name in (*_REHEARSAL_TABLES, "composite_config", "config"):
        if _tree_hashes(getattr(paths, name)) != hashes[name]:
            raise ValueError(f"rehearsal published bytes differ: {name}")

    observed: dict[str, dict[str, object]] = {}
    for name in _REHEARSAL_TABLES:
        table = DeltaTable(str(getattr(paths, name)))
        actual: dict[str, object] = {
            "table_id": table.metadata().id,
            "version": table.version(),
        }
        expected = pins[("candidate_" if candidate else "") + name]
        if any(actual[key] != expected[key] for key in actual):
            raise ValueError(f"rehearsal table identity or version differs: {name}")
        observed[name] = actual
    return observed


def _run_rehearsal_cycle(
    paths: TargetMigrationPaths,
    binding: TargetDeploymentBinding,
    fields: tuple[str, ...],
    source_profile: str,
    destination_profile: str,
) -> None:
    prepared = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile=source_profile,
        destination_profile=destination_profile,
    )
    try:
        promote_target_migration(
            paths,
            deployment=binding,
            source_profile=source_profile,
            destination_profile=destination_profile,
        )
        promoted = _verify_rehearsal_versions(paths, prepared, candidate=True)
    except BaseException:
        journal = json.loads((paths.backup / _JOURNAL_JSON).read_bytes())
        if journal["phase"] in {"promoting", "promoted"}:
            try:
                rollback_target_migration(
                    paths,
                    deployment=binding,
                    source_profile=source_profile,
                    destination_profile=destination_profile,
                )
            except BaseException as rollback_error:
                print(
                    json.dumps(
                        {
                            "status": "rollback_failed",
                            "journal": str(paths.backup / _JOURNAL_JSON),
                            "rollback_error": (
                                f"{type(rollback_error).__name__}: {rollback_error}"
                            ),
                            "recovery_hint": "rehearsal-recover",
                        },
                        sort_keys=True,
                    ),
                    file=sys.stderr,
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
                "scope": "isolated rehearsal; replay and hashes not verified",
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
    restored = _verify_rehearsal_versions(paths, state, candidate=False)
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
    if any(
        value is not None and value is not False
        for name, value in vars(args).items()
        if name not in allowed
    ):
        parser.error("unrelated options do not apply to this rehearsal action")


def _validate_offline_candidate_cli(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    if args.offline_candidate is None and args.offline_candidate_sha256 is None:
        return
    if args.action != "prepare":
        parser.error(
            "--offline-candidate and --offline-candidate-sha256 apply only to prepare"
        )
    if args.offline_candidate is None or args.offline_candidate_sha256 is None:
        parser.error(
            "--offline-candidate and --offline-candidate-sha256 must be supplied together"
        )
    if re.fullmatch(r"[a-f0-9]{64}", args.offline_candidate_sha256) is None:
        parser.error("--offline-candidate-sha256 must be a lowercase SHA-256")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _add_cli_arguments(parser)
    args = parser.parse_args(argv)
    _validate_rehearsal_cli_options(parser, args)
    _validate_offline_candidate_cli(parser, args)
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
    isolated_rehearsal: bool = False,
) -> tuple[str, str]:
    """Require an explicit executable transition; do not infer 3.2.0."""
    source = document.get("source_profile")
    destination = document.get("destination_profile")
    if not isinstance(source, str) or not isinstance(destination, str):
        parser.error("plan requires explicit source_profile and destination_profile")
    try:
        transition = resolve_target_migration_transition(
            source, destination, isolated_rehearsal=isolated_rehearsal
        )
    except ValueError as error:
        parser.error(str(error))
    if isolated_rehearsal and transition.destination_profile != "V33":
        parser.error("composite rehearsal requires a V33 destination")
    return source, destination


if __name__ == "__main__":
    raise SystemExit(main())
