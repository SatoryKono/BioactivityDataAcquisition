"""Check isolated composite target snapshots; this is not admission validation.

Each check has a deliberately limited scope. None authenticates its inputs,
establishes a canonical complete table, or admits a promotion. Callers must
provide independently pinned, complete frozen snapshots and other evidence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast

from bioetl.domain.behavior.identity_service import generate_content_hash
from bioetl.domain.config.composite_classification_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    OPTIONAL_ENRICHED_FEATURES,
    composite_classification_row_id,
    composite_classification_run_id,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.ports.target_classification import TargetClassificationInput
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
from bioetl.infrastructure.storage.target_migration_composite_replay import (
    _validate_classifier_completeness,
    _validate_classifier_projection,
)

_V33_FIELDS = target_classification_fields_for_version("3.3.0")
# Mirrored from the application writer: infrastructure must not import it.
_SOURCE_HASH_FIELD = "_target_classification_source_hash"
_METADATA_FIELDS = (
    "target_classification_owner",
    "target_classification_completeness",
    "target_classification_absent_features",
)
_MUTABLE = frozenset(_V33_FIELDS) | {
    "content_hash",
    *_METADATA_FIELDS,
    _SOURCE_HASH_FIELD,
    *(f"chembl.target.{field}" for field in _V33_FIELDS),
}
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_UNKNOWN_OWNER = "composite target classification owner is unknown"


def _row_version(
    row: Mapping[str, object],
    versioned: bool,
    identity: str,
    current_ids: set[str],
) -> object:
    """Validate an optional version and enforce one current row per identity."""
    version = row.get("_version") if versioned else None
    if versioned and (type(version) is not int or version < 1):
        raise ValueError("composite target version must be a positive integer")
    if versioned:
        current = row.get("_is_current")
        if type(current) is not bool:
            raise ValueError("composite target _is_current must be a boolean")
        if current:
            if identity in current_ids:
                raise ValueError("duplicate current composite target identity")
            current_ids.add(identity)
    return version


def _index(
    rows: Sequence[Mapping[str, object]],
) -> dict[tuple[str, object], Mapping[str, object]]:
    if not rows:
        raise ValueError("empty composite target cohort")
    versioned = any("_version" in row or "_is_current" in row for row in rows)
    indexed: dict[tuple[str, object], Mapping[str, object]] = {}
    current_ids: set[str] = set()
    for row in rows:
        identity = row.get("entity_id")
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("composite target requires a nonempty entity_id")
        version = _row_version(row, versioned, identity, current_ids)
        key = (identity, version)
        if key in indexed:
            raise ValueError("duplicate composite target identity/version")
        indexed[key] = row
    return indexed


def _compare_composite_row(
    key: tuple[str, object],
    previous: Mapping[str, object],
    current: Mapping[str, object],
) -> None:
    """Check one composite identity against its candidate counterpart."""
    if not previous.keys() <= current.keys():
        raise ValueError(f"composite target columns removed: {key}")
    if current.keys() - previous.keys() - _MUTABLE:
        raise ValueError(f"unexpected composite target columns added: {key}")
    closed = previous.get("_is_current") is False
    if closed and any(
        current[field] is not None for field in current.keys() - previous.keys()
    ):
        raise ValueError(f"closed composite target gained non-null values: {key}")
    for field, value in previous.items():
        if (closed or field not in _MUTABLE) and (
            type(value) is not type(current[field]) or value != current[field]
        ):
            raise ValueError(f"composite target value changed: {key}, {field}")


def validate_composite_target_comparison(
    source: Sequence[Mapping[str, object]],
    candidate: Sequence[Mapping[str, object]],
) -> None:
    """Check matching row identities and preservation of non-classification values.

    Existing columns cannot disappear; new columns are limited to the V33
    classification projection and its source-hash anchor. Existing values of
    those fields and content_hash may change on current rows. For rows whose
    source _is_current is False, all original values remain unchanged and
    added fields must be null. Other values, including SCD metadata when present,
    must retain their type and value. This intentionally does not verify hash
    correctness, classification correctness, table schema, historical hash
    policy, or completeness relative to external storage.
    """
    old, new = _index(source), _index(candidate)
    if old.keys() != new.keys():
        raise ValueError("composite target cohort differs")
    for key, previous in old.items():
        _compare_composite_row(key, previous, new[key])


def _silver_rows(
    rows: Sequence[Mapping[str, object]],
) -> dict[str, Mapping[str, object]]:
    indexed = _index(rows)
    if any(key[1] is not None for key in indexed):
        raise ValueError("expected unversioned Silver rows")
    return {identity: row for (identity, _), row in indexed.items()}


def _target_id(row: Mapping[str, object]) -> str:
    values = []
    for name in ("target_id", "chembl.target.target_id"):
        value = row.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid composite target identifier: {name}")
        values.append(value.strip())
    if not values or any(value != values[0] for value in values[1:]):
        raise ValueError("missing or conflicting composite target identifiers")
    return values[0]


def _require_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")
    return value


def _validate_seed_classification(
    row: Mapping[str, object], target: Mapping[str, object]
) -> None:
    """Check retained qualified seed fields against the candidate target."""
    for field in _V33_FIELDS:
        qualified = f"chembl.target.{field}"
        if qualified in row and (
            field not in target
            or type(row[qualified]) is not type(target[field])
            or row[qualified] != target[field]
        ):
            raise ValueError(f"composite seed classification differs: {field}")


def _validate_gold_projection(
    row: Mapping[str, object], gold_row: Mapping[str, object], target_id: str
) -> None:
    """Check the Gold target identity and its complete Silver projection."""
    if _target_id(gold_row) != target_id:
        raise ValueError("composite Gold target identifier differs")
    for field in COMPOSITE_CLASSIFICATION_V12_FIELDS:
        if (
            field not in row
            or field not in gold_row
            or type(row[field]) is not type(gold_row[field])
            or row[field] != gold_row[field]
        ):
            raise ValueError(f"composite Silver/Gold classification differs: {field}")


def _candidate_targets_by_id(
    rows: Sequence[Mapping[str, object]],
) -> dict[str, Mapping[str, object]]:
    """Index candidate targets by the unique business identifier."""
    targets = _silver_rows(rows)
    targets_by_id: dict[str, Mapping[str, object]] = {}
    for target_row in targets.values():
        target_id = _target_id(target_row)
        if target_id in targets_by_id:
            raise ValueError("duplicate candidate target identifier")
        targets_by_id[target_id] = target_row
    return targets_by_id


def _require_known_owner(row: Mapping[str, object]) -> None:
    if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
        raise ValueError(_UNKNOWN_OWNER)


def _validate_one_v33_binding(
    identity: str,
    row: Mapping[str, object],
    *,
    digest: str,
    targets_by_id: Mapping[str, Mapping[str, object]],
    gold: Mapping[str, Mapping[str, object]],
    seen: set[str],
) -> None:
    """Check one current Silver row against its candidate target and Gold."""
    target_id = _target_id(row)
    if target_id in seen:
        raise ValueError("duplicate composite target identifier")
    seen.add(target_id)
    target = targets_by_id.get(target_id)
    if target is None or target["entity_id"] != identity:
        raise ValueError("composite target has no matching candidate target")
    if target.get("target_class_profile_sha256") != digest:
        raise ValueError("candidate target profile binding differs")
    _require_known_owner(row)
    if row.get("target_class_profile_sha256") != digest:
        raise ValueError("composite target profile binding differs")
    if any(
        field not in row or not isinstance(row[field], (str, type(None)))
        for field in _V33_FIELDS
    ):
        raise ValueError("incomplete or invalid V33 composite classification")
    _validate_seed_classification(row, target)
    _validate_gold_projection(row, gold[identity], target_id)


def validate_composite_target_v33_bindings(
    composite_silver: Sequence[Mapping[str, object]],
    composite_gold: Sequence[Mapping[str, object]],
    target_silver: Sequence[Mapping[str, object]],
    *,
    profile_sha256: str,
) -> None:
    """Check current row linkage and the shared 1.2 Silver-to-Gold projection.

    Each composite row must resolve unambiguously to a candidate target with
    the same entity and profile. Any retained qualified ChEMBL classification
    fields must equal that target's fields. Composite's *unqualified* result is
    independently classified using enriched inputs and need not equal the
    standalone result. Its 1.2 Gold projection must equal Silver, including
    nulls. Closed Gold history is not reclassified or checked here.

    This is not a classifier replay, schema/physical check, proof of cohort
    completeness, or admission. Missing seed copies cannot prove their values;
    the caller must separately establish snapshot and profile authenticity.
    """
    digest = _require_sha256(profile_sha256, "profile_sha256")
    silver = _silver_rows(composite_silver)
    targets_by_id = _candidate_targets_by_id(target_silver)

    gold = {
        identity: row
        for (identity, _), row in _index(composite_gold).items()
        if row.get("_is_current") is not False
    }
    if silver.keys() != gold.keys():
        raise ValueError("current composite Silver/Gold cohorts differ")

    seen: set[str] = set()
    for identity, row in silver.items():
        _validate_one_v33_binding(
            identity,
            row,
            digest=digest,
            targets_by_id=targets_by_id,
            gold=gold,
            seen=seen,
        )


def _index_classifier_inputs(
    classifier_inputs: Sequence[TargetClassificationInput],
) -> dict[str, TargetClassificationInput]:
    """Reject repeated observations before comparing the replay cohort."""
    inputs: dict[str, TargetClassificationInput] = {}
    for item in classifier_inputs:
        if item.input_row_id in inputs:
            raise ValueError("duplicate composite classifier input identity")
        inputs[item.input_row_id] = item
    return inputs


def validate_composite_target_v33_classifier_replay(
    composite_silver: Sequence[Mapping[str, object]],
    classifier_inputs: Sequence[TargetClassificationInput],
    *,
    profile: LoadedIupharProfile,
    run_id: str,
    run_started_at: str,
) -> None:
    """Replay V33 fields and check completeness against actual feature origins.

    The caller must authenticate the loaded profile and pin the complete inputs
    actually passed to the original post-join classifier, together with its
    run ID and timestamp. This function cannot derive or authenticate those
    enriched inputs from a projected output; matching IDs alone is not proof
    of their origin. It creates no evidence or admission receipt. Call the
    separate binding, hash and historical checks as well.
    """
    digest = _require_sha256(profile.profile_sha256, "profile_sha256")
    if not isinstance(run_started_at, str) or "T" not in run_started_at:
        raise ValueError("classifier replay requires the original run timestamp")
    try:
        datetime.fromisoformat(run_started_at)
    except ValueError as error:
        raise ValueError("classifier replay requires a valid ISO timestamp") from error
    occurrence = composite_classification_run_id(run_id)
    inputs = _index_classifier_inputs(classifier_inputs)
    rows = _silver_rows(composite_silver)
    row_ids = [
        composite_classification_row_id(_target_id(row)) for row in rows.values()
    ]
    if len(set(row_ids)) != len(row_ids) or set(row_ids) != inputs.keys():
        raise ValueError("composite classifier input cohort differs")
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    for row, row_id in zip(rows.values(), row_ids, strict=True):
        item = inputs[row_id]
        if _target_id(item.business_data) != _target_id(row):
            raise ValueError("composite classifier input target differs")
        _require_known_owner(row)
        if row.get("target_class_profile_sha256") != digest:
            raise ValueError("composite target profile binding differs")
        _validate_classifier_completeness(
            row, item.business_data, OPTIONAL_ENRICHED_FEATURES
        )
        result = adapter.classify_record(
            item.business_data,
            input_row_id=row_id,
            run_id=occurrence,
            run_started_at=run_started_at,
        )
        if result.input_row_id != row_id:
            raise ValueError("composite classifier result identity differs")
        _validate_classifier_projection(row, result.projection, _V33_FIELDS)


def _source_hash_anchor(source: Mapping[str, object]) -> str:
    """Resolve the original source hash without accepting lost provenance."""
    if _SOURCE_HASH_FIELD not in source:
        if source.get("target_classification_owner") == COMPOSITE_CLASSIFICATION_OWNER:
            raise ValueError("classified source lacks source hash provenance")
        expected_anchor = source.get("content_hash")
    else:
        expected_anchor = source[_SOURCE_HASH_FIELD]
    return _require_sha256(expected_anchor, "source hash anchor")


def _validate_silver_hash_payload(
    hash_row: Mapping[str, object], row: Mapping[str, object], expected_anchor: str
) -> None:
    """Compare sealed business inputs and verify the persisted writer hash."""
    payload = {
        name: value
        for name, value in hash_row.items()
        if name != "content_hash" and not name.startswith("_")
    }
    persisted = {
        name: value
        for name, value in row.items()
        if name != "content_hash" and not name.startswith("_")
    }
    if payload.keys() != persisted.keys() or any(
        type(value) is not type(persisted[name]) or value != persisted[name]
        for name, value in payload.items()
    ):
        raise ValueError("composite Silver hash inputs differ from sealed frame")
    payload["source_content_hash"] = expected_anchor
    actual = _require_sha256(row.get("content_hash"), "composite content_hash")
    if actual != generate_content_hash(cast(JsonDict, payload), "composite_target"):
        raise ValueError("composite Silver content hash verification failed")


def validate_composite_target_v33_silver_hashes(
    pre_classification: Sequence[Mapping[str, object]],
    sealed_before_hash: Sequence[Mapping[str, object]],
    candidate_silver: Sequence[Mapping[str, object]],
) -> None:
    """Verify Silver's writer hash against pinned frames and its source anchor.

    ``pre_classification`` must be the independently pinned joined frame at the
    entrance to the classification stage; ``sealed_before_hash`` must be the
    independently pinned complete frame after finalization and sealing, before
    the writer hashes it. Neither can be reconstructed from candidate Gold.
    The first frame's retained source anchor, or its then-current content_hash
    if no anchor existed, must match both later frames. All nontechnical hash
    inputs must survive unchanged. This does not authenticate those frames,
    replay the classifier, or reconstruct a projected Gold hash.
    """
    before = _silver_rows(pre_classification)
    sealed = _silver_rows(sealed_before_hash)
    after = _silver_rows(candidate_silver)
    if before.keys() != sealed.keys() or before.keys() != after.keys():
        raise ValueError("hash input and candidate Silver cohorts differ")
    for identity, source in before.items():
        hash_row = sealed[identity]
        row = after[identity]
        if _target_id(source) != _target_id(hash_row) or _target_id(
            source
        ) != _target_id(row):
            raise ValueError("pre-classification target identifier differs")
        expected_anchor = _source_hash_anchor(source)
        if (
            hash_row.get(_SOURCE_HASH_FIELD) != expected_anchor
            or row.get(_SOURCE_HASH_FIELD) != expected_anchor
        ):
            raise ValueError("composite source hash binding differs")
        _require_known_owner(row)
        _require_known_owner(hash_row)
        if not {*_V33_FIELDS, *_METADATA_FIELDS}.issubset(row):
            raise ValueError("incomplete V33 composite Silver classification")
        _validate_silver_hash_payload(hash_row, row, expected_anchor)


__all__ = [
    "validate_composite_target_comparison",
    "validate_composite_target_v33_bindings",
    "validate_composite_target_v33_classifier_replay",
    "validate_composite_target_v33_silver_hashes",
]
