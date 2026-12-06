import importlib.util
import traceback

print(
    "spec:",
    importlib.util.find_spec(
        "bioetl.infrastructure.storage.target_classification_migration_path_guards"
    )
    is not None,
)

try:
    from bioetl.infrastructure.storage import target_migration_path_guards as g

    print("from-package-ok:", g.__name__)
except Exception:
    traceback.print_exc()

try:
    from bioetl.infrastructure.storage.target_classification_migration_path_guards import (
        TargetMigrationPaths,
    )

    print("dotted-from-ok:", TargetMigrationPaths.__module__)
except Exception:
    traceback.print_exc()

try:
    import bioetl.infrastructure.storage.target_classification_migration_bundle as b

    print("bundle-ok:", len(b.__all__))
except Exception:
    traceback.print_exc()
