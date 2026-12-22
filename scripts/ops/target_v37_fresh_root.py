"""CLI for Target V37 fresh-root matrix, baseline, and cutover rehearsal (#14011)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from bioetl.infrastructure.storage.atomic import atomic_write_bytes
from bioetl.infrastructure.storage.target_v37_fresh_root import (
    INSTRUCTION_VERSION,
    assert_migrator_matrix_unchanged,
    assert_v37_not_migrator_transition,
    audit_v8_qualification_deltas,
    begin_cutover,
    capture_baseline,
    interrupt_cutover,
    mark_writers_stopped,
    phase0_decisions,
    read_active_binding,
    rollback_cutover,
    switch_configuration,
    switch_tables,
    target_v37_migration_matrix,
)
from bioetl.infrastructure.storage.target_v40_fresh_root_rehearsal import (
    capture_v40_baseline,
)


def _dump(path: Path | None, payload: object) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path is None:
        sys.stdout.write(text)
    else:
        atomic_write_bytes(path, text.encode())


def _cmd_matrix(args: argparse.Namespace) -> int:
    assert_migrator_matrix_unchanged()
    for source in ("V30", "V36"):
        try:
            assert_v37_not_migrator_transition(source, "V37")
        except ValueError:
            pass
        else:
            raise SystemExit("expected V37 migrator refusal")
    payload = {
        "instruction_version": INSTRUCTION_VERSION,
        "matrix": list(target_v37_migration_matrix()),
        "phase0": list(phase0_decisions()),
        "audit_v8_deltas": list(audit_v8_qualification_deltas()),
    }
    _dump(args.output, payload)
    return 0


def _cmd_baseline(args: argparse.Namespace) -> int:
    capture = capture_v40_baseline if args.v40_rehearsal else capture_baseline
    baseline = capture(
        release_id=args.release_id,
        config_root=args.config_root,
        data_root=args.data_root,
        candidate=args.candidate,
    )
    _dump(args.output, baseline)
    return 0


def _cmd_begin(args: argparse.Namespace) -> int:
    qualified = json.loads(args.candidate_baseline.read_bytes())
    if not isinstance(qualified, dict):
        raise ValueError("qualified candidate baseline must be a JSON object")
    journal = begin_cutover(
        occurrence_root=args.occurrence_root,
        release_id=args.release_id,
        legacy_config_root=args.legacy_config_root,
        legacy_data_root=args.legacy_data_root,
        candidate_config_root=args.candidate_config_root,
        candidate_data_root=args.candidate_data_root,
        qualified_candidate=qualified,
        v40_rehearsal_workspace=args.v40_rehearsal_workspace,
    )
    _dump(args.output, journal)
    return 0


def _cmd_stop_writers(args: argparse.Namespace) -> int:
    _dump(args.output, mark_writers_stopped(args.occurrence_root))
    return 0


def _cmd_switch_config(args: argparse.Namespace) -> int:
    _dump(args.output, switch_configuration(args.occurrence_root))
    return 0


def _cmd_switch_tables(args: argparse.Namespace) -> int:
    _dump(args.output, switch_tables(args.occurrence_root))
    return 0


def _cmd_interrupt(args: argparse.Namespace) -> int:
    _dump(
        args.output,
        interrupt_cutover(args.occurrence_root, after=args.after),
    )
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    _dump(args.output, rollback_cutover(args.occurrence_root))
    return 0


def _cmd_active(args: argparse.Namespace) -> int:
    _dump(args.output, read_active_binding(args.occurrence_root))
    return 0


def _cmd_admission_matrix(args: argparse.Namespace) -> int:
    from bioetl.infrastructure.storage.target_rf113_admission_rehearsal import (
        evaluate_dual_write_admission,
        evaluate_dual_write_admission_negatives,
        matrix_document,
    )

    matrix = evaluate_dual_write_admission(
        config_root=args.config_root,
        admission_path=args.admission,
        profile_path=args.profile,
        profile_sha256=args.profile_sha256,
    )
    negatives = evaluate_dual_write_admission_negatives(
        config_root=args.config_root,
        admission_path=args.admission,
        profile_path=args.profile,
        profile_sha256=args.profile_sha256,
    )
    payload = matrix_document(matrix)
    payload["negatives"] = {
        name: {"admitted": probe.admitted, "error": probe.error}
        for name, probe in negatives.items()
    }
    _dump(args.output, payload)
    return 0 if matrix.laboratory_verdict == "GO" else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    matrix = sub.add_parser(
        "matrix", help="Print the V30…V37 matrix and Phase 0 decisions"
    )
    matrix.add_argument("--output", type=Path)
    matrix.set_defaults(func=_cmd_matrix)

    baseline = sub.add_parser(
        "baseline", help="Capture a read-only four-table baseline"
    )
    baseline.add_argument("--release-id", required=True)
    baseline.add_argument("--config-root", type=Path, required=True)
    baseline.add_argument("--data-root", type=Path, required=True)
    baseline.add_argument(
        "--candidate",
        action="store_true",
        help="Validate the V37 candidate configuration and profile",
    )
    baseline.add_argument(
        "--v40-rehearsal",
        action="store_true",
        help="Capture a qualification-only V37 or V40 rollback baseline",
    )
    baseline.add_argument("--output", type=Path)
    baseline.set_defaults(func=_cmd_baseline)

    begin = sub.add_parser(
        "begin-cutover", help="Start a journalled fresh-root cutover"
    )
    begin.add_argument("--occurrence-root", type=Path, required=True)
    begin.add_argument("--release-id", required=True)
    begin.add_argument("--legacy-config-root", type=Path, required=True)
    begin.add_argument("--legacy-data-root", type=Path, required=True)
    begin.add_argument("--candidate-config-root", type=Path, required=True)
    begin.add_argument("--candidate-data-root", type=Path, required=True)
    begin.add_argument("--candidate-baseline", type=Path, required=True)
    begin.add_argument(
        "--v40-rehearsal-workspace",
        type=Path,
        help="Explicit workspace for an isolated V37 to V40 recovery rehearsal",
    )
    begin.add_argument("--output", type=Path)
    begin.set_defaults(func=_cmd_begin)

    for name, func, help_text in (
        (
            "stop-writers",
            _cmd_stop_writers,
            "Record that the operator has stopped Target writers",
        ),
        (
            "switch-config",
            _cmd_switch_config,
            "Stage the candidate config root without publishing it",
        ),
        (
            "switch-tables",
            _cmd_switch_tables,
            "Publish the verified candidate config and data roots together",
        ),
        ("rollback", _cmd_rollback, "Restore legacy config and data roots"),
        ("active", _cmd_active, "Show the published active deployment binding"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--occurrence-root", type=Path, required=True)
        command.add_argument("--output", type=Path)
        command.set_defaults(func=func)

    interrupt = sub.add_parser(
        "interrupt", help="Record an interrupt between cutover steps"
    )
    interrupt.add_argument("--occurrence-root", type=Path, required=True)
    interrupt.add_argument(
        "--after",
        choices=("switching_config", "switching_tables", "active", "rolling_back"),
        required=True,
    )
    interrupt.add_argument("--output", type=Path)
    interrupt.set_defaults(func=_cmd_interrupt)

    admission = sub.add_parser(
        "admission-matrix",
        help="RF-113 dual write-admission matrix for chembl_target and composite_target",
    )
    admission.add_argument("--config-root", type=Path, required=True)
    admission.add_argument("--admission", type=Path, required=True)
    admission.add_argument("--profile", type=Path, required=True)
    admission.add_argument("--profile-sha256", required=True)
    admission.add_argument("--output", type=Path)
    admission.set_defaults(func=_cmd_admission_matrix)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def _exit_with(status: int) -> None:
    """Leave the rehearsal CLI with the status the command reported.

    Reading the rehearsal Delta tables starts a native Delta/Arrow thread pool
    that stays joinable until interpreter teardown, where the process aborts
    after the command already wrote its output. Flushing the streams and
    leaving immediately keeps the rehearsal exit code equal to the command
    result instead of the native abort code.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


if __name__ == "__main__":
    _exit_with(main())
