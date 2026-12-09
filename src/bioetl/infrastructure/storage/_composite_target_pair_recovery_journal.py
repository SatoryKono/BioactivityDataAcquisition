"""Journal, path, and Delta commit helpers for Composite Target 1.7 pair recovery."""

from __future__ import annotations

import errno
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from itertools import combinations
from pathlib import Path
from typing import Literal

import orjson
from deltalake import DeltaTable
from deltalake.exceptions import DeltaError

from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
from bioetl.infrastructure.export.csv_exporter import CsvExporter
from bioetl.infrastructure.export.csv_exporter_pair_ops import raw_csv_path
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from iuphar_target_class.stage0.io import canonical_json_bytes

PAIR_RECOVERY_ARTIFACT = "bioetl_composite_target_pair_recovery"
PAIR_RECOVERY_SCHEMA_VERSION = 1
JOURNAL_NAME = "journal.json"
QUARANTINE_SILVER_DIR = "quarantined-silver"
_MAINTENANCE_OPERATIONS: frozenset[str] = frozenset(
    {"VACUUM START", "VACUUM END", "OPTIMIZE"}
)

RecoveryStrategy = Literal[
    "quarantine_initial_silver",
    "restore_silver_previous_version",
]


@dataclass(frozen=True, slots=True)
class RecoveryContext:
    """Locked recovery targets and expected transaction metadata."""

    silver: Path
    gold: Path
    silver_table: str
    gold_table: str
    recovery_dir: Path
    journal_path: Path
    run_id: str
    attempt_id: str
    seal_digest: str
    gold_contract_version: str
    silver_meta: MergedTransactionMetadata
    gold_meta: MergedTransactionMetadata


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    """Validated rollback strategy for an interrupted composite pair."""

    strategy: RecoveryStrategy
    silver_version_before: int
    gold_version_before: int | None
    backup_silver_path: Path | None


def validate_paths(
    silver_path: Path, gold_path: Path, recovery_root: Path
) -> tuple[Path, Path, Path]:
    """Resolve and enforce disjoint, symlink-free recovery paths."""
    for path in (silver_path, gold_path, recovery_root):
        if any(c.is_symlink() or c.is_junction() for c in (path, *path.parents)):
            raise ValueError(
                f"composite pair recovery refuses symlink/junction: {path}"
            )
    resolved = (silver_path.resolve(), gold_path.resolve(), recovery_root.resolve())
    for left, right in combinations(resolved, 2):
        if left.is_relative_to(right) or right.is_relative_to(left):
            raise ValueError(
                "composite pair recovery requires disjoint silver, gold, and recovery paths"
            )
    return resolved


def is_nonempty_path(path: Path) -> bool:
    """Return True when path exists as a file or non-empty directory."""
    if not path.exists():
        return False
    return any(path.iterdir()) if path.is_dir() else True


def open_delta(path: Path, *, layer: str) -> DeltaTable:
    """Open an existing Delta table or raise ValueError with layer context."""
    if not (path / "_delta_log").is_dir():
        raise ValueError(f"Composite target {layer} is not a Delta table: {path}")
    try:
        return DeltaTable(str(path))
    except DeltaError as error:
        raise ValueError(
            f"Composite target {layer} Delta log is unreadable: {error}"
        ) from error


def commit_by_version(table: DeltaTable, version: int) -> Mapping[str, object]:
    """Look up a specific Delta history commit entry by version."""
    for entry in table.history():
        if entry.get("version") == version:
            return entry
    raise ValueError(f"Delta history entry for version {version} is missing")


def _parse_version_token(raw: object) -> int | None:
    if type(raw) is int:
        return raw
    if isinstance(raw, str):
        try:
            return int(raw)
        except ValueError:
            return None
    return None


def _restored_target_version(entry: Mapping[str, object]) -> int | None:
    explicit = _parse_version_token(entry.get("restored_to_version"))
    if explicit is not None:
        return explicit
    params = entry.get("operationParameters")
    if isinstance(params, Mapping):
        return _parse_version_token(params.get("version"))
    return None


