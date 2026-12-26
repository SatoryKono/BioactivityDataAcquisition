"""Reject unverified IUPHAR inputs and mismatched publication identities."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
)
from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.adapters.iuphar._receipt_validation import (
    _bound_acceptance_outputs,
    _validate_review_table_contract,
    require_reviewed_inputs,
    validate_profile_snapshot,
)
from bioetl.infrastructure.adapters.iuphar.adapter_subclass_fields import _owner_applied
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    columns_for_input_contract,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    RF006_RELEASE_PROFILE_VERSIONS,
    LoadedIupharSnapshot,
    acceptance_contract,
)
from bioetl.infrastructure.adapters.iuphar.subclass_projection import (
    subclass_projection,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
    VerifiedOwnerRelease,
    _read,
    owner_qualification,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_release import (
    VerifiedRF113Reserve,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_release import (
    VerifiedRF113Scope,
)

pytestmark = pytest.mark.unit

_PROFILE = "a" * 64
_SNAPSHOT = "b" * 64


def _store(root: Path) -> LocalTargetClassificationEvidenceStore:
    return LocalTargetClassificationEvidenceStore(
        root, snapshot_manifest_sha256=_SNAPSHOT, profile_sha256=_PROFILE
    )


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("expected_row_ids", [1], "expected rows"),
        ("expected_row_ids", ["duplicate", "duplicate"], "duplicate expected"),
        ("stage", 5, "status stage"),
        ("status", "complete", "invalid classification evidence status"),
    ],
)
def test_restart_rejects_corrupt_or_self_certified_markers(
    tmp_path: Path, field: str, value: object, reason: str
) -> None:
    marker = {
        "artifact": "bioetl_iuphar_pipeline_evidence_status",
        "schema_version": 1,
        "pipeline_name": "chembl_target",
        "run_id": "run",
        "mode": "shadow",
        "profile_sha256": _PROFILE,
        "snapshot_manifest_sha256": _SNAPSHOT,
        "status": "incomplete",
        "expected_row_ids": ["target:1"],
        field: value,
    }
    run = tmp_path / "run"
    run.mkdir()
    (run / "run-status.json").write_text(json.dumps(marker), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        _store(tmp_path).inspect_run(run_id="run")


def test_duplicate_expected_rows_cannot_be_finalized(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate expected classification row"):
        _store(tmp_path).finalize_run(run_id="run", expected_row_ids=("one", "one"))


def test_foreign_reference_fails_even_with_the_local_digest(tmp_path: Path) -> None:
    store = _store(tmp_path)
    ref = store.finalize_run(run_id="run", expected_row_ids=())
    assert store.inspect_run(run_id="run", reference=ref).status == "complete"
    foreign = TargetClassificationArtifactReference(
        uri=(tmp_path / "other" / "manifest.json").as_uri(), sha256=ref.sha256
    )
    inspection = store.inspect_run(run_id="run", reference=foreign)
    assert inspection.status == "recovery_required"
    assert inspection.reason == "invalid_manifest"


def test_extended_and_enrichment_snapshots_have_independent_gates() -> None:
    snapshot = Mock(spec=LoadedIupharSnapshot, manifest={"schema_version": 1})
    with pytest.raises(ValueError, match="extended profiles require"):
        validate_profile_snapshot(snapshot, is_extended=True, require_acceptance=False)
    snapshot.manifest = {"schema_version": 2}
    snapshot.completeness = Mock(complete=True, publishable=False)
    with pytest.raises(ValueError, match="complete, publishable"):
        validate_profile_snapshot(snapshot, is_extended=True, require_acceptance=True)


def test_reviewed_inputs_must_match_the_matching_policy() -> None:
    snapshot = Mock(spec=LoadedIupharSnapshot, manifest={"reviewed_inputs": {}})
    with pytest.raises(ValueError, match="reviewed matching policy"):
        require_reviewed_inputs(snapshot, "unreviewed", require_acceptance=False)
    snapshot.manifest = {}
    matching_policy = RF006_RELEASE_PROFILE_VERSIONS[-1]
    with pytest.raises(ValueError, match="pinned reviewed inputs"):
        require_reviewed_inputs(snapshot, matching_policy, require_acceptance=True)


def test_rf006_release_rejects_missing_outputs_and_wrong_physical_version() -> None:
    contract = acceptance_contract(2, RF006_RELEASE_PROFILE_VERSIONS)
    with pytest.raises(ValueError, match="all six classification outputs"):
        _bound_acceptance_outputs(
            {
                "stage0_manifest_sha256": _SNAPSHOT,
                "expected_labels_sha256": _PROFILE,
                "output_sha256": {},
            },
            contract,
        )
    with pytest.raises(ValueError, match="RF-006 release profile requires V37"):
        _validate_review_table_contract(
            RF006_RELEASE_PROFILE_VERSIONS, "3.6.0", _PROFILE
        )


def test_unknown_cohort_contract_cannot_select_legacy_columns() -> None:
    with pytest.raises(ValueError, match="unsupported canonical input contract"):
        columns_for_input_contract("unknown")


def test_invalid_identity_is_not_stringified_into_owner_evidence() -> None:
    projected = subclass_projection(
        {"target_id": ["CHEMBL227"]},
        None,
        release=None,
        snapshot_id="test",
        profile_sha256=_PROFILE,
        rejected=None,
    )
    evidence = projected["target_subclass_evidence"]
    assert evidence is not None
    assert json.loads(evidence)["target_id"] is None
    assert not _owner_applied({"target_subclass_evidence": {"owner_admission": {}}})


def test_owner_admission_requires_an_object_bound_to_the_supplied_pin() -> None:
    raw = b"[]"
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        _read(raw, _PROFILE)
    with pytest.raises(ValueError, match="must be an object"):
        _read(raw, hashlib.sha256(raw).hexdigest())


def test_owner_scopes_cannot_be_transferred_across_releases() -> None:
    base = Mock(spec=VerifiedOwnerRelease)
    other = Mock(spec=VerifiedOwnerRelease)
    scope = Mock(spec=VerifiedRF113Scope, base=other)
    reserve = Mock(spec=VerifiedRF113Reserve, base=other)
    with pytest.raises(ValueError, match="qualification scope requires its exact"):
        with owner_qualification(base, rf113_scope=scope):
            pytest.fail("accepted scope for a different release")
    with pytest.raises(ValueError, match="reserve requires its exact"):
        with owner_qualification(base, rf113_reserve=reserve):
            pytest.fail("accepted reserve for a different release")
