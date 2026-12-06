"""Fix wrong helper module names in bundle.py (drop stray classification_ infix)."""

from pathlib import Path

path = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_classification_migration_bundle.py"
)
text = path.read_text(encoding="utf-8")
fixed = text.replace(
    "target_classification_migration_path_guards",
    "target_migration_path_guards",
).replace(
    "target_classification_migration_physical_ops",
    "target_migration_physical_ops",
)
assert fixed != text
path.write_text(fixed, encoding="utf-8")
print("replacements done")
