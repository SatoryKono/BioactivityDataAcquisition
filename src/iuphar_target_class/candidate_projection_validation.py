"""Validate saved candidate projections against a separately loaded reference."""

from __future__ import annotations

import json
from dataclasses import fields

from .models import RawTargetRow, RunProvenance
from .pipeline import IndexedSnapshot, classify_batch
from .reference_annotations import (
    ReferenceProjection,
    validate_saved_reference_projection,
)
from .reference_catalog import Provenance


def validate_saved_candidate_projections(
    content: bytes,
    rows: tuple[RawTargetRow, ...],
    *,
    snapshot: IndexedSnapshot,
    provenance: RunProvenance,
    run_id: str,
) -> None:
    """Check persisted scopes against a fresh match and pinned reference facts.

    This is independent of saved JSON context, not an independent matcher.
    It grants neither curator acceptance nor production admission.
    """
    reference = snapshot.accepted_reference
    if reference is None:
        raise ValueError("candidate reference is missing")
    try:
        document = json.loads(content)
        saved_rows = document["reference_companion"]["rows"]
        saved_snapshot = document["snapshot_id"]
        if not isinstance(saved_rows, list):
            raise ValueError("candidate projections must be a list")
        saved = {row["input_row_id"]: row["projection"] for row in saved_rows}
        batch = classify_batch(
            rows, snapshot=snapshot, provenance=provenance, run_id=run_id
        )
        expected = {
            row.result.input_row_id: row.reference_projection for row in batch.rows
        }
        if len(saved) != len(saved_rows) or saved.keys() != expected.keys():
            raise ValueError("candidate projection row identities differ")
        if saved_snapshot != snapshot.snapshot_id:
            raise ValueError("candidate projection snapshot differs")
        for identity, scope in expected.items():
            raw = saved[identity]
            if scope is None:
                if raw is not None:
                    raise ValueError("invalid input has a candidate projection")
                continue
            if not isinstance(raw, dict) or set(raw) != {
                f.name for f in fields(ReferenceProjection)
            }:
                raise ValueError("invalid candidate projection fields")
            raw = dict(raw)
            raw["candidate_ids"] = tuple(raw["candidate_ids"])
            raw["provenance"] = tuple(Provenance(**item) for item in raw["provenance"])
            projection = ReferenceProjection(**raw)
            validate_saved_reference_projection(
                projection,
                reference,
                snapshot_id=saved_snapshot,
                expected_snapshot_id=snapshot.snapshot_id,
                candidate_ids=scope.candidate_ids,
                taxon=scope.taxon,
                entity=scope.entity,
                component=scope.component,
            )
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("invalid saved candidate projections") from error
