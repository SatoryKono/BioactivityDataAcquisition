"""Route input rows through the pinned IUPHAR input policy."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_working_subclass_sync import (
    owner_evidence,
    owner_source_row,
)
from iuphar_target_class.bioetl_input import (
    input_contract_for_policy as _input_contract,
)
from iuphar_target_class.bioetl_input import project_target_fields as _raw_fields
from iuphar_target_class.bioetl_input import target_input_eligibility as _eligibility
from iuphar_target_class.identity_channels import candidate_business_fields
from iuphar_target_class.models import RawTargetRow

from .detail_projection import unclassified_result
from .ec_projection import prepare_ec_input
from .snapshot_loader import LoadedIupharProfile


def candidate_replay_input(
    item: TargetClassificationInput,
    result: TargetClassificationResult,
    *,
    expected_fields: frozenset[str],
    joined: bool,
) -> TargetClassificationInput:
    """Bind a candidate to its input row and select the trusted replay channels."""
    if (
        item.input_row_id != result.input_row_id
        or result.projection.keys() != expected_fields
    ):
        raise ValueError("candidate target projection identity mismatch")
    # Only the joined feature builder supplies independently bound channels.
    # Re-imported table columns must never supply their own evidence.
    if joined:
        return item
    return TargetClassificationInput(
        item.input_row_id, candidate_business_fields(item.business_data)
    )


def verify_candidate_projection(
    item: TargetClassificationInput,
    result: TargetClassificationResult,
    *,
    expected_fields: frozenset[str],
    joined: bool,
    projection_version: str,
    classify: Callable[[TargetClassificationInput], TargetClassificationResult],
) -> None:
    """Replay the trusted original input and compare all projected fields."""
    source = candidate_replay_input(
        item, result, expected_fields=expected_fields, joined=joined
    )
    expected = classify(source)
    row: Mapping[str, object] = {**item.business_data, **result.projection}
    if owner_evidence(row):
        row = owner_source_row(row)
    if not valid_effective_subclasses(
        row,
        accepted=expected.projection,
        projection_version=projection_version,
        owner_layer="composite_silver_classification_projection"
        if joined
        else "target_silver",
    ):
        raise ValueError("invalid candidate target decision before write")


def prepare_ec_inputs(
    inputs: tuple[TargetClassificationInput, ...],
    *,
    joined: bool,
    component_identity_only: bool = False,
) -> tuple[TargetClassificationInput, ...]:
    """Prepare the EC evidence for each row without changing identity or order."""
    return tuple(
        TargetClassificationInput(
            item.input_row_id,
            prepare_ec_input(
                item.business_data,
                joined=joined,
                component_identity_only=component_identity_only,
            ),
        )
        for item in inputs
    )


def adapt_inputs(
    inputs: tuple[TargetClassificationInput, ...],
    profile: LoadedIupharProfile,
    *,
    include_detail: bool,
    include_extended: bool = False,
) -> tuple[list[RawTargetRow], dict[str, TargetClassificationResult]]:
    """Partition eligible provider rows from explicitly rejected classification inputs."""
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
