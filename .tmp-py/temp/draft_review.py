"""Draft the EX-014/external-inventory requalification review for PR #13730 CI fixes."""

import json
import subprocess
from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
OLD = "5c6ff50142a34012fe74d58a710d86215e4ab4d1"
NEW = "9ad39f2b8b84b0361dd54a8e7973be43b85ce14d"
CATALOG_REF = "ae5ad3f7ca9b601a6deacc745682fce8132ebfd6"


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(ROOT), *args], text=True
    )


def _tree_oids(commit: str) -> dict[str, str]:
    out = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-tree", "-rz", commit, "--", "src/bioetl"],
    )
    oids: dict[str, str] = {}
    for entry in out.decode("utf-8").split("\0"):
        if not entry:
            continue
        meta, name = entry.split("\t", 1)
        if name.endswith(".py"):
            oids[name] = meta.split()[2]
    return oids


old_oids = _tree_oids(OLD)
new_oids = _tree_oids(NEW)
added = sorted(set(new_oids) - set(old_oids))
removed = sorted(set(old_oids) - set(new_oids))
expected_changed = {
    path
    for path in set(old_oids) | set(new_oids)
    if old_oids.get(path) != new_oids.get(path)
}
print(f"added={len(added)} removed={len(removed)} changed={len(expected_changed)}")
print("ADDED:", added)
print("REMOVED:", removed)

