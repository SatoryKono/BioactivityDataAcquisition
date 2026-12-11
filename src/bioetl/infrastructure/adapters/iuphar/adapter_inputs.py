"""Route input rows through the pinned IUPHAR input policy."""

from __future__ import annotations

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
from iuphar_target_class.bioetl_input import (
    input_contract_for_policy as _input_contract,
)
from iuphar_target_class.bioetl_input import project_target_fields as _raw_fields
from iuphar_target_class.bioetl_input import target_input_eligibility as _eligibility
from iuphar_target_class.models import RawTargetRow

from .detail_projection import unclassified_result
from .snapshot_loader import LoadedIupharProfile


def adapt_inputs(
    inputs: tuple[TargetClassificationInput, ...],
    profile: LoadedIupharProfile,
    *,
    include_detail: bool,
    include_extended: bool = False,
) -> tuple[list[RawTargetRow], dict[str, TargetClassificationResult]]:
    results: dict[str, TargetClassificationResult] = {}
    eligible: list[RawTargetRow] = []
    for row in inputs:
        taxon, reason = _eligibility(
            row.business_data,
            profile.snapshot.species_taxon_ids,
            policy=profile.matching_policy_version,
        )
        if reason is not None:
            results[row.input_row_id] = unclassified_result(
                row,
                profile.profile_sha256,
                reason,
                include_detail=include_detail,
                include_extended=include_extended,
            )
        else:
            fields = _raw_fields(
                row.business_data,
                taxon,
                input_contract_version=_input_contract(profile.matching_policy_version),
                matching_policy_version=profile.matching_policy_version,
            )
            eligible.append(RawTargetRow(row.input_row_id, fields, "protein"))
    return eligible, results
