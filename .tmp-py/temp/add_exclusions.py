"""Append new_exclusions for the PR's new local-only IO sites."""

import json
from pathlib import Path

REVIEW = Path(
    "D:/github/BioactivityDataAcquisition/configs/quality/external_resource_inventory_pr13730_ci_remediation_review.json"
)
review = json.loads(REVIEW.read_text(encoding="utf-8"))

LOC = "Local workspace file or Delta candidate IO for assay-target migration and V33 rehearsal. Same pathlib and deltalake operations as the existing migration writer; no new external endpoints."
LOCK = "Local journal directory, file, and lock mechanics inside the workspace; no retained external connection."
PROBE = "Rollback-probe temporary directory and marker files inside the workspace; removed after use, no independent external resource owner."
REH = "Isolated rehearsal workspace read for V33 evidence verification; no production reads and no network acquisition."
PINNED = "Local read of a pinned workspace manifest; no network acquisition."


def ex(file, scope, call, line, reason, expression=None):
    sel = {"file": file, "scope": scope, "call": call, "line": line, "reason": reason}
    if expression is not None:
        sel["expression"] = expression
    return sel


entries = [
    # Preparation backups.
    ex("src/bioetl/infrastructure/storage/target_classification_migration_preparation.py", "backup_originals", "shutil.copytree", 36, "Local backup copy of a workspace table directory before migration; same-directory backup, no independent external resource owner."),
    ex("src/bioetl/infrastructure/storage/target_classification_migration_preparation.py", "backup_originals", "shutil.copyfile", 38, "Local backup copy of a workspace table file before migration; same-directory backup, no independent external resource owner."),
    # Composite candidate IO.
    ex("src/bioetl/infrastructure/storage/target_composite_candidate_io.py", "_write_candidate", "write_deltalake", 48, "Local workspace write of the composite candidate Delta table; same in-repo Delta operations, no new external endpoints."),
    ex("src/bioetl/infrastructure/storage/target_composite_candidate_sources.py", "_freeze_composite_inputs", "DeltaTable", 53, "Synchronous local Delta Lake open of a frozen workspace table for composite input freezing; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_composite_candidate_sources.py", "_load_sources", "DeltaTable", 153, "Synchronous local Delta Lake open of workspace composite tables for source loading; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_composite_candidates.py", "_commit_candidates.write", "asyncio.to_thread", 260, "Duplicate asyncio.default-executor offload census site; thread-pool owner remains asyncio.default-executor, offloaded work is local Delta writes already inventoried for selector to_thread calls."),
    ex("src/bioetl/infrastructure/storage/target_composite_candidates.py", "build_composite_candidates", "shutil.copytree", 333, "Local copy of a workspace composite table into the candidate directory; no independent external resource owner."),
    ex("src/bioetl/infrastructure/storage/target_migration_composite.py", "_prepare_candidate_inputs", "DeltaTable", 134, "Synchronous local Delta Lake open of workspace tables for candidate input preparation; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_migration_composite_checks.py", "_check_log_references", "log.open", 102, "Local Delta log read for composite reference checks; no network acquisition."),
    # Refresh-history validation reads.
    ex("src/bioetl/infrastructure/storage/target_migration_delta_history.py", "_validate_refresh_history", "DeltaTable", 16, "Synchronous local Delta Lake open for refresh history validation inside the approved workspace; no network acquisition.", expression="DeltaTable(str(source))"),
    ex("src/bioetl/infrastructure/storage/target_migration_delta_history.py", "_validate_refresh_history", "DeltaTable", 16, "Synchronous local Delta Lake open for refresh history validation inside the approved workspace; no network acquisition.", expression="DeltaTable(str(candidate))"),
    ex("src/bioetl/infrastructure/storage/target_migration_delta_history.py", "_validate_v33_delta_history", "DeltaTable", 42, "Synchronous local Delta Lake open for V33 refresh history validation inside the approved workspace; no network acquisition.", expression="DeltaTable(str(source))"),
    ex("src/bioetl/infrastructure/storage/target_migration_delta_history.py", "_validate_v33_delta_history", "DeltaTable", 42, "Synchronous local Delta Lake open for V33 refresh history validation inside the approved workspace; no network acquisition.", expression="DeltaTable(str(candidate))"),
    # Pinned manifest reads.
    ex("src/bioetl/infrastructure/storage/target_migration_dependencies.py", "isolate_synthetic_old_dependencies", "source_config.read_bytes", 171, PINNED),
    ex("src/bioetl/infrastructure/storage/target_migration_ex013_seal.py", "load_ex013_seal_binding", "meta.read_bytes", 118, "Local read of the pinned EX-013 seal binding document; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_migration_ex013_seal.py", "load_ex013_seal_binding", "acceptance.read_bytes", 128, "Local read of the pinned EX-013 acceptance document; no network acquisition."),
    # Journal directory, file, and lock mechanics.
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_open_directory", "os.open", 36, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_open_directory", "os.open", 39, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_save", "os.open", 55, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_save", "os.fdopen", 57, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_save", "tempfile.NamedTemporaryFile", 71, "Atomic NamedTemporaryFile journal write with fsync then replace; temporary handle closes before return, not a retained connection."),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_lock", "fcntl.flock", 105, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_lock", "os.open", 106, LOCK),
    ex("src/bioetl/infrastructure/storage/target_migration_journal_io.py", "_lock", "os.fdopen", 107, LOCK),
    # Rollback probes.
    ex("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", "_assert_rollback_renames_supported", "tempfile.TemporaryDirectory", 100, PROBE),
    ex("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", "_assert_rollback_renames_supported", "tempfile.TemporaryDirectory", 103, PROBE),
    ex("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", "_assert_rollback_renames_supported", "path.write_bytes", 113, PROBE),
    ex("src/bioetl/infrastructure/storage/target_migration_physical_ops.py", "_assert_rollback_renames_supported", "(source / 'content').write_bytes", 120, PROBE),
    # Isolated rehearsal reads.
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "_read_document", "path.read_bytes", 136, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "_verify_composite_evidence", "(attempt / 'outcome.json').read_bytes", 191, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "_verify_cross_table_cohorts", "DeltaTable", 217, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "_verify_cross_table_cohorts", "DeltaTable", 219, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "validate_composite_rehearsal", "paths['config'].read_bytes", 293, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "validate_composite_rehearsal", "DeltaTable", 305, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "validate_composite_rehearsal", "DeltaTable", 317, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "collect_synthetic_rehearsal_dependencies", "paths['candidate_config'].read_bytes", 355, PINNED),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal.py", "collect_synthetic_rehearsal_dependencies", "attempt.rglob", 373, REH),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal_access.py", "_reader_state", "journal.read_bytes", 34, "Local read of the rehearsal journal for reader state; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py", "_verified_state", "(checked['backup'] / 'journal.json').read_bytes", 110, "Local read of the backed-up journal for restoration verification; no network acquisition."),
    ex("src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py", "_verify_restored_resources", "DeltaTable", 144, "Synchronous local Delta Lake open of restored tables for receipt verification; no network acquisition."),
    # Restore staging.
    ex("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", "_restore_copy_pair", "tempfile.TemporaryDirectory", 53, "Local staging directory for atomic restore inside the workspace backup; removed after use, no independent external resource owner."),
    ex("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", "_restore_copy_pair", "shutil.copyfile", 57, "Local staging copy for atomic restore inside the workspace backup; no independent external resource owner."),
    ex("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", "_restore_copy_pair", "shutil.copytree", 59, "Local staging copy for atomic restore inside the workspace backup; no independent external resource owner."),
    ex("src/bioetl/infrastructure/storage/target_migration_restore_pairs.py", "_restore_dependencies", "source.read_bytes", 121, LOC),
    ex("src/bioetl/infrastructure/storage/target_migration_synthetic.py", "load_synthetic_rehearsal_profile", "paths['candidate_config'].read_bytes", 42, PINNED),
    ex("src/bioetl/infrastructure/storage/target_synthetic_rehearsal_binding.py", "_entity_document", "path.read_bytes", 66, PINNED),
]

review["new_exclusions"] = entries
REVIEW.write_text(json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {len(entries)} new exclusions")
