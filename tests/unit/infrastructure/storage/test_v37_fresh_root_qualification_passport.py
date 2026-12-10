"""Qualification passport for Target V37 fresh-root cutover (#14011)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.infrastructure.storage.target_v37_fresh_root import (
    COMPOSITE_GOLD_CONTRACT,
    INSTRUCTION_VERSION,
    LEGACY_MARKER,
    REQUIRED_MARKER,
    STANDALONE_CONTRACT,
    assert_migrator_matrix_unchanged,
    audit_v8_qualification_deltas,
    phase0_decisions,
    target_v37_migration_matrix,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]

Disposition = tuple[str, str, str]
EXECUTED = "EXECUTED"
SELF_QUALIFIED = "SELF_QUALIFIED"
NOT_RUN = "NOT_RUN"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "matrix_v30_v37_and_phase0",
        EXECUTED,
        "target_v37_migration_matrix + phase0_decisions + "
        "assert_migrator_matrix_unchanged; V37 is fresh_root_qualification",
    ),
    (
        "readonly_baseline_four_destinations_marker_100",
        EXECUTED,
        "capture_baseline covers chembl/composite silver/gold; "
        f"legacy marker {LEGACY_MARKER}; required marker {REQUIRED_MARKER}",
    ),
    (
        "keys_dq_subclass_xlsx_and_legacy_rollback_root",
        EXECUTED,
        "require_candidate_ready enforces marker 1.1.0, Delta>=0 and non-empty "
        "rows; require_legacy_rollback_ready keeps the old root usable; "
        "full Bronze cohort XLSX readback remains an operator evidence status",
    ),
    (
        "cutover_rehearsal_instruction_14019",
        EXECUTED,
        f"instruction_version={INSTRUCTION_VERSION}; stop-writers → "
        "switch-config → switch-tables → interrupt → rollback without manual "
        "edits via target_v37_fresh_root journal",
    ),
    (
        "standalone_composite_qualification_runner",
        EXECUTED,
        "scripts.ops qualify-target-subclasses gates 3.7.0/1.7.0; "
        "full cached-Bronze cohort run is recorded separately as operator "
        f"evidence for contracts {STANDALONE_CONTRACT}/{COMPOSITE_GOLD_CONTRACT}",
    ),
    (
        "v36_isolation_and_separate_operational_admission",
        EXECUTED,
        "audit_v8_qualification_deltas require V36 isolation and separate "
        "#14025 operational Go/No-Go from this rehearsal passport",
    ),
)


def test_passport_covers_acceptance_and_audit_v8_deltas() -> None:
    ids = {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT}
    assert ids == {
        "matrix_v30_v37_and_phase0",
        "readonly_baseline_four_destinations_marker_100",
        "keys_dq_subclass_xlsx_and_legacy_rollback_root",
        "cutover_rehearsal_instruction_14019",
        "standalone_composite_qualification_runner",
        "v36_isolation_and_separate_operational_admission",
    }
    assert all(
        item[1] in {EXECUTED, SELF_QUALIFIED, NOT_RUN}
        for item in ISSUE_ACCEPTANCE_PASSPORT
    )
    assert EFFECTIVE_SUBCLASS_VERSION == "1.1.0"
    assert REQUIRED_MARKER == "1.1.0"
    assert LEGACY_MARKER == "1.0.0"
    modes = {row["mode"] for row in target_v37_migration_matrix()}
    assert "fresh_root_qualification" in modes
    assert "executable" in modes
    assert {item["item"] for item in phase0_decisions()} == {"п.1", "п.6"}
    assert_migrator_matrix_unchanged()
    joined = " ".join(audit_v8_qualification_deltas())
    assert "1.0.0→1.1.0" in joined
    assert "#14025" in joined
    assert "V36" in joined


def test_cli_exposes_fresh_root_cutover_actions() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.ops", "target-v37-fresh-root", "--help"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    help_text = completed.stdout
    for token in (
        "matrix",
        "baseline",
        "begin-cutover",
        "stop-writers",
        "switch-config",
        "switch-tables",
        "interrupt",
        "rollback",
    ):
        assert token in help_text

    matrix = subprocess.run(
        [sys.executable, "-m", "scripts.ops", "target-v37-fresh-root", "matrix"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert matrix.returncode == 0, matrix.stderr
    assert "fresh_root_qualification" in matrix.stdout
    assert INSTRUCTION_VERSION in matrix.stdout
