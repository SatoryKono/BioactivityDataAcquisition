"""Journalled recovery for an interrupted Composite Target Silver/Gold write."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from deltalake import CommitProperties, DeltaTable

from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import (
    LoadedIupharProfile,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.adapters.iuphar.evidence_abandon import (
    abandon_uncommitted_attempt,
    sealed_digest,
)
from bioetl.infrastructure.storage._composite_target_pair_recovery_journal import (
    JOURNAL_NAME,
    PAIR_RECOVERY_ARTIFACT,
    PAIR_RECOVERY_SCHEMA_VERSION,
    RecoveryContext,
    RecoveryPlan,
    RecoveryStrategy,
    assert_prior_pair_history,
    commit_by_version,
    commit_matches,
    is_matching_restore,
    is_nonempty_path,
    open_delta,
    plan_from_journal,
    read_existing_journal,
    reconcile_restored_silver_csv,
    resolve_effective_commit,
    validate_paths,
    verified_recovered_versions,
    verify_restore_target,
    verify_restored_pair,
    write_journal,
)
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
)
from bioetl.infrastructure.storage.target_v40_operational_admission import (
    validate_v40_recovery_scope,
)
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    v40_scope_sha256,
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
        raise ValueError(
            "no confirmed prior Silver/Gold pair; preserve the original root and "
            "retry from a new isolated root"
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
    plan = RecoveryPlan(
        strategy="restore_silver_previous_version",
        silver_version_before=silver_version,
        gold_version_before=gold_version,
    )
    _assert_prior_pair(silver_dt, gold_dt, plan)
    return plan


def _assert_prior_pair(
    silver: DeltaTable, gold: DeltaTable, plan: RecoveryPlan
) -> None:
    if gold.version() != plan.gold_version_before:
        raise ValueError("Gold changed before recovery restore could complete")
    assert_prior_pair_history(silver, gold, plan)


def _execute_restore(ctx: RecoveryContext, plan: RecoveryPlan) -> tuple[int, int]:
    target_version = plan.silver_version_before - 1
    silver_dt = open_delta(ctx.silver, layer="Silver")
    gold_dt = open_delta(ctx.gold, layer="Gold")
    _assert_prior_pair(silver_dt, gold_dt, plan)
    latest_silver = commit_by_version(silver_dt, silver_dt.version())
    if is_matching_restore(
        latest_silver, seal_digest=ctx.seal_digest, target_version=target_version
    ):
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
    admission = assert_composite_target_table_compatibility(
        silver_path=ctx.silver,
        gold_path=ctx.gold,
        gold_contract_version=ctx.gold_contract_version,
    )
    if (
        ctx.gold_contract_version == "2.0.0"
        and (None if admission is None else v40_scope_sha256(admission.scope))
        != ctx.operational_scope_sha256
    ):
        raise ValueError("V40 recovery authority changed before final verification")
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
        backup_silver_path=None,
    )


def _resolve_plan(
    ctx: RecoveryContext,
    existing: Mapping[str, object] | None,
    *,
    minimum_silver_version: int | None = None,
) -> RecoveryPlan:
    if existing is not None:
        if existing.get("status") != "rolling_back":
            raise ValueError("composite pair recovery journal has unexpected status")
        plan = plan_from_journal(existing)
        _require_restore_version(plan, minimum_silver_version)
        verify_restore_target(ctx, plan)
        return plan
    plan = _plan_recovery(ctx)
    _require_restore_version(plan, minimum_silver_version)
    verify_restore_target(ctx, plan)
    write_journal(
        ctx,
        plan,
        status="rolling_back",
        silver_version_after=None,
        gold_version_after=None,
        guard_verified=False,
    )
    return plan


def _require_restore_version(
    plan: RecoveryPlan, minimum_silver_version: int | None
) -> None:
    if (
        minimum_silver_version is not None
        and plan.silver_version_before - 1 < minimum_silver_version
    ):
        raise ValueError(
            "V40 recovery cannot restore before its authorized activation version"
        )


def _recover_locked_pair(
    ctx: RecoveryContext,
    evidence_store: LocalTargetClassificationEvidenceStore,
    *,
    minimum_silver_version: int | None,
) -> CompositeTargetPairRecoveryResult:
    """Resolve and complete the recovery while the pair-write lock is held."""
    if _verify_existing_pair_commits(
        str(ctx.silver), str(ctx.gold), silver=ctx.silver_meta, gold=ctx.gold_meta
    ):
        raise ValueError(
            "both Silver and Gold commits are established; use recover_verified_run"
        )
    existing = read_existing_journal(ctx)
    if existing is not None and existing.get("status") == "recovered":
        plan = plan_from_journal(existing)
        _require_restore_version(plan, minimum_silver_version)
        silver_after, gold_after = verified_recovered_versions(ctx, plan, existing)
        _verify_and_close(ctx, evidence_store)
        return _build_result(
            ctx,
            plan,
            silver_after=silver_after,
            gold_after=gold_after,
        )
    plan = _resolve_plan(ctx, existing, minimum_silver_version=minimum_silver_version)
    silver_after, gold_after = _execute_restore(ctx, plan)
    verify_restored_pair(ctx, plan, silver_after, gold_after)
    reconcile_restored_silver_csv(ctx)
    _verify_and_close(ctx, evidence_store)
    write_journal(
        ctx,
        plan,
        status="recovered",
        silver_version_after=silver_after,
        gold_version_after=gold_after,
        guard_verified=True,
    )
    return _build_result(ctx, plan, silver_after=silver_after, gold_after=gold_after)


def _validate_recovery_contract(
    gold_contract_version: str, silver_table: str, gold_table: str
) -> None:
    if gold_contract_version not in {"1.7.0", "2.0.0"}:
        raise ValueError(
            "composite pair recovery supports gold_contract_version 1.7.0 or 2.0.0 only"
        )
    if gold_contract_version == "2.0.0" and (silver_table, gold_table) != (
        "composite/target",
        "composite/target",
    ):
        raise ValueError("V40 recovery requires the admitted Composite table names")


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
    v40_profile: LoadedIupharProfile | None = None,
    v40_evidence_root: Path | None = None,
) -> CompositeTargetPairRecoveryResult:
    """Roll back a qualified partial Composite Target pair under the merged write lock."""
    _validate_recovery_contract(gold_contract_version, silver_table, gold_table)
    silver, gold, recovery_dir = validate_paths(silver_path, gold_path, recovery_root)
    expected_targets = MergedTransactionTargets(
        silver_uri=str(silver),
        gold_uri=str(gold),
        silver_table=silver_table,
        gold_table=gold_table,
    )
    prior_admission = None
    if gold_contract_version == "2.0.0":
        prior_admission = assert_composite_target_table_compatibility(
            silver_path=silver_path,
            gold_path=gold_path,
            gold_contract_version=gold_contract_version,
        )
        validate_v40_recovery_scope(
            prior_admission,
            evidence_store._root,
            evidence_store._pins(),
            v40_profile,
            v40_evidence_root,
            recovery_root,
        )
    with merged_write_lock(silver, gold):
        minimum_silver_version = None
        if gold_contract_version == "2.0.0":
            admission = assert_composite_target_table_compatibility(
                silver_path=silver_path,
                gold_path=gold_path,
                gold_contract_version=gold_contract_version,
            )
            if admission != prior_admission:
                raise ValueError(
                    "V40 recovery authority changed before acquiring the pair lock"
                )
            minimum_silver_version = validate_v40_recovery_scope(
                admission,
                evidence_store._root,
                evidence_store._pins(),
                v40_profile,
                v40_evidence_root,
                recovery_root,
            )
        elif (silver / "_delta_log").is_dir() and (gold / "_delta_log").is_dir():
            assert_composite_target_table_compatibility(
                silver_path=silver,
                gold_path=gold,
                gold_contract_version=gold_contract_version,
            )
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
            operational_scope_sha256=None
            if prior_admission is None
            else v40_scope_sha256(prior_admission.scope),
        )
        return _recover_locked_pair(
            ctx, evidence_store, minimum_silver_version=minimum_silver_version
        )


__all__ = [
    "PAIR_RECOVERY_ARTIFACT",
    "PAIR_RECOVERY_SCHEMA_VERSION",
    "CompositeTargetPairRecoveryResult",
    "recover_composite_target_pair",
]
