"""Check isolated composite target snapshots; this is not admission validation.

Each check has a deliberately limited scope. None authenticates its inputs,
establishes a canonical complete table, or admits a promotion. Callers must
provide independently pinned, complete frozen snapshots and other evidence.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast

from bioetl.domain.behavior.identity_service import generate_content_hash
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    OPTIONAL_ENRICHED_FEATURES,
    composite_classification_row_id,
    composite_classification_run_id,
    target_classification_fields_for_version,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile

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
        key = (identity, version)
        if key in indexed:
            raise ValueError("duplicate composite target identity/version")
        indexed[key] = row
    return indexed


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
        current = new[key]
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


def _silver_rows(
    rows: Sequence[Mapping[str, object]],
) -> dict[str, Mapping[str, object]]:
    indexed = _index(rows)
    if any(version is not None for _, version in indexed):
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
    targets = _silver_rows(target_silver)
    targets_by_id: dict[str, Mapping[str, object]] = {}
    for target_row in targets.values():
        target_id = _target_id(target_row)
        if target_id in targets_by_id:
            raise ValueError("duplicate candidate target identifier")
        targets_by_id[target_id] = target_row

    gold = {
        identity: row
        for (identity, _), row in _index(composite_gold).items()
        if row.get("_is_current") is not False
    }
    if silver.keys() != gold.keys():
        raise ValueError("current composite Silver/Gold cohorts differ")

    seen: set[str] = set()
    for identity, row in silver.items():
        target_id = _target_id(row)
        if target_id in seen:
            raise ValueError("duplicate composite target identifier")
        seen.add(target_id)
        target = targets_by_id.get(target_id)
        if target is None or target["entity_id"] != identity:
            raise ValueError("composite target has no matching candidate target")
        if target.get("target_class_profile_sha256") != digest:
            raise ValueError("candidate target profile binding differs")
        if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
            raise ValueError("composite target classification owner is unknown")
        if row.get("target_class_profile_sha256") != digest:
            raise ValueError("composite target profile binding differs")
        if any(
            field not in row or not isinstance(row[field], (str, type(None)))
            for field in _V33_FIELDS
        ):
            raise ValueError("incomplete or invalid V33 composite classification")
        for field in _V33_FIELDS:
            qualified = f"chembl.target.{field}"
            if qualified in row and (
                field not in target
                or type(row[qualified]) is not type(target[field])
                or row[qualified] != target[field]
            ):
                raise ValueError(f"composite seed classification differs: {field}")
        gold_row = gold[identity]
        if _target_id(gold_row) != target_id:
            raise ValueError("composite Gold target identifier differs")
        for field in COMPOSITE_CLASSIFICATION_V12_FIELDS:
            if (
                field not in row
                or field not in gold_row
                or type(row[field]) is not type(gold_row[field])
                or row[field] != gold_row[field]
            ):
                raise ValueError(
                    f"composite Silver/Gold classification differs: {field}"
                )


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
    inputs: dict[str, TargetClassificationInput] = {}
    for item in classifier_inputs:
        if item.input_row_id in inputs:
            raise ValueError("duplicate composite classifier input identity")
        inputs[item.input_row_id] = item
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
        if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
            raise ValueError("composite target classification owner is unknown")
        if row.get("target_class_profile_sha256") != digest:
            raise ValueError("composite target profile binding differs")
        origins = item.business_data.get("feature_origins")
        if not isinstance(origins, (list, tuple)) or any(
            not isinstance(origin, Mapping)
            or not isinstance(origin.get("feature_id"), str)
            or type(origin.get("present")) is not bool
            for origin in origins
        ):
            raise ValueError("composite classifier feature origins are incomplete")
        if not set(OPTIONAL_ENRICHED_FEATURES).issubset(
            origin["feature_id"] for origin in origins
        ):
            raise ValueError("composite classifier feature origins are incomplete")
        absent = [
            feature
            for feature in OPTIONAL_ENRICHED_FEATURES
            if not any(
                origin["feature_id"] == feature and origin["present"]
                for origin in origins
            )
        ]
        if row.get("target_classification_completeness") != (
            "limited" if absent else "full"
        ) or row.get("target_classification_absent_features") != json.dumps(
            absent, separators=(",", ":")
        ):
            raise ValueError("composite classifier completeness metadata differs")
        result = adapter.classify_record(
            item.business_data,
            input_row_id=row_id,
            run_id=occurrence,
            run_started_at=run_started_at,
        )
        if result.input_row_id != row_id:
            raise ValueError("composite classifier result identity differs")
        for field in _V33_FIELDS:
            if field not in result.projection or field not in row:
                raise ValueError(
                    f"composite classifier projection is incomplete: {field}"
                )
            expected = result.projection[field]
            if expected is not None:
                if not isinstance(expected, str):
                    raise ValueError(f"invalid classifier projection type: {field}")
                expected = expected.strip() or None
            if type(row[field]) is not type(expected) or row[field] != expected:
                raise ValueError(f"composite classifier replay differs: {field}")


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
        if _SOURCE_HASH_FIELD not in source:
            if (
                source.get("target_classification_owner")
                == COMPOSITE_CLASSIFICATION_OWNER
            ):
                raise ValueError("classified source lacks source hash provenance")
            expected_anchor = source.get("content_hash")
        else:
            expected_anchor = source[_SOURCE_HASH_FIELD]
        expected_anchor = _require_sha256(expected_anchor, "source hash anchor")
        if (
            hash_row.get(_SOURCE_HASH_FIELD) != expected_anchor
            or row.get(_SOURCE_HASH_FIELD) != expected_anchor
        ):
            raise ValueError("composite source hash binding differs")
        if (
            row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER
            or hash_row.get("target_classification_owner")
            != COMPOSITE_CLASSIFICATION_OWNER
        ):
            raise ValueError("composite target classification owner is unknown")
        if not {*_V33_FIELDS, *_METADATA_FIELDS}.issubset(row):
            raise ValueError("incomplete V33 composite Silver classification")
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


__all__ = [
    "validate_composite_target_comparison",
    "validate_composite_target_v33_bindings",
    "validate_composite_target_v33_classifier_replay",
    "validate_composite_target_v33_silver_hashes",
]
