"""Journalled recovery for an interrupted Composite Target 1.7 Silver/Gold write."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from deltalake import CommitProperties

from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.adapters.iuphar.evidence_abandon import (
    abandon_uncommitted_attempt,
    sealed_digest,
)
from bioetl.infrastructure.storage._composite_target_pair_recovery_journal import (
    JOURNAL_NAME,
    PAIR_RECOVERY_ARTIFACT,
    PAIR_RECOVERY_SCHEMA_VERSION,
    QUARANTINE_SILVER_DIR,
    RecoveryContext,
    RecoveryPlan,
    RecoveryStrategy,
    atomic_quarantine_rename,
    commit_by_version,
    commit_matches,
    ensure_same_filesystem,
    is_matching_restore,
    is_nonempty_path,
    open_delta,
    plan_from_journal,
    quarantine_silver_csv_exports,
    read_existing_journal,
    reconcile_restored_silver_csv,
    resolve_effective_commit,
    validate_paths,
    write_journal,
)
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
)


@dataclass(frozen=True, slots=True)
class CompositeTargetPairRecoveryResult:
    """Verified outcome of rolling back a partial Composite Target 1.7 pair."""

    status: Literal["recovered"]
    strategy: RecoveryStrategy
    run_id: str
    attempt_id: str
    seal_digest: str
    silver_version_before: int
    gold_version_before: int | None
    silver_version_after: int | None
    gold_version_after: int | None
    journal_path: Path
    backup_silver_path: Path | None


def _plan_recovery(ctx: RecoveryContext) -> RecoveryPlan:
    # Обычный writer всегда сначала публикует Silver, затем Gold.
    if not is_nonempty_path(ctx.silver):
        raise ValueError(
            "Composite target Silver destination is missing; nothing to roll back"
        )
    silver_dt = open_delta(ctx.silver, layer="Silver")
    silver_version = silver_dt.version()
    latest_silver = commit_by_version(silver_dt, silver_version)
    if not commit_matches(latest_silver, ctx.silver_meta):
        raise ValueError("Silver latest commit does not match the failed attempt")

    if not is_nonempty_path(ctx.gold):
        if silver_version != 0:
            raise ValueError(
                "cannot quarantine multi-version Silver table when Gold is missing"
            )
        ensure_same_filesystem(ctx.silver, ctx.recovery_dir)
        return RecoveryPlan(
            strategy="quarantine_initial_silver",
            silver_version_before=0,
            gold_version_before=None,
            backup_silver_path=ctx.recovery_dir / QUARANTINE_SILVER_DIR,
        )

    gold_dt = open_delta(ctx.gold, layer="Gold")
    gold_version = gold_dt.version()
    effective_gold = resolve_effective_commit(gold_dt, gold_version)
    if commit_matches(effective_gold, ctx.gold_meta):
        raise ValueError(
            "both Silver and Gold commits are established; use recover_verified_run"
        )
    if silver_version < 1:
        raise ValueError(
            "cannot restore Silver version 0 while Gold already exists; "
            "manual reconciliation required"
        )
    prior_silver = resolve_effective_commit(silver_dt, silver_version - 1)
    prior_digest = prior_silver.get("seal_digest")
    gold_digest = effective_gold.get("seal_digest")
    if (
        not isinstance(prior_digest, str)
        or not prior_digest
        or not isinstance(gold_digest, str)
        or not gold_digest
    ):
        raise ValueError(
            "cannot verify prior Silver/Gold pair identity without seal_digest; "
            "manual reconciliation required"
        )
    if prior_digest != gold_digest:
        raise ValueError("prior Silver commit does not match current Gold commit")
    return RecoveryPlan(
        strategy="restore_silver_previous_version",
        silver_version_before=silver_version,
        gold_version_before=gold_version,
        backup_silver_path=None,
    )


def _execute_quarantine(
    ctx: RecoveryContext, backup: Path
) -> tuple[int | None, int | None]:
    if is_nonempty_path(ctx.silver):
        if is_nonempty_path(ctx.gold):
            raise ValueError(
                "Gold destination exists; refusing to quarantine Silver on resume"
            )
        silver_dt = open_delta(ctx.silver, layer="Silver")
        silver_version = silver_dt.version()
        latest_silver = commit_by_version(silver_dt, silver_version)
        if silver_version != 0 or not commit_matches(latest_silver, ctx.silver_meta):
            raise ValueError("Silver changed before recovery quarantine could complete")
        atomic_quarantine_rename(ctx.silver, backup)
    else:
        # Повторный запуск после прерывания уже после переноса Silver в карантин.
        backup_dt = open_delta(backup, layer="quarantined Silver")
        latest_backup = commit_by_version(backup_dt, backup_dt.version())
        if not commit_matches(latest_backup, ctx.silver_meta):
            raise ValueError("quarantined Silver backup does not match failed attempt")
    quarantine_silver_csv_exports(ctx)
    return None, None


def _execute_restore(ctx: RecoveryContext, plan: RecoveryPlan) -> tuple[int, int]:
    target_version = plan.silver_version_before - 1
    silver_dt = open_delta(ctx.silver, layer="Silver")
    latest_silver = commit_by_version(silver_dt, silver_dt.version())
    if is_matching_restore(
        latest_silver, seal_digest=ctx.seal_digest, target_version=target_version
    ):
        reconcile_restored_silver_csv(ctx)
        return silver_dt.version(), open_delta(ctx.gold, layer="Gold").version()
    if silver_dt.version() != plan.silver_version_before or not commit_matches(
        latest_silver, ctx.silver_meta
    ):
        raise ValueError("Silver changed before recovery restore could complete")
    silver_dt.restore(
        target_version,
        commit_properties=CommitProperties(
            custom_metadata={
                "recovery_artifact": PAIR_RECOVERY_ARTIFACT,
                "rolled_back_run_id": ctx.run_id,
                "rolled_back_attempt_id": ctx.attempt_id,
                "rolled_back_seal_digest": ctx.seal_digest,
                "restored_to_version": str(target_version),
            }
        ),
    )
    reconcile_restored_silver_csv(ctx)
    return (
        open_delta(ctx.silver, layer="Silver").version(),
        open_delta(ctx.gold, layer="Gold").version(),
    )


def _verify_existing_pair_commits(
    silver_uri: str,
    gold_uri: str,
    *,
    silver: MergedTransactionMetadata,
    gold: MergedTransactionMetadata,
) -> bool:
    if not (
        (Path(silver_uri) / "_delta_log").is_dir()
        and (Path(gold_uri) / "_delta_log").is_dir()
    ):
        return False
    if verify_merged_commits(silver_uri, gold_uri, silver=silver, gold=gold):
        return True
    try:
        silver_dt = open_delta(Path(silver_uri), layer="Silver")
        gold_dt = open_delta(Path(gold_uri), layer="Gold")
        effective_silver = resolve_effective_commit(silver_dt, silver_dt.version())
        effective_gold = resolve_effective_commit(gold_dt, gold_dt.version())
    except ValueError:
        return False
    return commit_matches(effective_silver, silver) and commit_matches(
        effective_gold, gold
    )


def _verify_and_close(
    ctx: RecoveryContext,
    evidence_store: LocalTargetClassificationEvidenceStore,
) -> None:
    assert_composite_target_table_compatibility(
        silver_path=ctx.silver,
        gold_path=ctx.gold,
        gold_contract_version=ctx.gold_contract_version,
    )
    abandon_uncommitted_attempt(
        evidence_store,
        run_id=ctx.run_id,
        attempt_id=ctx.attempt_id,
        targets=MergedTransactionTargets(
            silver_uri=str(ctx.silver),
            gold_uri=str(ctx.gold),
            silver_table=ctx.silver_table,
            gold_table=ctx.gold_table,
        ),
        verify=_verify_existing_pair_commits,
        acquire_pair_lock=False,
    )


def _build_result(
    ctx: RecoveryContext,
    plan: RecoveryPlan,
    *,
    silver_after: int | None,
    gold_after: int | None,
) -> CompositeTargetPairRecoveryResult:
    return CompositeTargetPairRecoveryResult(
        status="recovered",
        strategy=plan.strategy,
        run_id=ctx.run_id,
        attempt_id=ctx.attempt_id,
        seal_digest=ctx.seal_digest,
        silver_version_before=plan.silver_version_before,
        gold_version_before=plan.gold_version_before,
        silver_version_after=silver_after,
        gold_version_after=gold_after,
        journal_path=ctx.journal_path,
        backup_silver_path=plan.backup_silver_path,
    )


def _resolve_plan(
    ctx: RecoveryContext, existing: Mapping[str, object] | None
) -> RecoveryPlan:
    if existing is not None:
        if existing.get("status") != "rolling_back":
            raise ValueError("composite pair recovery journal has unexpected status")
        return plan_from_journal(existing)
    plan = _plan_recovery(ctx)
    write_journal(
        ctx,
        plan,
        status="rolling_back",
        silver_version_after=None,
        gold_version_after=None,
        guard_verified=False,
    )
    return plan


def recover_composite_target_pair(
    *,
    silver_path: Path,
    gold_path: Path,
    silver_table: str,
    gold_table: str,
    evidence_store: LocalTargetClassificationEvidenceStore,
    run_id: str,
    attempt_id: str,
    recovery_root: Path,
    gold_contract_version: str = "1.7.0",
) -> CompositeTargetPairRecoveryResult:
    """Roll back a partial Composite Target 1.7 pair under the merged write pair lock."""
    if gold_contract_version != "1.7.0":
        raise ValueError(
            "composite pair recovery supports gold_contract_version 1.7.0 only"
        )
    silver, gold, recovery_dir = validate_paths(silver_path, gold_path, recovery_root)
    expected_targets = MergedTransactionTargets(
        silver_uri=str(silver),
        gold_uri=str(gold),
        silver_table=silver_table,
        gold_table=gold_table,
    )
    with merged_write_lock(silver, gold):
        if (
            evidence_store.sealed_targets(run_id=run_id, attempt_id=attempt_id)
            != expected_targets
        ):
            raise ValueError(
                "composite pair recovery targets do not match sealed evidence"
            )
        seal_digest = sealed_digest(
            evidence_store, run_id=run_id, attempt_id=attempt_id
        )
        ctx = RecoveryContext(
            silver=silver,
            gold=gold,
            silver_table=silver_table,
            gold_table=gold_table,
            recovery_dir=recovery_dir,
            journal_path=recovery_dir / JOURNAL_NAME,
            run_id=run_id,
            attempt_id=attempt_id,
            seal_digest=seal_digest,
            gold_contract_version=gold_contract_version,
            silver_meta=MergedTransactionMetadata(
                run_id, attempt_id, seal_digest, "silver", silver_table
            ),
            gold_meta=MergedTransactionMetadata(
                run_id, attempt_id, seal_digest, "gold", gold_table
            ),
        )
        if _verify_existing_pair_commits(
            str(silver), str(gold), silver=ctx.silver_meta, gold=ctx.gold_meta
        ):
            raise ValueError(
                "both Silver and Gold commits are established; use recover_verified_run"
            )
        existing = read_existing_journal(ctx)
        if existing is not None and existing.get("status") == "recovered":
            plan = plan_from_journal(existing)
            _verify_and_close(ctx, evidence_store)
            raw_silver_after = existing.get("silver_version_after")
            raw_gold_after = existing.get("gold_version_after")
            return _build_result(
                ctx,
                plan,
                silver_after=(
                    raw_silver_after if type(raw_silver_after) is int else None
                ),
                gold_after=raw_gold_after if type(raw_gold_after) is int else None,
            )
        plan = _resolve_plan(ctx, existing)
        if plan.strategy == "quarantine_initial_silver":
            if plan.backup_silver_path is None:
                raise ValueError("quarantine strategy requires a backup path")
            silver_after, gold_after = _execute_quarantine(ctx, plan.backup_silver_path)
        else:
            silver_after, gold_after = _execute_restore(ctx, plan)
        _verify_and_close(ctx, evidence_store)
        write_journal(
            ctx,
            plan,
            status="recovered",
            silver_version_after=silver_after,
            gold_version_after=gold_after,
            guard_verified=True,
        )
        return _build_result(
            ctx, plan, silver_after=silver_after, gold_after=gold_after
        )


__all__ = [
    "PAIR_RECOVERY_ARTIFACT",
    "PAIR_RECOVERY_SCHEMA_VERSION",
    "CompositeTargetPairRecoveryResult",
    "recover_composite_target_pair",
]
