"""Journal, path, and Delta commit helpers for Composite Target 1.7 pair recovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from itertools import combinations
from pathlib import Path
from typing import Literal

import meteorjson as orjson
from deltalake import DeltaTable
from deltalake.exceptions import DeltaError

from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
from bioetl.infrastructure.export.csv_exporter import CsvExporter
from bioetl.infrastructure.export.csv_exporter_pair_ops import raw_csv_path
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.atomic import AtomicWriteError, atomic_write_bytes
from bioetl.infrastructure.storage.target_classification_table import open_target_table
from bioetl.infrastructure.storage.target_contract_transition import (
    assert_existing_composite_target_schema,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

PAIR_RECOVERY_ARTIFACT = "bioetl_composite_target_pair_recovery"
PAIR_RECOVERY_SCHEMA_VERSION = 1
JOURNAL_NAME = "journal.json"
_MAINTENANCE_OPERATIONS: frozenset[str] = frozenset(
    {"VACUUM START", "VACUUM END", "OPTIMIZE"}
)

RecoveryStrategy = Literal["restore_silver_previous_version"]


@dataclass(frozen=True, slots=True)
class RecoveryContext:
    """Locked recovery targets and expected transaction metadata."""

    silver: Path
    gold: Path
    silver_table: str
    gold_table: str
    journal_path: Path
    run_id: str
    attempt_id: str
    seal_digest: str
    gold_contract_version: str
    silver_meta: MergedTransactionMetadata
    gold_meta: MergedTransactionMetadata
    operational_scope_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    """Validated rollback strategy for an interrupted composite pair."""

    strategy: RecoveryStrategy
    silver_version_before: int
    gold_version_before: int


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


def assert_prior_pair_history(
    silver: DeltaTable, gold: DeltaTable, plan: RecoveryPlan
) -> None:
    """Verify the prior effective Silver and Gold commits at their pinned versions."""
    prior_silver = resolve_effective_commit(silver, plan.silver_version_before - 1)
    effective_gold = resolve_effective_commit(gold, plan.gold_version_before)
    prior_digest = prior_silver.get("seal_digest")
    gold_digest = effective_gold.get("seal_digest")
    if not all(
        isinstance(digest, str) and digest for digest in (prior_digest, gold_digest)
    ):
        raise ValueError(
            "cannot verify prior Silver/Gold pair identity without seal_digest; manual reconciliation required"
        )
    if prior_digest != gold_digest:
        raise ValueError("prior Silver commit does not match current Gold commit")


def verify_restore_target(ctx: RecoveryContext, plan: RecoveryPlan) -> None:
    """Inspect the proposed historical Silver snapshot before journal or restore writes."""
    version = plan.silver_version_before - 1
    opened = open_target_table(ctx.silver, version=version)
    if opened is None:
        raise ValueError("historical Silver restore target is missing")
    assert_existing_composite_target_schema(opened.fields, ctx.gold_contract_version)
    opened.validate_composite_projection_version(ctx.gold_contract_version)
    if ctx.gold_contract_version == "2.0.0":
        try:
            current = DeltaTable(str(ctx.silver))
            prior = DeltaTable(str(ctx.silver), version=version)
        except DeltaError as exc:
            raise ValueError(
                "historical Silver restore target cannot be verified"
            ) from exc
        if (
            current.metadata().id != prior.metadata().id
            or current.schema().to_json() != prior.schema().to_json()
        ):
            raise ValueError("V40 historical Silver restore target UUID/schema differs")


def verify_restored_pair(
    ctx: RecoveryContext, plan: RecoveryPlan, silver_after: int, gold_after: int
) -> None:
    """Prove an actual matching RESTORE and prior pair before abandoning evidence."""
    if (
        silver_after != plan.silver_version_before + 1
        or gold_after != plan.gold_version_before
    ):
        raise ValueError(
            "recovered journal versions do not identify the expected restore"
        )
    silver = open_delta(ctx.silver, layer="Silver")
    gold = open_delta(ctx.gold, layer="Gold")
    if silver.version() < silver_after or gold.version() < gold_after:
        raise ValueError("recovered journal points to a missing Delta version")
    assert_prior_pair_history(silver, gold, plan)
    verify_restore_target(ctx, plan)
    failed = commit_by_version(silver, plan.silver_version_before)
    restored = commit_by_version(silver, silver_after)
    if (
        not commit_matches(failed, ctx.silver_meta)
        or not is_matching_restore(
            restored,
            seal_digest=ctx.seal_digest,
            target_version=plan.silver_version_before - 1,
        )
        or restored.get("rolled_back_run_id") != ctx.run_id
        or restored.get("rolled_back_attempt_id") != ctx.attempt_id
    ):
        raise ValueError("recovered journal does not match an actual restore commit")
    try:
        prior_silver = DeltaTable(
            str(ctx.silver), version=plan.silver_version_before - 1
        )
        restored_silver = DeltaTable(str(ctx.silver), version=silver_after)
        prior_gold = DeltaTable(str(ctx.gold), version=gold_after)
    except DeltaError as exc:
        raise ValueError(
            "recovered journal snapshot history cannot be verified"
        ) from exc
    if (
        silver.metadata().id != restored_silver.metadata().id
        or restored_silver.metadata().id != prior_silver.metadata().id
        or restored_silver.schema().to_json() != prior_silver.schema().to_json()
        or set(restored_silver.file_uris()) != set(prior_silver.file_uris())
        or gold.metadata().id != prior_gold.metadata().id
    ):
        raise ValueError(
            "recovered journal Delta identity/schema/files differ from the prior pair"
        )


def verified_recovered_versions(
    ctx: RecoveryContext, plan: RecoveryPlan, journal: Mapping[str, object]
) -> tuple[int, int]:
    """Do not trust a recovered status without both the recorded and physical proof."""
    silver_after, gold_after = (
        journal.get("silver_version_after"),
        journal.get("gold_version_after"),
    )
    if (
        journal.get("guard_verified") is not True
        or type(silver_after) is not int
        or type(gold_after) is not int
    ):
        raise ValueError("recovered journal lacks verified restore versions")
    verify_restored_pair(ctx, plan, silver_after, gold_after)
    return silver_after, gold_after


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
        "backup_silver_path": None,
        "guard_verified": guard_verified,
    }
    if ctx.gold_contract_version == "2.0.0":
        payload.update(
            gold_contract_version=ctx.gold_contract_version,
            operational_scope_sha256=ctx.operational_scope_sha256,
        )
    _require_journal_paths(ctx.journal_path)
    try:
        atomic_write_bytes(ctx.journal_path, canonical_json_bytes(payload))
    except AtomicWriteError as exc:
        raise OSError(str(exc)) from exc


def _require_journal_paths(path: Path) -> None:
    """Refuse redirected journal files, including the historical fixed temp leaf."""
    for leaf in (path, path.with_name(f"{path.name}.tmp")):
        if any(
            part.is_symlink() or part.is_junction() for part in (leaf, *leaf.parents)
        ) or (leaf.exists() and not leaf.is_file()):
            raise ValueError(
                "composite pair recovery journal path is invalid or redirected"
            )


def read_existing_journal(ctx: RecoveryContext) -> dict[str, object] | None:
    """Load an existing journal and verify it belongs to the same occurrence."""
    _require_journal_paths(ctx.journal_path)
    if not ctx.journal_path.exists():
        return None
    if ctx.gold_contract_version == "2.0.0":
        from bioetl.infrastructure.storage.target_v40_operational_receipt import (
            _strict_json,
        )

        data = _strict_json(ctx.journal_path.read_bytes())
    else:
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
    if ctx.gold_contract_version == "2.0.0":
        expected.update(
            gold_contract_version=ctx.gold_contract_version,
            operational_scope_sha256=ctx.operational_scope_sha256,
            silver_table=ctx.silver_table,
            gold_table=ctx.gold_table,
        )
        if not set(expected) <= set(data):
            raise ValueError("V40 composite recovery journal is missing scope pins")
    elif "gold_contract_version" in data or "operational_scope_sha256" in data:
        raise ValueError("V37 recovery cannot reuse a scoped V40 journal")
    if any(data.get(key) != value for key, value in expected.items()):
        raise ValueError(
            "composite pair recovery journal belongs to a different occurrence"
        )
    return data


def plan_from_journal(journal: Mapping[str, object]) -> RecoveryPlan:
    """Reconstruct a validated RecoveryPlan from a persisted journal."""
    raw_strategy = journal.get("strategy")
    if raw_strategy == "quarantine_initial_silver":
        raise ValueError(
            "historical quarantine journal requires manual reconciliation; "
            "retry from a new isolated root"
        )
    if raw_strategy != "restore_silver_previous_version":
        raise ValueError("composite pair recovery journal has unsupported strategy")
    silver_before = journal.get("silver_version_before")
    gold_before = journal.get("gold_version_before")
    if type(silver_before) is not int or silver_before < 1:
        raise ValueError(
            "composite pair recovery journal has invalid silver_version_before"
        )
    if type(gold_before) is not int or gold_before < 0:
        raise ValueError(
            "composite pair recovery journal has invalid gold_version_before"
        )
    return RecoveryPlan(
        strategy="restore_silver_previous_version",
        silver_version_before=silver_before,
        gold_version_before=gold_before,
    )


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
