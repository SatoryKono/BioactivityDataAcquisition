"""Project subclass axes from the pinned profile and isolated candidate inputs."""

from __future__ import annotations

import json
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
from bioetl.domain.normalization.target_owner_qualification import _ACTIVE
from bioetl.domain.normalization.target_working_subclass_sync import (
    owner_evidence,
    owner_source_row,
    owner_unchanged_evidence,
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
from .target_owner_human_admission import human_owner_qualification
from .target_owner_refusal import project_qualified_owner


def _owner_applied(changes: Mapping[str, object]) -> bool:
    raw = changes.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return False
    data = json.loads(raw)
    return isinstance(data, dict) and "owner_admission" in data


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
        cascade = self.candidate_cascade
        if (
            self.v4
            and cascade is not None
            and cascade.owner_raw
            and _ACTIVE.get() is None
        ):
            with human_owner_qualification(cascade.owner_raw, cascade.resolver.policy):
                self._apply_rows(inputs, classified, results)
            return
        self._apply_rows(inputs, classified, results)

    def _apply_rows(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        classified: BatchResult,
        results: dict[str, TargetClassificationResult],
    ) -> None:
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
        output: dict[str, str | None] = {}
        if self.candidate_cascade is not None:
            owner = project_qualified_owner(
                self.candidate_cascade, row, composite=self.composite
            )
            if owner:
                if _owner_applied(owner):
                    self._seal_final_owner(business, projection, owner)
                    return owner
                output.update(owner)
                row = {**row, **owner}
        curated_changes = curated.curated_projection(row)
        output.update(curated_changes)
        row = {**row, **curated_changes}
        if self.candidate_cascade is not None:
            output.update(self.candidate_cascade.project(row, composite=self.composite))
        self._seal_final_owner(business, projection, output)
        self._seal_unchanged_owner({**business, **projection, **output})
        return output

    def _seal_final_owner(
        self,
        business: Mapping[str, object],
        projection: Mapping[str, object],
        output: Mapping[str, str | None],
    ) -> None:
        """Publish the final owner write projection and freeze later seals."""
        scope = _ACTIVE.get()
        row = owner_source_row({**business, **projection, **output})
        if scope is None or not owner_evidence(row):
            return
        target = row.get("target_id")
        if not isinstance(target, str):
            raise ValueError("owner projection requires target_id")
        layers = (
            (
                "composite_silver_classification_projection",
                "composite_gold_classification_projection",
            )
            if self.composite
            else ("target_silver", "target_gold")
        )
        scope.publish_final(layers, target, row)

    def _seal_unchanged_owner(self, row: Mapping[str, object]) -> None:
        """Seal a metadata-only owner refusal after the final candidate projection."""
        scope = _ACTIVE.get()
        if scope is None or not owner_unchanged_evidence(row):
            return
        target = row.get("target_id")
        if not isinstance(target, str):
            return
        layers = (
            (
                "composite_silver_classification_projection",
                "composite_gold_classification_projection",
            )
            if self.composite
            else ("target_silver", "target_gold")
        )
        if scope.sealed.get(layers[0], {}).get(target) is not None:
            return
        scope.seal(layers, target, owner_source_row(row))