def resolve_effective_commit(table: DeltaTable, version: int) -> Mapping[str, object]:
    """Resolve maintenance/restore history entries to the underlying business commit."""
    by_version: dict[int, Mapping[str, object]] = {}
    for hist_entry in table.history():
        entry_version = hist_entry.get("version")
        if type(entry_version) is int:
            by_version[entry_version] = hist_entry
    current = version
    visited: set[int] = set()
    while current not in visited:
        visited.add(current)
        entry = by_version.get(current)
        if entry is None:
            raise ValueError(f"Delta history entry for version {current} is missing")
        op = entry.get("operation")
        if isinstance(op, str) and op in _MAINTENANCE_OPERATIONS and current > 0:
            current -= 1
            continue
        if op == "RESTORE":
            target = _restored_target_version(entry)
            if target is not None and 0 <= target < current:
                current = target
                continue
        return entry
    raise ValueError(f"Delta history cycle detected while resolving version {version}")


def commit_matches(
    entry: Mapping[str, object], expected: MergedTransactionMetadata
) -> bool:
    """Check whether a Delta commit carries all expected transaction fields."""
    return all(entry.get(key) == value for key, value in asdict(expected).items())


def is_matching_restore(
    entry: Mapping[str, object], *, seal_digest: str, target_version: int
) -> bool:
    """Return True if a Delta RESTORE commit matches this recovery attempt."""
    return (
        entry.get("operation") == "RESTORE"
        and entry.get("recovery_artifact") == PAIR_RECOVERY_ARTIFACT
        and entry.get("rolled_back_seal_digest") == seal_digest
        and entry.get("restored_to_version") == str(target_version)
    )


def write_journal(
    ctx: RecoveryContext,
    plan: RecoveryPlan,
    *,
    status: str,
    silver_version_after: int | None,
    gold_version_after: int | None,
    guard_verified: bool,
) -> None:
    """Atomically write canonical recovery journal JSON."""
    payload: dict[str, object] = {
        "artifact": PAIR_RECOVERY_ARTIFACT,
        "schema_version": PAIR_RECOVERY_SCHEMA_VERSION,
        "status": status,
        "strategy": plan.strategy,
        "run_id": ctx.run_id,
        "attempt_id": ctx.attempt_id,
        "seal_digest": ctx.seal_digest,
        "silver_path": str(ctx.silver),
        "gold_path": str(ctx.gold),
        "silver_table": ctx.silver_table,
        "gold_table": ctx.gold_table,
        "silver_version_before": plan.silver_version_before,
        "gold_version_before": plan.gold_version_before,
        "silver_version_after": silver_version_after,
        "gold_version_after": gold_version_after,
        "backup_silver_path": (
            str(plan.backup_silver_path)
            if plan.backup_silver_path is not None
            else None
        ),
        "guard_verified": guard_verified,
    }
    ctx.journal_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = ctx.journal_path.with_name(f"{ctx.journal_path.name}.tmp")
    tmp_path.write_bytes(canonical_json_bytes(payload))
    tmp_path.replace(ctx.journal_path)


