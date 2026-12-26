"""Require traceable restore targets and release evidence before recovery."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from deltalake import DeltaTable

from bioetl.infrastructure.storage._composite_target_pair_recovery_journal import (
    RecoveryContext,
    resolve_effective_commit,
)
from bioetl.infrastructure.storage.composite_target_pair_recovery import (
    _resolve_plan,
    _validate_recovery_contract,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_baseline import (
    capture_baseline,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
    release_pins_from_document,
)
from bioetl.infrastructure.storage.target_v40_operational_models import (
    _EvidenceReference,
)
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    _absolute_path,
    _evidence_bytes,
)

pytestmark = pytest.mark.unit


def test_restore_uses_persisted_version_parameter_and_fails_on_history_gaps() -> None:
    table = Mock(spec=DeltaTable)
    original = {"version": 1, "operation": "WRITE"}
    restored = {
        "version": 3,
        "operation": "RESTORE",
        "operationParameters": {"version": 1},
    }
    table.history.return_value = [
        restored,
        {"version": 2, "operation": "WRITE"},
        original,
    ]
    assert resolve_effective_commit(table, 3) == original
    table.history.return_value = [restored]
    with pytest.raises(ValueError, match="entry for version 1 is missing"):
        resolve_effective_commit(table, 3)


def test_recovery_cannot_resume_an_unrecognized_journal_state() -> None:
    with pytest.raises(ValueError, match="unexpected status"):
        _resolve_plan(Mock(spec=RecoveryContext), {"status": "aborted"})


def test_v40_cannot_restore_to_a_pre_activation_version() -> None:
    journal = {
        "status": "rolling_back",
        "strategy": "restore_silver_previous_version",
        "silver_version_before": 3,
        "gold_version_before": 2,
    }
    with pytest.raises(ValueError, match="before its authorized activation version"):
        _resolve_plan(Mock(spec=RecoveryContext), journal, minimum_silver_version=3)


def test_v40_composite_recovery_rejects_standalone_table_names() -> None:
    with pytest.raises(ValueError, match="admitted Composite table names"):
        _validate_recovery_contract("2.0.0", "composite/target", "chembl/target")


def test_release_identity_required_before_reading_baseline(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="release_id is required"):
        capture_baseline(
            release_id=" ", config_root=tmp_path, data_root=tmp_path / "data"
        )


@pytest.mark.parametrize(
    ("document", "missing"),
    [
        ({}, "acceptance"),
        ({"acceptance": {}}, "acceptance.sha256"),
        (
            {
                "acceptance": {"sha256": "a" * 64},
                "snapshot": {"sha256": "b" * 64},
                "rules_version": " ",
            },
            "rules_version",
        ),
    ],
)
def test_incomplete_release_pins_are_rejected(
    document: dict[str, object], missing: str
) -> None:
    with pytest.raises(ValueError, match="candidate IUPHAR profile missing") as error:
        release_pins_from_document(document, "c" * 64)
    assert str(error.value).endswith(missing)


def test_v40_evidence_must_be_local_to_an_absolute_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="requires absolute paths"):
        _absolute_path("relative-root")
    escaped = _EvidenceReference(path="../outside.json", sha256="a" * 64)
    with pytest.raises(ValueError, match="must stay below its evidence root"):
        _evidence_bytes(tmp_path, escaped)
    missing = _EvidenceReference(path="absent.json", sha256="b" * 64)
    with pytest.raises(ValueError, match="missing or outside its root"):
        _evidence_bytes(tmp_path, missing)
