"""Types, matrix, and Phase 0 decisions for Target V37 fresh-root (#14011)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, NotRequired, TypedDict

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    resolve_target_migration_transition,
)

ARTIFACT: Final = "bioetl_target_v37_fresh_root_cutover_v1"
V40_REHEARSAL_ARTIFACT: Final = "bioetl_target_v40_fresh_root_rehearsal_v1"
SCHEMA_VERSION: Final = 2
INSTRUCTION_VERSION: Final = "1.1.0"
LEGACY_MARKER: Final = "1.0.0"
REQUIRED_MARKER: Final = EFFECTIVE_SUBCLASS_VERSION
STANDALONE_CONTRACT: Final = "3.7.0"
COMPOSITE_GOLD_CONTRACT: Final = "1.7.0"

CutoverPhase = Literal[
    "baseline",
    "writers_stopped",
    "switching_config",
    "switching_tables",
    "active",
    "rolling_back",
    "rolled_back",
]

TableOwner = Literal["chembl", "composite"]
LayerName = Literal["silver", "gold"]


class MatrixRow(TypedDict):
    source: str
    destination: str
    mode: str
    notes: str


class Phase0Decision(TypedDict):
    item: str
    owner_issue: str
    decision: str
    verified_by: str


class TableBaseline(TypedDict):
    owner: TableOwner
    layer: LayerName
    path: str
    exists: bool
    delta_version: int | None
    delta_table_id: NotRequired[str | None]
    delta_schema_sha256: NotRequired[str | None]
    row_count: int | None
    marker: str | None
    path_sha256: str
    key_set_sha256: NotRequired[str | None]
    content_sha256: NotRequired[str]


class ReleasePins(TypedDict):
    """Identity pins required by RF-113 recovery and dual-admission rehearsals."""

    profile_sha256: str
    acceptance_sha256: str
    snapshot_manifest_sha256: str
    rules_version: str
    matching_policy_version: str
    classification_schema_version: str
    normalization_version: str
    gold_family_approvals_sha256: str
    table_contract: str
    composite_contract: str


class FreshRootBaseline(TypedDict):
    artifact: str
    schema_version: int
    instruction_version: str
    release_id: str
    config_root: str
    data_root: str
    standalone_contract: str | None
    composite_gold_contract: str | None
    config_sha256: NotRequired[str]
    profile_sha256: NotRequired[str]
    release_pins: NotRequired[ReleasePins]
    qualification_admission_sha256: NotRequired[str]
    required_marker: str
    legacy_marker: str
    tables: list[TableBaseline]


class CutoverJournal(TypedDict):
    artifact: str
    schema_version: int
    instruction_version: str
    phase: CutoverPhase
    release_id: str
    occurrence_root: str
    legacy_config_root: str
    legacy_data_root: str
    candidate_config_root: str
    candidate_data_root: str
    active_config_root: str
    active_data_root: str
    legacy_baseline: FreshRootBaseline
    candidate_baseline: FreshRootBaseline
    writers_stopped: bool
    interrupted_after: NotRequired[CutoverPhase]
    rehearsal_workspace: NotRequired[str]
    production_cutover: NotRequired[Literal[False]]


@dataclass(frozen=True, slots=True)
class DestinationPair:
    """One Silver/Gold pair under a data root."""

    owner: TableOwner
    silver: Path
    gold: Path


_MATRIX: Final[tuple[MatrixRow, ...]] = (
    {
        "source": "V30",
        "destination": "V31",
        "mode": "executable",
        "notes": "Acting migrator pair; contracts 3.0.0→3.1.0",
    },
    {
        "source": "V31",
        "destination": "V31",
        "mode": "executable",
        "notes": "In-place V31 policy refresh through the acting migrator",
    },
    {
        "source": "V31",
        "destination": "V33",
        "mode": "synthetic_or_isolated_rehearsal",
        "notes": "Four-table synthetic/isolated rehearsal; needs candidates 3.3.0 / 1.2.0",
    },
    {
        "source": "V32",
        "destination": "V33",
        "mode": "synthetic_or_isolated_rehearsal",
        "notes": "Four-table synthetic/isolated rehearsal",
    },
    {
        "source": "V31",
        "destination": "V34",
        "mode": "isolated_rehearsal_only",
        "notes": "Historical isolated rehearsal; owner decision in #14012",
    },
    {
        "source": "V36",
        "destination": "V37",
        "mode": "fresh_root_qualification",
        "notes": "Not a migrator transition; rebuild marker 1.0.0→1.1.0 in a fresh root",
    },
    {
        "source": "any",
        "destination": "V37",
        "mode": "fresh_root_qualification",
        "notes": "Standalone 3.7.0 + Composite 1.7.0 under one release id; in-place deferred",
    },
)

_PHASE0: Final[tuple[Phase0Decision, ...]] = (
    {
        "item": "п.1",
        "owner_issue": "#14011/#14012",
        "decision": (
            "V37 uses fresh-root qualification of both pairs with marker "
            "1.0.0→1.1.0; V31→V34 stays historical isolated rehearsal; "
            "in-place migrator for V37 is deferred"
        ),
        "verified_by": "target_v37_migration_matrix + resolve_target_migration_transition",
    },
    {
        "item": "п.6",
        "owner_issue": "#14024",
        "decision": (
            "Composite 1.7 partial-pair recovery, historical replay gates, "
            "and missing target.yaml fail-closed routes are owned by #14024; "
            "fresh-root cutover rehearses stop-writers → switch config → "
            "switch both pairs → rollback without manual path edits"
        ),
        "verified_by": "cutover journal + composite_target_pair_recovery handoff",
    },
)


def target_v37_migration_matrix() -> tuple[MatrixRow, ...]:
    """Return the audit-v8 V30…V37 mode matrix."""
    return _MATRIX


def phase0_decisions() -> tuple[Phase0Decision, ...]:
    """Return the Phase 0 п.1/п.6 decisions bound to this qualification."""
    return _PHASE0


def assert_v37_not_migrator_transition(source: str, destination: str) -> None:
    """Refuse treating V37 as an in-place migrator destination."""
    if destination != "V37":
        return
    raise ValueError(
        "V37 is not an in-place migrator destination; use fresh-root "
        "qualification for standalone 3.7.0 and Composite 1.7.0 "
        f"(refused {source}->{destination})"
    )


def assert_migrator_matrix_unchanged() -> None:
    """Prove the acting migrator still only executes the documented pairs."""
    for source, destination in (("V30", "V31"), ("V31", "V31")):
        resolve_target_migration_transition(source, destination)
    for source, destination in (("V31", "V33"), ("V32", "V33")):
        resolve_target_migration_transition(
            source, destination, isolated_rehearsal=True
        )
    resolve_target_migration_transition("V31", "V34", isolated_rehearsal=True)
    for source in ("V30", "V35", "V36", "V37"):
        try:
            resolve_target_migration_transition(source, "V37", isolated_rehearsal=True)
        except ValueError:
            continue
        raise AssertionError(f"migrator unexpectedly accepts {source}->V37")


def audit_v8_qualification_deltas() -> tuple[str, ...]:
    """Document qualification parameter changes introduced by audit v8."""
    return (
        "Require current Target V37 qualification (3.7.0 / 1.7.0), not only historical V36",
        "Attest fresh-root transition with marker 1.0.0→1.1.0 for both pairs",
        "Keep V36 isolation; do not reuse a V36 occurrence as a V37 destination",
        "Record rehearsal Go/No-Go separately from operational cutover #14025",
        "Include Phase 0 п.1/п.6 matrix decisions before operator cutover rehearsal",
        "Require XLSX readback against the selected Delta version, including v0",
        "RF-113: pin registry/dictionary/identity/rules/receipt hashes in candidate baselines",
        "RF-113: dual independent admissions and two recovery rehearsals before owner cutover",
    )


__all__ = [
    "ARTIFACT",
    "COMPOSITE_GOLD_CONTRACT",
    "INSTRUCTION_VERSION",
    "LEGACY_MARKER",
    "REQUIRED_MARKER",
    "SCHEMA_VERSION",
    "STANDALONE_CONTRACT",
    "CutoverJournal",
    "CutoverPhase",
    "DestinationPair",
    "FreshRootBaseline",
    "LayerName",
    "MatrixRow",
    "Phase0Decision",
    "ReleasePins",
    "TableBaseline",
    "TableOwner",
    "assert_migrator_matrix_unchanged",
    "assert_v37_not_migrator_transition",
    "audit_v8_qualification_deltas",
    "phase0_decisions",
    "target_v37_migration_matrix",
]