def read_existing_journal(ctx: RecoveryContext) -> dict[str, object] | None:
    """Load an existing journal and verify it belongs to the same occurrence."""
    if not ctx.journal_path.exists():
        return None
    if ctx.journal_path.is_symlink() or not ctx.journal_path.is_file():
        raise ValueError("composite pair recovery journal path is invalid")
    data = orjson.loads(ctx.journal_path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("composite pair recovery journal must be a JSON object")
    expected = {
        "artifact": PAIR_RECOVERY_ARTIFACT,
        "schema_version": PAIR_RECOVERY_SCHEMA_VERSION,
        "run_id": ctx.run_id,
        "attempt_id": ctx.attempt_id,
        "seal_digest": ctx.seal_digest,
        "silver_path": str(ctx.silver),
        "gold_path": str(ctx.gold),
    }
    if any(data.get(key) != value for key, value in expected.items()):
        raise ValueError(
            "composite pair recovery journal belongs to a different occurrence"
        )
    return data


def plan_from_journal(journal: Mapping[str, object]) -> RecoveryPlan:
    """Reconstruct a validated RecoveryPlan from a persisted journal."""
    raw_strategy = journal.get("strategy")
    strategy: RecoveryStrategy
    if raw_strategy == "quarantine_initial_silver":
        strategy = "quarantine_initial_silver"
    elif raw_strategy == "restore_silver_previous_version":
        strategy = "restore_silver_previous_version"
    else:
        raise ValueError("composite pair recovery journal has unsupported strategy")
    silver_before = journal.get("silver_version_before")
    gold_before = journal.get("gold_version_before")
    backup = journal.get("backup_silver_path")
    if type(silver_before) is not int or silver_before < 0:
        raise ValueError(
            "composite pair recovery journal has invalid silver_version_before"
        )
    if gold_before is not None and (type(gold_before) is not int or gold_before < 0):
        raise ValueError(
            "composite pair recovery journal has invalid gold_version_before"
        )
    return RecoveryPlan(
        strategy=strategy,
        silver_version_before=silver_before,
        gold_version_before=gold_before,
        backup_silver_path=Path(backup) if isinstance(backup, str) else None,
    )


def ensure_same_filesystem(source: Path, target_dir: Path) -> None:
    """Fail closed when source and target_dir reside on different filesystems."""
    probe = target_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if source.stat().st_dev != probe.stat().st_dev:
        raise ValueError(
            "composite pair quarantine requires recovery_root on the same filesystem "
            "as silver_path"
        )


def atomic_quarantine_rename(source: Path, destination: Path) -> None:
    """Atomically move a path into recovery_root without cross-filesystem copy fallback."""
    if destination.exists():
        raise ValueError(f"quarantine backup destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    ensure_same_filesystem(source, destination.parent)
    try:
        source.rename(destination)
    except OSError as error:
        if error.errno == errno.EXDEV:
            raise ValueError(
                "composite pair quarantine requires recovery_root on the same "
                "filesystem as silver_path"
            ) from error
        raise


def candidate_silver_csv_paths(silver: Path, silver_table: str) -> tuple[Path, ...]:
    """Return candidate published CSV paths associated with a Silver Delta destination."""
    candidates: list[Path] = [silver.with_name(f"{silver.name}.csv")]
    provider, separator, entity = silver_table.strip().partition("/")
    if (
        separator
        and provider
        and entity
        and silver.name == entity
        and silver.parent.name == provider
    ):
        layer_csv = silver.parent.parent / f"{provider}.{entity}.csv"
        if layer_csv not in candidates:
            candidates.append(layer_csv)
    return tuple(candidates)


def quarantine_silver_csv_exports(ctx: RecoveryContext) -> None:
    """Move abandoned Silver CSV exports and .raw sidecars into recovery_root."""
    for csv_path in candidate_silver_csv_paths(ctx.silver, ctx.silver_table):
        raw_path = raw_csv_path(csv_path)
        backup_csv = ctx.recovery_dir / f"quarantined-{csv_path.name}"
        backup_raw = raw_csv_path(backup_csv)
        for src, dst in ((csv_path, backup_csv), (raw_path, backup_raw)):
            if src.exists():
                atomic_quarantine_rename(src, dst)


def reconcile_restored_silver_csv(ctx: RecoveryContext) -> None:
    """Re-export existing Silver CSV/.raw sidecars from the restored Silver Delta table."""
    existing = [
        csv_path
        for csv_path in candidate_silver_csv_paths(ctx.silver, ctx.silver_table)
        if csv_path.exists() or raw_csv_path(csv_path).exists()
    ]
    if not existing:
        return
    restored_table = open_delta(ctx.silver, layer="Silver").to_pyarrow_table()
    logger = NoOpLogger()
    for csv_path in existing:
        CsvExporter(base_path=str(csv_path.parent), logger=logger).export_table(
            restored_table, str(csv_path)
        )
