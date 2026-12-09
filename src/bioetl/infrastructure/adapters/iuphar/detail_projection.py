"""Project IUPHAR results onto the persisted target classification columns."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_classification_values import (
    project_classification_detail,
)
from bioetl.infrastructure.config.target_classification_profile import (
    TARGET_CLASSIFICATION_V33_FIELDS,
)
from iuphar_target_class.bioetl_input import plain_target_value as _plain
from iuphar_target_class.pipeline import BatchResult, RowResult
from iuphar_target_class.pipeline_io import render_batch
from iuphar_target_class.reference_annotations import (
    ExactScopeReference,
    validate_exact_scope_projection,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

FIELD_MAP = {
    "iuphar_target_id": "matched_target_id",
    "iuphar_class": "iuphar_class",
    "iuphar_match_status": "match_status",
    "iuphar_annotation_status": "iuphar_annotation_status",
    "local_class": "local_class",
    "effective_class": "effective_class",
    "effective_source": "effective_source",
    "decision_status": "decision_status",
}


def unclassified_result(
    row: TargetClassificationInput,
    profile_hash: str,
    reason: str,
    *,
    include_detail: bool,
    include_extended: bool = False,
) -> TargetClassificationResult:
    projection = dict.fromkeys(FIELD_MAP)
    projection["target_class_profile_sha256"] = profile_hash
    if include_detail:
        projection.update(detail_projection(None, computed=False))
    if include_extended:
        projection.update(dict.fromkeys(TARGET_CLASSIFICATION_V33_FIELDS))
    payloads: dict[str, object] = {
        "classification.json": [
            {
                "input_row_id": row.input_row_id,
                "status": "not_applicable",
                "reason": reason,
                "raw_fields": _plain(row.business_data),
            }
        ],
        "evidence.json": [],
        "candidates.json": [],
        "components.json": [],
        "diagnostics.json": [
            {"input_row_id": row.input_row_id, "code": reason, "level": "warning"}
        ],
        "metrics.json": {"rows": 1, "not_applicable": 1},
    }
    return TargetClassificationResult(
        row.input_row_id,
        projection,
        tuple(
            TargetClassificationArtifact(name, canonical_json_bytes(value))
            for name, value in payloads.items()
        ),
        (reason,),
    )


def detail_projection(row: object | None, *, computed: bool) -> dict[str, str | None]:
    """Return canonical detail text, or nulls when the row was not computed."""
    if not computed or row is None:
        return project_classification_detail(
            computed=False,
            iuphar_type_raw=None,
            annotation_status=None,
            family_ids=(),
            subclasses=(),
            paths=(),
            local_status=None,
            local_subclasses=(),
            local_rule_ids=(),
            effective_subclasses=(),
            conflict_codes=(),
            evidence_ids=((), ()),
        )
    if not isinstance(row, RowResult):
        raise TypeError("classification detail requires a row result")
    result = row.result
    annotation = row.annotation
    direct = row.direct
    subclass = result.iuphar_subclass
    return project_classification_detail(
        computed=result.input_validation_status != "invalid_input",
        iuphar_type_raw=result.iuphar_type_raw,
        annotation_status=result.iuphar_annotation_status,
        match_status=result.match_status,
        family_ids=annotation.family_ids if annotation is not None else (),
        subclasses=(subclass,) if subclass else (),
        paths=(
            tuple((item.family_id, item.root_to_leaf) for item in direct.paths)
            if direct is not None
            else ()
        ),
        local_status=result.local_status,
        local_subclasses=result.local_subclasses,
        local_rule_ids=result.local_rule_ids,
        effective_subclasses=result.effective_subclasses,
        conflict_codes=result.conflict_codes,
        evidence_ids=(result.match_evidence_ids, result.local_evidence_ids),
    )


def _extended_projection(
    output: RowResult,
    *,
    include_extended: bool,
    extended_reference: ExactScopeReference | None,
) -> dict[str, object | None]:
    """Validate and optionally attach V33 scalars; never invent annotations."""
    extended = {
        key: getattr(output.result, key) for key in TARGET_CLASSIFICATION_V33_FIELDS
    }
    if extended_reference is not None and not include_extended:
        raise ValueError("extended reference requires the V33 table contract")
    if extended_reference is not None:
        validate_exact_scope_projection(
            output.result,
            extended_reference,
            taxon=output.validated.taxon,
            entity=output.validated.target_kind,
        )
    elif any(value is not None for value in extended.values()):
        raise ValueError("extended classification reference validation unavailable")
    return extended if include_extended else {}


def row_result(
    batch: BatchResult,
    profile_hash: str,
    *,
    include_detail: bool,
    include_extended: bool = False,
    extended_reference: ExactScopeReference | None = None,
) -> TargetClassificationResult:
    """Project one classified batch row and preserve its rendered evidence."""
    output = batch.rows[0]
    projection = {
        key: getattr(output.result, source) for key, source in FIELD_MAP.items()
    }
    projection["target_class_profile_sha256"] = profile_hash
    if include_detail:
        projection.update(detail_projection(output, computed=True))
    projection.update(
        _extended_projection(
            output,
            include_extended=include_extended,
            extended_reference=extended_reference,
        )
    )
    return TargetClassificationResult(
        output.result.input_row_id,
        projection,
        tuple(
            TargetClassificationArtifact(name, value)
            for name, value in render_batch(
                batch,
                output_version="3.3.0" if extended_reference is not None else "3.1.0",
                extended_reference=extended_reference,
            ).items()
        ),
        tuple(
            dict.fromkeys(diagnostic.code for diagnostic in output.result.diagnostics)
        ),
    )


def project_batch_metrics(
    metrics: Mapping[str, int],
    results: Mapping[str, TargetClassificationResult],
    eligible: int,
) -> dict[str, int]:
    """Report classified and null counts from the persisted decisions."""
    classified = sum(
        bool(result.projection["effective_class"]) for result in results.values()
    )
    return {
        **metrics,
        "rows": len(results),
        "not_applicable": len(results) - eligible,
        "classified_rows": classified,
        "class_null": eligible - classified,
    }


def project_rows(
    classified: BatchResult,
    profile_sha256: str,
    *,
    include_detail: bool,
    include_extended: bool = False,
    extended_reference: ExactScopeReference | None = None,
    project_row: Callable[..., TargetClassificationResult] = row_result,
) -> dict[str, TargetClassificationResult]:
    """Project each batch row with its own diagnostics and metrics."""
    results: dict[str, TargetClassificationResult] = {}
    for row in classified.rows:
        invalid = row.result.input_validation_status == "invalid_input"
        one = BatchResult(
            rows=(row,),
            diagnostics=tuple(
                (key, value)
                for key, value in classified.diagnostics
                if key == row.result.input_row_id
            ),
            components=(),
            metrics={
                "rows": 1,
                "invalid_rows": int(invalid),
                "classified_rows": int(bool(row.result.effective_class)),
                "class_null": int(row.result.effective_class is None),
            },
            status="rejected" if invalid else "processed",
        )
        results[row.result.input_row_id] = project_row(
            one,
            profile_sha256,
            include_detail=include_detail,
            include_extended=include_extended,
            extended_reference=extended_reference,
        )
    return results