DECISIONS: dict[str, str] = {
    # --- CI-remediation splits (resource-free code motion, no new endpoints) ---
    "src/bioetl/composition/bootstrap/assembly/target_classification_composite_stage.py": "CI-remediation split: composite replay binding moved verbatim from target_classification_runtime; same-package import, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_candidate_dependency_handlers.py": "CI-remediation split: candidate handler validators moved verbatim from target_candidate_dependencies; same-package import, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_path_guards.py": "CI-remediation split: path-guard dataclass and validators moved verbatim from the migration bundle; same-package import, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_physical_ops.py": "CI-remediation split: physical copy/rename/restore verification moved verbatim from the migration bundle; same-package import, no new external acquisition.",
    # --- Orphaned helpers removed by the EX-014 rewrite (zero references) ---
    "src/bioetl/infrastructure/storage/target_candidate_schema.py": "Removed: superseded V31/V32 schema helper left unreferenced by the EX-014 migration rewrite; no callers in src, tests, or scripts.",
    "src/bioetl/infrastructure/storage/target_classification_migration_rehearsal.py": "Removed: rehearsal validation superseded by target_migration_rehearsal_* modules; zero references in src, tests, or scripts.",
    "src/bioetl/infrastructure/storage/target_migration_writer_arguments.py": "Removed: CLI writer-detection helper left unreferenced by the EX-014 migration rewrite; no callers in src, tests, or scripts.",
    # --- EX-014 V33 rehearsal/migration flow (PR scope; Delta/local-file IO) ---
    "src/bioetl/application/composite/helpers/target_classification_bundle.py": "EX-014 application helper for composite target classification bundles; in-repo composition wiring, no new external endpoints.",
    "src/bioetl/application/composite/helpers/target_classification_features.py": "EX-014 application helper for classification feature projection; in-repo data shaping, no new external acquisition.",
    "src/bioetl/composition/bootstrap/assembly/target_classification_identity.py": "EX-014 composition assembly wiring for contract identity; re-export now sourced from the helper module, no new external endpoints.",
    "src/bioetl/composition/bootstrap/assembly/target_classification_runtime.py": "EX-014 composition assembly wiring split; imports narrowed to used helpers, no new external acquisition.",
    "src/bioetl/composition/bootstrap/cli/metrics.py": "EX-014 CLI metrics wiring for rehearsal protection; local reporting only, no new external endpoints.",
    "src/bioetl/composition/bootstrap/cli/service_builders.py": "EX-014 CLI service wiring for the rehearsal flow; in-repo wiring, no new external endpoints.",
    "src/bioetl/domain/composite/target_classification_hash.py": "EX-014 domain hash helpers for target classification; pure computation, no IO.",
    "src/bioetl/infrastructure/config/_composite_runtime_policy.py": "EX-014 config helper owning the composite runtime policy; already reviewed as the helper backing the config seam, no external acquisition.",
    "src/bioetl/infrastructure/config/target_classification_profile.py": "EX-014 profile loading for V33 target classification; reads the pinned in-repo profile, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_candidate_dependencies.py": "EX-014 closure collection split: handler validators moved to a helper module; pins only in-repo bytes, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_candidate_output.py": "EX-014 candidate output writer; Delta/local-file writes only, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_candidate_source_validation.py": "EX-014 source validation for candidate inputs; validates pinned in-repo bytes, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_candidates.py": "EX-014 candidate freezing rewrite on the migration bundle seam; Delta/local-file IO only, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_classification_guard.py": "EX-014 guard for target table compatibility; pure contract checks, no IO.",
    "src/bioetl/infrastructure/storage/target_classification_migration.py": "EX-014 migration driver: re-exports restored binding checks, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_classification_migration_bundle.py": "EX-014 migration bundle split into path-guard and physical-ops modules; same-package imports, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_classification_migration_pins.py": "EX-014 pin helpers for rehearsal table versions; reads pinned in-repo state, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_classification_migration_preparation.py": "EX-014 preparation helpers for migration bundles; local journal/Delta IO, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_classification_migration_state.py": "EX-014 journal/profile state definitions; import order only, no behavior or IO change.",
    "src/bioetl/infrastructure/storage/target_composite_candidate_io.py": "EX-014 composite candidate IO helpers; Delta/local-file IO only, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_composite_candidate_sources.py": "EX-014 composite candidate source wiring; re-exports the local _tree_hashes helper, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_composite_candidates.py": "EX-014 composite candidate publishing; Delta/local-file writes only, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_deployment_binding.py": "EX-014 deployment binding for rehearsal paths; validates in-repo paths, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_binding.py": "EX-014 binding helpers; import retargeted to the path-guard module, no behavior or IO change.",
    "src/bioetl/infrastructure/storage/target_migration_candidate_restoration.py": "EX-014 candidate restoration from backups; local-file copies only, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_classification_checks.py": "EX-014 classification field checks; pure validation, no IO.",
    "src/bioetl/infrastructure/storage/target_migration_composite.py": "EX-014 composite migration helpers; Delta/local-file IO only, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_composite_checks.py": "EX-014 composite validation checks; pure validation, no IO.",
    "src/bioetl/infrastructure/storage/target_migration_delta_history.py": "EX-014 Delta history helpers; reads local Delta logs, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_dependencies.py": "EX-014 dependency collection with restored raw-candidate kwargs; pins in-repo bytes, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_ex013_seal.py": "EX-014 EX-013 seal constants for rehearsal receipts; constant digests, no IO.",
    "src/bioetl/infrastructure/storage/target_migration_journal_io.py": "EX-014 journal IO helpers; local-file journal reads/writes, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_physical.py": "EX-014 physical migration helpers; local Delta/file moves, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_prepared_checks.py": "EX-014 prepared-state checks with restored promote-time binding gate; same-package validation, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_profile_validation.py": "EX-014 profile validation for migration sources; validates pinned in-repo bytes, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_rehearsal.py": "EX-014 isolated rehearsal flow; synthetic copies under the workspace, no production writes and no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_rehearsal_access.py": "EX-014 rehearsal access helpers; workspace-confined reads, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_rehearsal_receipt.py": "EX-014 rehearsal receipt builder/verifier; canonical JSON over local bytes, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_restore_pairs.py": "EX-014 restore-pair helpers; local-file renames, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_migration_row_ops.py": "EX-014 Delta row-operation helpers; local Delta reads, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_synthetic.py": "EX-014 synthetic rehearsal helpers; isolated synthetic tables, no production writes and no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_migration_validation.py": "EX-014 validation entry points for the migration flow; pure validation, no IO.",
    "src/bioetl/infrastructure/storage/target_migration_writer_commands.py": "EX-014 writer-command vocabulary replacing the removed writer-arguments helper; local argv classification, no new external acquisition.",
    "src/bioetl/infrastructure/storage/target_synthetic_rehearsal_binding.py": "EX-014 synthetic rehearsal binding; workspace-confined rehearsal wiring, no new external endpoints.",
    "src/bioetl/infrastructure/storage/target_table_paths.py": "EX-014 table-path helpers; in-repo path mapping, no IO.",
}

missing = sorted(expected_changed - set(DECISIONS))
extra = sorted(set(DECISIONS) - expected_changed)
print(f"missing decisions: {missing}")
print(f"extra decisions: {extra}")
assert not missing and not extra, "decision set must match changed set exactly"

review = {
    "schema_version": 1,
    "catalog_ref": CATALOG_REF,
    "source_ref": NEW,
    "source_reviews": {k: DECISIONS[k] for k in sorted(DECISIONS)},
}
out = ROOT / "configs/quality/external_resource_inventory_pr13730_ci_remediation_review.json"
out.write_text(json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {out} with {len(DECISIONS)} decisions")
