"""Project subclass axes from the pinned profile and isolated candidate inputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization import target_curated_membership as curated
from bioetl.domain.normalization.target_channel_priority import CHANNEL_PRIORITY_SOURCE
from bioetl.domain.normalization.target_classification_values import (
    project_effective_class,
)
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from iuphar_target_class.bioetl_input import allows_preliminary_ec
from iuphar_target_class.effective_policy import candidate_local_projection
from iuphar_target_class.pipeline import BatchResult, RowResult
from iuphar_target_class.reviewed_enzyme_evidence import ReviewedEnzymeEvidence
from iuphar_target_class.subclass_locals import reviewed_working_after_normalized_class

from .candidate_cascade import CandidateCascade
from .channel_priority_projection import channel_priority_evidence
from .effective_enzyme_projection import add_enzyme_fields
from .snapshot_loader import LoadedIupharProfile
from .subclass_projection import subclass_projection
from .target_owner_refusal import project_qualified_owner


@dataclass(frozen=True, slots=True)
class SubclassProjection:
    """Project provider/EC and exact reviewed evidence before candidate fallback."""

    profile: LoadedIupharProfile
    include_effective_subclass: bool
    include_ec: bool
    projection_version: str
    reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None
    component_identity_only_ec: bool
    candidate_cascade: CandidateCascade | None
    composite: bool

    @property
    def v4(self) -> bool:
        """Select the candidate V4 effective-subclass contract."""
        return self.projection_version == EFFECTIVE_SUBCLASS_V4_VERSION

    def apply(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        classified: BatchResult,
        results: dict[str, TargetClassificationResult],
    ) -> None:
        """Apply source projections and candidate rules to each matched result in place."""
        rows_by_id = {row.result.input_row_id: row for row in classified.rows}
        for item in inputs:
            result = results[item.input_row_id]
            row = rows_by_id.get(item.input_row_id)
            projection = self._base(item, result, row)
            if self.v4:
                if (
                    self.composite
                    and row is not None
                    and projection.get("effective_source") == CHANNEL_PRIORITY_SOURCE
                ):
                    projection["target_subclass_evidence"] = channel_priority_evidence(
                        item.business_data, projection, row
                    )
                projection.update(self._candidate(item.business_data, projection))
            results[item.input_row_id] = replace(result, projection=projection)

    def _base(
        self,
        item: TargetClassificationInput,
        result: TargetClassificationResult,
        row: RowResult | None,
    ) -> dict[str, str | None]:
        profile = self.profile
        release = profile.snapshot.manifest.get("provider_release")
        codes = result.diagnostic_codes
        reason = codes[0] if row is None and codes else None
        extra = subclass_projection(
            item.business_data,
            row,
            release=release if isinstance(release, str) else None,
            snapshot_id=profile.snapshot.snapshot.snapshot_id,
            profile_sha256=profile.profile_sha256,
            rejected=reason,
            family_snapshot=profile.snapshot.snapshot,
            review_rules=curated.RULE if self.v4 else None,
        )
        if self.include_effective_subclass:
            extra.update(project_effective_class({**result.projection, **extra}))
        if self.v4:
            extra.update(
                candidate_local_projection(result.projection.get("local_class"))
            )
            extra.update(
                reviewed_working_after_normalized_class(
                    item.business_data,
                    row,
                    {**result.projection, **extra},
                    review_rules=curated.RULE,
                )
            )
        if self.include_ec:
            parent = row.result.effective_class if row else None
            add_enzyme_fields(
                item.business_data,
                extra.get("effective_class", parent),
                extra,
                allow_preliminary=allows_preliminary_ec(
                    profile.matching_policy_version
                ),
                proof=self.reviewed_enzyme_evidence,
                component_identity_only=self.component_identity_only_ec,
            )
        if self.include_effective_subclass:
            extra.update(
                project_effective_subclass(
                    {**item.business_data, **result.projection, **extra},
                    projection_version=self.projection_version,
                )
            )
        return {**result.projection, **extra}

    def _candidate(
        self, business: Mapping[str, object], projection: Mapping[str, object]
    ) -> dict[str, str | None]:
        row = {**business, **projection}
        # INTEGRATION_REMAINDER #15158: after the RF-003 merge, admitted
        # APPLY/HOLD/REJECT reasons replace the frozen 979 HOLD baseline.
        # Order stays owner → curated RF-002 → cascade. The 71-ID overlap
        # reconciliation uses those admitted decisions.
        if self.candidate_cascade is not None:
            owner = project_qualified_owner(
                self.candidate_cascade, row, composite=self.composite
            )
            if owner is not None:
                return owner
        output = curated.curated_projection(row)
        if self.candidate_cascade is not None:
            output.update(
                self.candidate_cascade.project(
                    {**row, **output}, composite=self.composite
                )
            )
        return output
