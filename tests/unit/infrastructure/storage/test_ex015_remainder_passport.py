"""EX-015 closeout passport for #13528 (live rehearsal / cutover remainder).

In-repo isolated four-table V33 rehearsal, Composite replay binder, recovery
CLI, runbook alignment, version-pinned export controls, and the sealed
`extended-v1` final profile (#13526 CLOSED) are EXECUTED on this branch.
Live cutover, maintenance-window authority, four published Delta versions,
biological accuracy admission, and live table/backup access remain
EXTERNAL_BLOCKED with checked evidence; no fabricated activation receipt is
recorded.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Final

import pytest

from bioetl.infrastructure.storage.target_classification_migration_state import (
    resolve_target_migration_transition,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]

Disposition = tuple[str, str, str]
# (criterion_id, disposition, evidence)

EXECUTED = "EXECUTED"
EXTERNAL_BLOCKED = "EXTERNAL_BLOCKED"
NOT_RUN = "NOT_RUN"

ISSUE_ACCEPTANCE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "R1-R6_semantics_docs",
        EXECUTED,
        "docs/04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md"
        " + docs/04-reference/pipelines/composite/03-target-spec.md"
        " + docs/05-operations/runbooks/iuphar-target-classification.md"
        " (EX-015 activation protocol; historical 2026.3.1 preserved)",
    ),
    (
        "T43_T48_T50_ownership_type_index",
        EXECUTED,
        "configs/quality/composite_ownership.yaml"
        " + field-registry owners retained;"
        " string pairs not promoted to nonexistent official codes"
        " (isolated V33 candidate/history tests)",
    ),
    (
        "T53_T60_isolated_runtime_bindings_hashes_pk_fk_gold_replay_fault_export",
        EXECUTED,
        "tests/unit/composition/test_target_migration_rehearsal.py"
        " + tests/unit/infrastructure/storage/test_target_v33_rehearsal.py"
        " + tests/unit/infrastructure/storage/test_target_migration_composite_validation.py"
        " + tests/integration/composite/test_assay_snapshot_merge_replay.py"
        " (synthetic/isolated; not live tables)",
    ),
    (
        "profile_config_registry_dq_four_physical_versions_live",
        EXTERNAL_BLOCKED,
        "extended-v1 profile.json+acceptance.json+seal-current.json present"
        " (final_profile_sealed=true; #13526 CLOSED);"
        " biological_accuracy_accepted=false;"
        " scientific_status=bounded_reference_cases_only;"
        " seal live_cutover=deferred_to_EX-014_EX-015;"
        " production V31->V33 still fail-closed without isolated_rehearsal;"
        " active target.yaml remains table_contract 3.1.0 / 2026.3.1;"
        " four live physical Delta versions NOT_RUN;"
        " confirmed OPEN #13527",
    ),
    (
        "runbook_commands_activation_receipt_readers_mixed_release",
        EXTERNAL_BLOCKED,
        "CLI lists rehearsal-build-composite/rehearsal-cycle/rehearsal-recover"
        " (EXECUTED help check);"
        " no external activation receipt;"
        " no maintenance window / reader stop authority in this environment;"
        " live mixed-release observation NOT_RUN",
    ),
    (
        "separate_statuses_local_ci_bio_migration_live",
        EXECUTED,
        "local isolated unit/integration EXECUTED;"
        " CI on PR head NOT_RUN until checks attach;"
        " bounded biological qualification NOT_RUN"
        " (engineering_evidence.biological_accuracy_accepted=false);"
        " migration isolated EXECUTED / production NOT_RUN;"
        " live acceptance EXTERNAL_BLOCKED",
    ),
)

LIVE_GATE_PASSPORT: Final[tuple[Disposition, ...]] = (
    (
        "final_immutable_profile",
        EXECUTED,
        "configs/reference/iuphar/extended-v1/profile.json present;"
        " acceptance.json present; seal-current.json present;"
        " seal final_profile_sealed=true; #13526 CLOSED",
    ),
    (
        "independent_qualification_receipt",
        EXTERNAL_BLOCKED,
        "acceptance.json status=PASS with reference_cases_accepted=true;"
        " biological_accuracy_accepted=false;"
        " scientific_status=bounded_reference_cases_only;"
        " seal live_cutover=deferred_to_EX-014_EX-015;"
        " full biological admission not granted for live cutover",
    ),
    (
        "four_live_delta_tables_and_backup_readback",
        EXTERNAL_BLOCKED,
        "find data -name _delta_log returned 0 paths in this checkout;"
        " not proof production tables are absent elsewhere;"
        " no verified backup readback in this pass",
    ),
    (
        "maintenance_window_and_cutover_authority",
        EXTERNAL_BLOCKED,
        "no authorized maintenance window or stop-readers/writers receipt;"
        " RF-013 cutover_authority cannot replace a live owner decision;"
        " fake receipts forbidden",
    ),
    (
        "production_v33_transition_guard",
        EXECUTED,
        "resolve_target_migration_transition(V31,V33) raises without"
        " isolated_rehearsal; isolated_rehearsal=True yields 3.1.0->3.3.0",
    ),
    (
        "isolated_four_table_rehearsal_cli",
        EXECUTED,
        "scripts.ops target-classification-migration actions include"
        " rehearsal-build-composite, rehearsal-cycle, rehearsal-recover;"
        " unit/integration scenarios cover cycle, interrupt, recovery",
    ),
    (
        "historical_profile_bytes_preserved",
        EXECUTED,
        "configs/reference/iuphar/2026.3.1/profile.json not modified;"
        " configs/entities/chembl/target.yaml still pins 3.1.0 / 2026.3.1",
    ),
    (
        "external_activation_receipt",
        EXTERNAL_BLOCKED,
        "not created; would require final profile digest, four published"
        " table versions, evidence location, and rollback location",
    ),
    (
        "live_csv_xlsx_export_readback",
        EXTERNAL_BLOCKED,
        "version-pinned export code exists on main from prior increments;"
        " live readback against published Delta versions NOT_RUN"
        " (no live tables in this environment)",
    ),
)


def test_issue_acceptance_passport_covers_all_checkboxes() -> None:
    ids = {item[0] for item in ISSUE_ACCEPTANCE_PASSPORT}
    assert ids == {
        "R1-R6_semantics_docs",
        "T43_T48_T50_ownership_type_index",
        "T53_T60_isolated_runtime_bindings_hashes_pk_fk_gold_replay_fault_export",
        "profile_config_registry_dq_four_physical_versions_live",
        "runbook_commands_activation_receipt_readers_mixed_release",
        "separate_statuses_local_ci_bio_migration_live",
    }


def test_live_gates_name_external_remainder_without_fake_receipts() -> None:
    blocked = tuple(item for item in LIVE_GATE_PASSPORT if item[1] == EXTERNAL_BLOCKED)
    assert blocked
    executed = {item[0] for item in LIVE_GATE_PASSPORT if item[1] == EXECUTED}
    assert "final_immutable_profile" in executed
    joined = " ".join(evidence for _cid, _disp, evidence in blocked)
    assert "fake receipts forbidden" in joined or "not created" in joined
    assert "biological_accuracy_accepted=false" in joined
    assert "_delta_log" in joined
    assert "maintenance window" in joined


def test_production_v33_guard_and_isolated_path() -> None:
    with pytest.raises(ValueError, match="unsupported target migration transition"):
        resolve_target_migration_transition("V31", "V33", isolated_rehearsal=False)
    transition = resolve_target_migration_transition(
        "V31", "V33", isolated_rehearsal=True
    )
    assert transition.source_contract_version == "3.1.0"
    assert transition.destination_contract_version == "3.3.0"


def test_active_config_still_pins_historical_release() -> None:
    text = (ROOT / "configs/entities/chembl/target.yaml").read_text(encoding="utf-8")
    assert 'table_contract: "3.1.0"' in text
    assert "configs/reference/iuphar/2026.3.1/profile.json" in text
    extended = ROOT / "configs/reference/iuphar/extended-v1"
    profile = json.loads((extended / "profile.json").read_text(encoding="utf-8"))
    acceptance = json.loads((extended / "acceptance.json").read_text(encoding="utf-8"))
    seal = json.loads((extended / "seal-current.json").read_text(encoding="utf-8"))
    assert profile.get("artifact") == "bioetl_iuphar_profile"
    assert acceptance.get("final_profile_sealed") is True
    assert acceptance.get("biological_accuracy_accepted") is False
    assert acceptance.get("scientific_status") == "bounded_reference_cases_only"
    assert seal.get("final_profile_sealed") is True
    assert seal.get("live_cutover") == "deferred_to_EX-014_EX-015"
    assert seal.get("biological_accuracy_accepted") is False


def test_no_live_delta_logs_under_data_in_this_checkout() -> None:
    data_root = ROOT / "data"
    found = list(data_root.rglob("_delta_log")) if data_root.exists() else []
    assert found == []


def test_cli_exposes_isolated_rehearsal_actions() -> None:
    completed = subprocess.run(
        [
            "python",
            "-m",
            "scripts.ops",
            "target-classification-migration",
            "--help",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0
    help_text = completed.stdout
    for action in (
        "rehearsal-build-composite",
        "rehearsal-cycle",
        "rehearsal-recover",
    ):
        assert action in help_text


def test_named_isolated_evidence_modules_importable() -> None:
    from tests.integration.composite import test_assay_snapshot_merge_replay
    from tests.unit.composition import test_target_migration_rehearsal
    from tests.unit.infrastructure.storage import (
        test_target_migration_composite_validation,
        test_target_v33_rehearsal,
    )

    assert callable(
        test_target_migration_rehearsal.test_actual_build_prepare_promote_and_physical_rollback_on_copy
    )
    assert callable(
        test_target_v33_rehearsal.test_four_real_delta_tables_promote_and_restore_exact_bytes
    )
    assert callable(
        test_target_migration_composite_validation.test_v33_replays_actual_classifier_input_without_publishing_evidence
    )
    assert any(
        name.startswith("test_") for name in dir(test_assay_snapshot_merge_replay)
    )
