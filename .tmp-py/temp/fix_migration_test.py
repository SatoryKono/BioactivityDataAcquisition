"""Repoint migration unit test to canonical split-module locations."""

from pathlib import Path

path = Path(
    "D:/github/BioactivityDataAcquisition/tests/unit/infrastructure/storage/"
    "test_target_classification_migration.py"
)
text = path.read_text(encoding="utf-8")

replacements = [
    (
        "from bioetl.infrastructure.storage import (\n"
        "    target_classification_migration_bundle as bundle,\n"
        ")",
        "from bioetl.infrastructure.storage import (\n"
        "    target_classification_migration_bundle as bundle,\n"
        ")\n"
        "from bioetl.infrastructure.storage import target_migration_path_guards\n"
        "from bioetl.infrastructure.storage import target_migration_physical_ops",
    ),
    (
        "rename = bundle._rename_no_replace",
        "rename = target_migration_physical_ops._rename_no_replace",
    ),
    (
        'patch.setattr(bundle, "_rename_no_replace",',
        'patch.setattr(target_migration_physical_ops, "_rename_no_replace",',
    ),
    (
        "patch.setattr(bundle.ctypes,",
        "patch.setattr(target_migration_physical_ops.ctypes,",
    ),
    (
        "bundle._check_path(",
        "target_migration_path_guards._check_path(",
    ),
    (
        "bundle._rename_no_replace(",
        "target_migration_physical_ops._rename_no_replace(",
    ),
]

for old, new in replacements:
    count = text.count(old)
    print(f"{count}x :: {old[:60]!r}")
    assert count >= 1, old
    text = text.replace(old, new)

path.write_text(text, encoding="utf-8")
print("test updated")
