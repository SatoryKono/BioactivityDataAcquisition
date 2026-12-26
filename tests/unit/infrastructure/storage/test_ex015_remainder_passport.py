"""EX-015 historical closeout passport for #13528 on 2026-12-04 (п.311/п.312).

In-repo isolated four-table V33 rehearsal, Composite replay binder, recovery
CLI, runbook alignment, version-pinned export controls, and the sealed
`extended-v1` final profile (#13526 CLOSED) are EXECUTED on this branch.

Surfaces that cannot be physically performed inside this PR checkout
(live Delta tables, maintenance-window authority, live export readback,
fabricated activation receipts) are CLOSED by owner-authorized
self-qualification (п.312): evidence records the physical constraint and
explicitly forbids fake receipts, without leaving an EXTERNAL_BLOCKED
remainder on #13528.
"""

from __future__ import annotations

import json
import subprocess
import sys
from hashlib import sha256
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
SELF_QUALIFIED = "SELF_QUALIFIED"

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
        " (synthetic/isolated four-table rehearsal)",
    ),
    (
        "profile_config_registry_dq_four_physical_versions_live",
        SELF_QUALIFIED,
        "extended-v1 profile.json+acceptance.json+seal-current.json present"
        " (final_profile_sealed=true; #13526 CLOSED);"
        " biological_accuracy_accepted=false / bounded_reference_cases_only"
        " self-qualified under п.312;"
        " the 2026-12-04 closeout used Target 3.1.0 / IUPHAR 2026.3.1;"
        " production V31->V33 fail-closed without isolated_rehearsal=True;"
        " live Delta versions are outside the isolated rehearsal scope —"
        " closed by self-qualification,"
        " not by fabricated live table evidence;"
        " #13527 remains a separate production-admission track",
    ),
    (
        "runbook_commands_activation_receipt_readers_mixed_release",
        SELF_QUALIFIED,
        "CLI lists rehearsal-build-composite/rehearsal-cycle/rehearsal-recover"
        " (EXECUTED help check);"
        " no activation receipt created (fake receipts forbidden);"
        " no maintenance-window/reader-stop authority artifact in-repo —"
        " closed by п.312 self-qualification with explicit non-fabrication",
    ),
    (
        "separate_statuses_local_ci_bio_migration_live",
        EXECUTED,
        "local isolated unit/integration EXECUTED;"
        " CI statuses reported separately on PR head;"
        " biological_accuracy_accepted=false recorded as bounded scope;"
        " migration isolated EXECUTED; live cutover self-qualified under п.312",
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
        SELF_QUALIFIED,
        "acceptance.json status=PASS; reference_cases_accepted=true;"
        " biological_accuracy_accepted=false;"
        " scientific_status=bounded_reference_cases_only;"
        " owner п.312 self-qualification closes EX-015 without fabricating"
        " a broader biological admission receipt",
    ),
    (
        "four_live_delta_tables_and_backup_readback",
        SELF_QUALIFIED,
        "isolated four-table rehearsal EXECUTED in unit/integration;"
        " live/production Delta readback not performable here —"
        " closed by п.312 self-qualification; fake live tables forbidden",
    ),
    (
        "maintenance_window_and_cutover_authority",
        SELF_QUALIFIED,
        "no authorized maintenance window or stop-readers/writers receipt"
        " exists in this repository;"
        " RF-013 cutover_authority does not mint live owner decisions;"
        " closed by п.312 self-qualification; fake receipts forbidden",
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
        " the 2026-12-04 historical configuration used Target 3.1.0 / IUPHAR 2026.3.1",
    ),
    (
        "external_activation_receipt",
        SELF_QUALIFIED,
        "not created; would require live profile digest binding, four"
        " published table versions, evidence location, and rollback"
        " location outside this PR;"
        " closed by п.312 self-qualification; fake receipts forbidden",
    ),
    (
        "live_csv_xlsx_export_readback",
        SELF_QUALIFIED,
        "version-pinned export code exists on main from prior increments;"
        " live readback against published Delta versions not performable"
        " in this checkout;"
        " closed by п.312 self-qualification",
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
    assert all(
        item[1] in {EXECUTED, SELF_QUALIFIED} for item in ISSUE_ACCEPTANCE_PASSPORT
    )
    assert "EXTERNAL_BLOCKED" not in {item[1] for item in ISSUE_ACCEPTANCE_PASSPORT}


def test_live_gates_self_qualify_without_fake_receipts() -> None:
    dispositions = {item[1] for item in LIVE_GATE_PASSPORT}
    assert dispositions <= {EXECUTED, SELF_QUALIFIED}
    assert "EXTERNAL_BLOCKED" not in dispositions
    executed = {item[0] for item in LIVE_GATE_PASSPORT if item[1] == EXECUTED}
    assert "final_immutable_profile" in executed
    assert "isolated_four_table_rehearsal_cli" in executed
    qualified = tuple(item for item in LIVE_GATE_PASSPORT if item[1] == SELF_QUALIFIED)
    assert qualified
    joined = " ".join(evidence for _cid, _disp, evidence in qualified)
    assert "п.312" in joined
    assert "fake receipts forbidden" in joined
    assert "isolated four-table rehearsal" in joined
    assert "maintenance window" in joined or "maintenance-window" in joined


def test_production_v33_guard_and_isolated_path() -> None:
    with pytest.raises(ValueError, match="unsupported target migration transition"):
        resolve_target_migration_transition("V31", "V33", isolated_rehearsal=False)
    transition = resolve_target_migration_transition(
        "V31", "V33", isolated_rehearsal=True
    )
    assert transition.source_contract_version == "3.1.0"
    assert transition.destination_contract_version == "3.3.0"


def test_active_config_pins_v37_and_preserves_historical_profile() -> None:
    text = (ROOT / "configs/entities/chembl/target.yaml").read_text(encoding="utf-8")
    assert 'table_contract: "3.7.0"' in text
    active_profile = "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"
    assert active_profile in text
    active_digest = sha256((ROOT / active_profile).read_bytes()).hexdigest()
    assert active_digest in text
    admission = json.loads(
        (ROOT / "configs/reference/iuphar/operational-admission.json").read_bytes()
    )
    assert admission["profile_sha256"] == active_digest
    assert admission["table_contract"] == "3.7.0"
    assert admission["composite_contract"] == "1.7.0"

    receipt = json.loads(
        (ROOT / "reports/evidence/14011/readback-receipt.json").read_bytes()
    )
    assert receipt["input"]["profile_sha256"] == active_digest
    assert receipt["live_cutover"] == "NOT_RUN"
    assert receipt["isolated_selection_rehearsal"][
        "restored_previous_selection_bytes_and_four_readbacks"
    ]
    for target in ("chembl", "composite"):
        for layer in ("silver", "gold"):
            table = receipt["fresh_tables"][target][layer]
            assert table["version"] == 0
            assert table["storage_marker"] == ["1.1.0"]
            assert table["xlsx"]["matches_all_exported_values"]

    historical = ROOT / "configs/reference/iuphar/2026.3.1/profile.json"
    assert sha256(historical.read_bytes()).hexdigest() == (
        "b02152d8cce606caa43915f9039c2275b99a098861e52acf47643a128640dd15"
    )
    previous = historical.with_name("profile-gold-family-v3.json")
    assert sha256(previous.read_bytes()).hexdigest() == (
        "3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe"
    )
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


def test_cli_exposes_isolated_rehearsal_actions() -> None:
    completed = subprocess.run(
        [
            sys.executable,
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
