"""EX-013 seal pins for synthetic EX-014 rehearsal receipts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.target_contract_transition import (
    assert_live_promotion_allowed,
)
from bioetl.infrastructure.storage.target_migration_ex013_seal import (
    EX013_SEAL_PROFILE_SHA256,
    EX013_SEAL_SCOPE_ID,
    load_ex013_seal_binding,
    verify_ex013_seal_binding,
)
from tests.helpers.ex013_seal import plant_ex013_seal

pytestmark = pytest.mark.unit
_REPO = Path(__file__).resolve().parents[4]


def test_load_ex013_seal_binding_from_workspace_copy(tmp_path: Path) -> None:
    plant_ex013_seal(tmp_path)
    seal = load_ex013_seal_binding(tmp_path)
    assert seal.profile_sha256 == EX013_SEAL_PROFILE_SHA256
    assert seal.scope_id == EX013_SEAL_SCOPE_ID
    assert seal.biological_accuracy_accepted is False
    assert seal.live_admitted is False
    assert verify_ex013_seal_binding(tmp_path, seal.binding_fields()) == seal


def test_load_ex013_seal_binding_from_repository_tree() -> None:
    seal = load_ex013_seal_binding(_REPO)
    assert seal.profile_sha256 == EX013_SEAL_PROFILE_SHA256
    document = seal.document()
    assert document["biological_accuracy_accepted"] is False
    assert document["live_admitted"] is False
    assert document["qualification"] == "synthetic_not_admitted"


def test_ex013_seal_refuses_biological_admission_flip(tmp_path: Path) -> None:
    plant_ex013_seal(tmp_path)
    acceptance = (
        tmp_path
        / "configs/reference/iuphar/extended-v1/seal-generations"
        / EX013_SEAL_PROFILE_SHA256
        / "acceptance.json"
    )
    payload = json.loads(acceptance.read_text(encoding="utf-8"))
    payload["biological_accuracy_accepted"] = True
    acceptance.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="acceptance digest mismatch"):
        load_ex013_seal_binding(tmp_path)


def test_live_promotion_still_refuses_v33() -> None:
    with pytest.raises(ValueError, match="live target promotion is refused"):
        assert_live_promotion_allowed({"table_contract": "3.3.0"})
    with pytest.raises(ValueError, match="live target promotion is refused"):
        assert_live_promotion_allowed(
            {
                "table_contract": "3.3.0",
                "rehearsal_rollback_passed": True,
                "fk_closure": True,
                "biological_accuracy_accepted": True,
                "live_promotion": True,
            }
        )
