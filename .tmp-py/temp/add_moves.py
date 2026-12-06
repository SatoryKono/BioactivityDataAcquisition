"""Append cross-file reference moves (with identity+fields) to the review."""

import json
from pathlib import Path

REVIEW = Path(
    "D:/github/BioactivityDataAcquisition/configs/quality/"
    "external_resource_inventory_pr13730_ci_remediation_review.json"
)
review = json.loads(REVIEW.read_text(encoding="utf-8"))

PHYS = "src/bioetl/infrastructure/storage/target_migration_physical.py"
VAL = "src/bioetl/infrastructure/storage/target_migration_validation.py"
CAND = "src/bioetl/infrastructure/storage/target_candidates.py"
BUNDLE = "src/bioetl/infrastructure/storage/target_classification_migration_bundle.py"
MIGRATION = "src/bioetl/infrastructure/storage/target_classification_migration.py"
JOURNAL = "src/bioetl/infrastructure/storage/target_migration_journal_io.py"
DEPS = "src/bioetl/infrastructure/storage/target_migration_dependencies.py"
POP = "src/bioetl/infrastructure/storage/target_migration_physical_ops.py"
CANDDEPS = "src/bioetl/infrastructure/storage/target_candidate_dependencies.py"

CR = ["creation_sites", "production_binding"]


def move(identity, fields, src, line, dst, scope, call, dst_line):
    return {
        "identity": identity,
        "fields": fields,
        "from": {"file": src, "line": line},
        "to": {"file": dst, "scope": scope, "call": call, "line": dst_line},
    }


moves: list[dict] = [
    move("iuphar.bioetl.infrastructure.storage.target_candidates.delta", CR, CAND, 261, PHYS, "_write_layer", "DeltaTable", 238),
    move("iuphar.bioetl.infrastructure.storage.target_candidates.delta", CR, CAND, 269, PHYS, "_write_layer", "write_deltalake", 246),
    move("iuphar.bioetl.infrastructure.storage.target_candidates.directory-enumeration", CR, CAND, 327, PHYS, "_check_candidate_destinations", "checked[name].iterdir", 224),
    move("iuphar.bioetl.infrastructure.storage.target_candidates.file", ["creation_sites"], CAND, 428, CAND, "_finalize_candidate_build", "(request.output_dir / 'build-manifest.json').open", 307),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.directory-enumeration", CR, BUNDLE, 134, POP, "_tree_hashes", "path.rglob", 29),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.file", CR, BUNDLE, 159, JOURNAL, "_save", "handle.write", 58),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.file", CR, MIGRATION, 117, JOURNAL, "_lock", "os.open", 100),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.file", ["creation_sites"], MIGRATION, 119, JOURNAL, "_lock", "os.fdopen", 101),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.file-lock", CR, MIGRATION, 137, JOURNAL, "_lock", "msvcrt.locking", 122),
    move("iuphar.bioetl.infrastructure.storage.target_classification_migration.file-lock", CR, MIGRATION, 139, JOURNAL, "_lock", "fcntl.flock", 124),
    move("iuphar.bioetl.infrastructure.storage.target_migration_dependencies.file", CR, DEPS, 113, CANDDEPS, "_DependencyCollector.add", "path.read_bytes", 112),
]

review["reference_moves"] = moves
# Build-manifest ref also moved in production_binding.
moves.append(
    move("iuphar.bioetl.infrastructure.storage.target_candidates.file", ["production_binding"], CAND, 428, CAND, "_finalize_candidate_build", "(request.output_dir / 'build-manifest.json').open", 307),
)
review["reference_moves"] = moves
review["expression_updates"] = {
    "src/bioetl/infrastructure/storage/target_migration_validation.py": {
        "DeltaTable(str(source))": "_read_delta(paths[name])",
        "DeltaTable(str(candidate))": '_read_delta(paths["candidate_" + name])',
    }
}
review["exclusion_moves"] = [
    {
        "from": {
            "file": CAND,
            "line": 293,
        },
        "to": {
            "file": PHYS,
            "scope": "_candidate_layer_schema",
            "call": "shutil.copytree",
            "line": 314,
            "reason": "Local copy of an existing Delta table for the refresh candidate; no independent external resource owner.",
        },
    },
    {
        "from": {
            "file": CAND,
            "line": 289,
        },
        "to": {
            "file": PHYS,
            "scope": "_candidate_layer_schema",
            "call": "destination.iterdir",
            "line": 312,
            "reason": "Local freshness check for the refresh candidate directory; no independent external resource owner.",
        },
    },
    {
        "from": {
            "file": VAL,
            "line": 395,
            "expression": "DeltaTable(str(source))",
        },
        "to": {
            "file": VAL,
            "scope": "_validate_candidate_layer",
            "call": "_read_delta",
            "line": 319,
            "reason": "Synchronous local Delta Lake open of the source table for V31 silver/gold and V33 silver/gold/composite refresh history readback inside the approved workspace; no network acquisition.",
        },
    },
    {
        "from": {
            "file": VAL,
            "line": 395,
            "expression": "DeltaTable(str(candidate))",
        },
        "to": {
            "file": VAL,
            "scope": "_validate_candidate_layer",
            "call": "_read_delta",
            "line": 320,
            "reason": "Synchronous local Delta Lake open of the candidate table for V31 silver/gold and V33 silver/gold/composite refresh history readback inside the approved workspace; no network acquisition.",
        },
    },
]
REVIEW.write_text(json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {len(moves)} reference moves + 1 exclusion move")
