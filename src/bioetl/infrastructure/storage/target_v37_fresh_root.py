"""Fresh-root qualification and cutover rehearsal for Target V37 (#14011).

Audit v8 Phase 0 п.1: the live migrator does not execute a V*→V37 transition.
Standalone ``3.7.0`` and Composite Gold ``1.7.0`` with marker ``1.1.0`` are
built in a disjoint fresh root, verified, then activated by switching the
operational config and data roots together. In-place migrator support stays
deferred until an owner names exact pairs and contracts.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Final, Literal, NotRequired, TypedDict

from deltalake import DeltaTable

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.infrastructure.storage.atomic import atomic_write_bytes
from bioetl.infrastructure.storage.target_classification_migration_state import (
    resolve_target_migration_transition,
)

ARTIFACT: Final = "bioetl_target_v37_fresh_root_cutover_v1"
SCHEMA_VERSION: Final = 1
INSTRUCTION_VERSION: Final = "1.0.0"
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
    row_count: int | None
    marker: str | None
    path_sha256: str


class FreshRootBaseline(TypedDict):
    artifact: str
    schema_version: int
    instruction_version: str
    release_id: str
    config_root: str
    data_root: str
    standalone_contract: str
    composite_gold_contract: str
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


def destination_pairs(data_root: Path) -> tuple[DestinationPair, DestinationPair]:
    """Resolve the four Target destinations under a data root."""
    output = data_root / "output"
    return (
        DestinationPair(
            "chembl",
            output / "silver" / "chembl" / "target",
            output / "gold" / "chembl" / "target",
        ),
        DestinationPair(
            "composite",
            output / "silver" / "composite" / "target",
            output / "gold" / "composite" / "target",
        ),
    )


def _path_digest(path: Path) -> str:
    if not path.exists():
        return sha256(b"").hexdigest()
    payload = b"\n".join(
        sorted(
            relative.as_posix().encode()
            for relative in path.rglob("*")
            if relative.is_file()
        )
    )
    return sha256(payload).hexdigest()


def _read_marker(table: DeltaTable) -> str | None:
    """Return the V37 marker when present; legacy schemas without it yield None."""
    names = frozenset(field.name for field in table.schema().fields)
    if EFFECTIVE_SUBCLASS_MARKER not in names:
        return None
    frame = table.to_pyarrow_table(columns=[EFFECTIVE_SUBCLASS_MARKER])
    if frame.num_rows == 0:
        return None
    values = {
        None if value is None else str(value)
        for value in frame.column(EFFECTIVE_SUBCLASS_MARKER).to_pylist()
    }
    if len(values) != 1:
        return None
    return next(iter(values))


def inspect_table(path: Path, *, owner: TableOwner, layer: LayerName) -> TableBaseline:
    """Read Delta identity for one destination without mutating it."""
    baseline: TableBaseline = {
        "owner": owner,
        "layer": layer,
        "path": str(path),
        "exists": path.exists(),
        "delta_version": None,
        "row_count": None,
        "marker": None,
        "path_sha256": _path_digest(path),
    }
    if not path.exists():
        return baseline
    table = DeltaTable(str(path))
    baseline["delta_version"] = int(table.version())
    baseline["row_count"] = int(table.to_pyarrow_table().num_rows)
    baseline["marker"] = _read_marker(table)
    return baseline


def capture_baseline(
    *,
    release_id: str,
    config_root: Path,
    data_root: Path,
) -> FreshRootBaseline:
    """Capture a read-only baseline of the four Target destinations."""
    if not release_id.strip():
        raise ValueError("release_id is required")
    tables: list[TableBaseline] = []
    for pair in destination_pairs(data_root):
        tables.append(inspect_table(pair.silver, owner=pair.owner, layer="silver"))
        tables.append(inspect_table(pair.gold, owner=pair.owner, layer="gold"))
    return {
        "artifact": ARTIFACT,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "release_id": release_id,
        "config_root": str(config_root.resolve()),
        "data_root": str(data_root.resolve()),
        "standalone_contract": STANDALONE_CONTRACT,
        "composite_gold_contract": COMPOSITE_GOLD_CONTRACT,
        "required_marker": REQUIRED_MARKER,
        "legacy_marker": LEGACY_MARKER,
        "tables": tables,
    }


def require_candidate_ready(baseline: FreshRootBaseline) -> None:
    """Fail closed unless all four destinations carry marker 1.1.0 and Delta ≥ 0."""
    if len(baseline["tables"]) != 4:
        raise ValueError("candidate baseline must cover four destinations")
    for table in baseline["tables"]:
        if not table["exists"]:
            raise ValueError(f"candidate table missing: {table['path']}")
        if table["delta_version"] is None or table["delta_version"] < 0:
            raise ValueError(f"candidate Delta version missing: {table['path']}")
        if table["marker"] != REQUIRED_MARKER:
            raise ValueError(
                "candidate requires "
                f"{EFFECTIVE_SUBCLASS_MARKER}={REQUIRED_MARKER}; "
                f"got {table['marker']!r} at {table['path']}"
            )
        if table["row_count"] is None or table["row_count"] < 1:
            raise ValueError(f"candidate table is empty: {table['path']}")


def require_legacy_rollback_ready(baseline: FreshRootBaseline) -> None:
    """Require the legacy root to remain intact for coordinated rollback."""
    if len(baseline["tables"]) != 4:
        raise ValueError("legacy baseline must cover four destinations")
    present = sum(1 for table in baseline["tables"] if table["exists"])
    if present == 0:
        raise ValueError("legacy root has no Target tables for rollback")


def _journal_path(occurrence_root: Path) -> Path:
    return occurrence_root / "cutover-journal.json"


def _active_binding_path(occurrence_root: Path) -> Path:
    return occurrence_root / "active-deployment.json"


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    atomic_write_bytes(
        path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode()
    )


def _read_journal(occurrence_root: Path) -> CutoverJournal:
    path = _journal_path(occurrence_root)
    if not path.is_file():
        raise ValueError("cutover journal is missing")
    document = json.loads(path.read_bytes())
    if (
        not isinstance(document, dict)
        or document.get("artifact") != ARTIFACT
        or document.get("schema_version") != SCHEMA_VERSION
    ):
        raise ValueError("cutover journal artifact mismatch")
    return document  # type: ignore[return-value]


def _publish_active(
    occurrence_root: Path, *, config_root: Path, data_root: Path, release_id: str
) -> None:
    _write_json(
        _active_binding_path(occurrence_root),
        {
            "artifact": ARTIFACT,
            "schema_version": SCHEMA_VERSION,
            "instruction_version": INSTRUCTION_VERSION,
            "release_id": release_id,
            "config_root": str(config_root.resolve()),
            "data_root": str(data_root.resolve()),
        },
    )


def begin_cutover(
    *,
    occurrence_root: Path,
    release_id: str,
    legacy_config_root: Path,
    legacy_data_root: Path,
    candidate_config_root: Path,
    candidate_data_root: Path,
) -> CutoverJournal:
    """Start a journalled fresh-root cutover rehearsal under one occurrence."""
    occurrence_root.mkdir(parents=True, exist_ok=True)
    if _journal_path(occurrence_root).exists():
        raise ValueError("cutover occurrence already has a journal")
    legacy = capture_baseline(
        release_id=release_id,
        config_root=legacy_config_root,
        data_root=legacy_data_root,
    )
    candidate = capture_baseline(
        release_id=release_id,
        config_root=candidate_config_root,
        data_root=candidate_data_root,
    )
    require_legacy_rollback_ready(legacy)
    require_candidate_ready(candidate)
    journal: CutoverJournal = {
        "artifact": ARTIFACT,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "phase": "baseline",
        "release_id": release_id,
        "occurrence_root": str(occurrence_root.resolve()),
        "legacy_config_root": str(legacy_config_root.resolve()),
        "legacy_data_root": str(legacy_data_root.resolve()),
        "candidate_config_root": str(candidate_config_root.resolve()),
        "candidate_data_root": str(candidate_data_root.resolve()),
        "active_config_root": str(legacy_config_root.resolve()),
        "active_data_root": str(legacy_data_root.resolve()),
        "legacy_baseline": legacy,
        "candidate_baseline": candidate,
        "writers_stopped": False,
    }
    _write_json(_journal_path(occurrence_root), journal)
    _publish_active(
        occurrence_root,
        config_root=legacy_config_root,
        data_root=legacy_data_root,
        release_id=release_id,
    )
    return journal


def mark_writers_stopped(occurrence_root: Path) -> CutoverJournal:
    """Record that Target writers are stopped before pointer changes."""
    journal = _read_journal(occurrence_root)
    if journal["phase"] not in {"baseline", "writers_stopped"}:
        raise ValueError("writers_stopped applies only before pointer switches")
    journal["writers_stopped"] = True
    journal["phase"] = "writers_stopped"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def switch_configuration(occurrence_root: Path) -> CutoverJournal:
    """Switch the active config root to the candidate after writers stop."""
    journal = _read_journal(occurrence_root)
    if not journal["writers_stopped"]:
        raise ValueError("stop writers before switching configuration")
    if journal["phase"] not in {"writers_stopped", "switching_config"}:
        raise ValueError("configuration switch is out of order")
    journal["phase"] = "switching_config"
    journal["active_config_root"] = journal["candidate_config_root"]
    _write_json(_journal_path(occurrence_root), journal)
    _publish_active(
        occurrence_root,
        config_root=Path(journal["active_config_root"]),
        data_root=Path(journal["active_data_root"]),
        release_id=journal["release_id"],
    )
    return journal


def switch_tables(occurrence_root: Path) -> CutoverJournal:
    """Switch both Silver/Gold pairs by publishing the candidate data root.

    Keep ``switching_tables`` until ``active-deployment.json`` is published so an
    interrupted process can retry the same command without manual edits.
    """
    journal = _read_journal(occurrence_root)
    if journal["phase"] not in {"switching_config", "switching_tables"}:
        raise ValueError("table switch requires the configuration switch first")
    journal["phase"] = "switching_tables"
    journal["active_data_root"] = journal["candidate_data_root"]
    _write_json(_journal_path(occurrence_root), journal)
    _publish_active(
        occurrence_root,
        config_root=Path(journal["active_config_root"]),
        data_root=Path(journal["active_data_root"]),
        release_id=journal["release_id"],
    )
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "switching_tables":
        raise ValueError("table switch interrupted before activation")
    journal["phase"] = "active"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def interrupt_cutover(occurrence_root: Path, *, after: CutoverPhase) -> CutoverJournal:
    """Record an operator interrupt between cutover steps for recovery drills."""
    journal = _read_journal(occurrence_root)
    if after not in {"switching_config", "switching_tables", "active"}:
        raise ValueError("interrupt is only meaningful after a pointer step")
    if journal["phase"] not in {
        after,
        "active",
        "switching_config",
        "switching_tables",
    }:
        raise ValueError("interrupt phase does not match the journal")
    journal["interrupted_after"] = after
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def rollback_cutover(occurrence_root: Path) -> CutoverJournal:
    """Restore legacy config and data roots from the journal without manual edits."""
    journal = _read_journal(occurrence_root)
    if not journal["writers_stopped"]:
        raise ValueError("stop writers before rollback")
    if journal["phase"] == "rolled_back":
        return journal
    journal["phase"] = "rolling_back"
    journal["active_config_root"] = journal["legacy_config_root"]
    journal["active_data_root"] = journal["legacy_data_root"]
    journal.pop("interrupted_after", None)
    _write_json(_journal_path(occurrence_root), journal)
    _publish_active(
        occurrence_root,
        config_root=Path(journal["active_config_root"]),
        data_root=Path(journal["active_data_root"]),
        release_id=journal["release_id"],
    )
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "rolling_back":
        raise ValueError("rollback interrupted before completion")
    journal["phase"] = "rolled_back"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def read_active_binding(occurrence_root: Path) -> dict[str, object]:
    """Return the published active deployment binding."""
    path = _active_binding_path(occurrence_root)
    if not path.is_file():
        raise ValueError("active deployment binding is missing")
    document = json.loads(path.read_bytes())
    if not isinstance(document, dict):
        raise ValueError("active deployment binding must be an object")
    return document


def audit_v8_qualification_deltas() -> tuple[str, ...]:
    """Document qualification parameter changes introduced by audit v8."""
    return (
        "Require current Target V37 qualification (3.7.0 / 1.7.0), not only historical V36",
        "Attest fresh-root transition with marker 1.0.0→1.1.0 for both pairs",
        "Keep V36 isolation; do not reuse a V36 occurrence as a V37 destination",
        "Record rehearsal Go/No-Go separately from operational cutover #14025",
        "Include Phase 0 п.1/п.6 matrix decisions before operator cutover rehearsal",
        "Require XLSX readback against the selected Delta version, including v0",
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
    "DestinationPair",
    "FreshRootBaseline",
    "MatrixRow",
    "Phase0Decision",
    "TableBaseline",
    "assert_migrator_matrix_unchanged",
    "assert_v37_not_migrator_transition",
    "audit_v8_qualification_deltas",
    "begin_cutover",
    "capture_baseline",
    "destination_pairs",
    "inspect_table",
    "interrupt_cutover",
    "mark_writers_stopped",
    "phase0_decisions",
    "read_active_binding",
    "require_candidate_ready",
    "require_legacy_rollback_ready",
    "rollback_cutover",
    "switch_configuration",
    "switch_tables",
    "target_v37_migration_matrix",
]
