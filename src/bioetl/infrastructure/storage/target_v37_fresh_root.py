"""Fresh-root qualification and cutover rehearsal for Target V37 (#14011).

Audit v8 Phase 0 п.1: the live migrator does not execute a V*→V37 transition.
Standalone ``3.7.0`` and Composite Gold ``1.7.0`` with marker ``1.1.0`` are
built in a disjoint fresh root, verified, then activated by switching the
operational config and data roots together. In-place migrator support stays
deferred until an owner names exact pairs and contracts.
"""

from __future__ import annotations

from bioetl.infrastructure.storage.target_v37_fresh_root_baseline import (
    capture_baseline,
    destination_pairs,
    inspect_table,
    readback_matches_baseline,
    require_candidate_matches_qualified_baseline,
    require_candidate_ready,
    require_legacy_rollback_ready,
    require_release_pins,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_cutover import (
    begin_cutover,
    interrupt_cutover,
    mark_writers_stopped,
    read_active_binding,
    require_cutover_writes_aligned,
    rollback_cutover,
    switch_configuration,
    switch_tables,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    ARTIFACT,
    COMPOSITE_GOLD_CONTRACT,
    INSTRUCTION_VERSION,
    LEGACY_MARKER,
    REQUIRED_MARKER,
    SCHEMA_VERSION,
    STANDALONE_CONTRACT,
    CutoverJournal,
    DestinationPair,
    FreshRootBaseline,
    MatrixRow,
    Phase0Decision,
    ReleasePins,
    TableBaseline,
    assert_migrator_matrix_unchanged,
    assert_v37_not_migrator_transition,
    audit_v8_qualification_deltas,
    phase0_decisions,
    target_v37_migration_matrix,
)

__all__ = [
    "ARTIFACT",
    "COMPOSITE_GOLD_CONTRACT",
    "INSTRUCTION_VERSION",
    "LEGACY_MARKER",
    "REQUIRED_MARKER",
    "SCHEMA_VERSION",
    "STANDALONE_CONTRACT",
    "CutoverJournal",
    "DestinationPair",
    "FreshRootBaseline",
    "MatrixRow",
    "Phase0Decision",
    "ReleasePins",
    "TableBaseline",
    "assert_migrator_matrix_unchanged",
    "assert_v37_not_migrator_transition",
    "audit_v8_qualification_deltas",
    "begin_cutover",
    "capture_baseline",
    "destination_pairs",
    "inspect_table",
    "interrupt_cutover",
    "mark_writers_stopped",
    "phase0_decisions",
    "read_active_binding",
    "readback_matches_baseline",
    "require_candidate_matches_qualified_baseline",
    "require_candidate_ready",
    "require_cutover_writes_aligned",
    "require_legacy_rollback_ready",
    "require_release_pins",
    "rollback_cutover",
    "switch_configuration",
    "switch_tables",
    "target_v37_migration_matrix",
]
