"""One-off repair: reinsert __all__ swallowed by the bundle split."""

from pathlib import Path

path = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_classification_migration_bundle.py"
)
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
start = next(
    i for i, line in enumerate(lines) if line.startswith("@dataclass")
)
end = next(
    i
    for i, line in enumerate(lines)
    if line.startswith("def _backup_canonical_tables(")
)
print("replacing lines", start + 1, "..", end, "(1-based, end exclusive)")
dunder = '''__all__ = [
    "_JOURNAL_JSON",
    "TargetMigrationJournal",
    "TargetMigrationPaths",
    "_assert_rollback_renames_supported",
    "_matches_hashes",
    "_migration_resource_names",
    "_preserve_displaced",
    "_rename_no_replace",
    "_restore_source",
    "_tree_hashes",
    "_verify_restore_pairs",
]


'''
lines[start:end] = [dunder]
path.write_text("".join(lines), encoding="utf-8")
print("remaining lines:", len(lines))
