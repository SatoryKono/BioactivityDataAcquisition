"""Pure BioETL projection onto the existing offline classification kernel."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationBatch,
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.config.target_classification_profile import (
    target_classification_fields_for_version as fields_for_version,
)
from iuphar_target_class.effective_policy import (
    EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline import BatchResult, classify_batch
from iuphar_target_class.reviewed_enzyme_evidence import (
    ReviewedEnzymeEvidence,
    verify_reviewed_enzyme_sources,
)

from ._receipt_validation import validate_adapter_compatibility
from .adapter_inputs import adapt_inputs, prepare_ec_inputs, verify_candidate_projection
from .adapter_subclass_fields import SubclassProjection
from .candidate_cascade import CandidateCascade
from .detail_projection import project_batch_metrics
from .detail_projection import project_rows as _project_rows
from .detail_projection import row_result as _row_result
from .snapshot_loader import LoadedIupharProfile
from .snapshot_models import request_classification_identities


class IupharTargetClassificationAdapter:
    """Classify without HTTP or file writes after verified profile loading."""

    def __init__(
        self,
        profile: LoadedIupharProfile,
        *,
        table_contract: str = "3.1.0",
        joined_ec_sources: bool = False,
        reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None = None,
        candidate_cascade: CandidateCascade | None = None,
    ) -> None:
        validate_adapter_compatibility(profile, table_contract=table_contract)
        if candidate_cascade is not None and table_contract != "4.0.0":
            raise ValueError("Cascade requires the isolated V40 candidate contract")
        self._candidate_cascade = candidate_cascade
        self._profile = profile
        self._include_effective_subclass = table_contract in {"3.7.0", "4.0.0"}
        self._include_ec = table_contract in {"3.5.0", "3.6.0", "3.7.0", "4.0.0"}
        self._include_subclass = self._include_ec or table_contract == "3.4.0"
        self._include_extended = self._include_subclass or table_contract == "3.3.0"
        self._include_detail = self._include_extended or table_contract == "3.2.0"
        self._reviewed_enzyme_evidence = (
            reviewed_enzyme_evidence or verify_reviewed_enzyme_sources({})
            if table_contract == "3.6.0"
            else None
        )
        self._projection_version = (
            EFFECTIVE_SUBCLASS_V4_VERSION
            if table_contract == "4.0.0"
            else EFFECTIVE_SUBCLASS_VERSION
        )
        self._joined_ec_sources = joined_ec_sources
        self._component_identity_only_ec = (
            profile.rules_version in EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS
        )
        field_contract = "3.1.0" if table_contract == "3.0.0" else table_contract
        self._expected_fields = frozenset(fields_for_version(field_contract))
        self.profile_sha256 = profile.profile_sha256
        self.snapshot_id = profile.snapshot.snapshot.snapshot_id
        self.snapshot_manifest_sha256 = profile.snapshot.snapshot_manifest_sha256
        self.immutable_uri = profile.snapshot.immutable_uri

    def classify_record(
        self,
        business_data: Mapping[str, object],
        *,
        input_row_id: str,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationResult:
        """Classify one input through the canonical batch path."""
        batch = self.classify_batch(
            (TargetClassificationInput(input_row_id, business_data),),
            run_id=run_id,
            run_started_at=run_started_at,
        )
        return batch.results[0]

    def verify_candidate_decision(
        self,
        item: TargetClassificationInput,
        result: TargetClassificationResult,
        run_id: str,
        run_started_at: str,
    ) -> None:
        """Verify the exact versioned projection from the original input."""
        if not self._include_effective_subclass:
            raise ValueError(
                "candidate decision verification requires V37 or V40 effective subclass contract"
            )
        verify_candidate_projection(
            item,
            result,
            expected_fields=self._expected_fields,
            joined=self._joined_ec_sources,
            projection_version=self._projection_version,
            classify=lambda source: self.classify_record(
                source.business_data,
                input_row_id=source.input_row_id,
                run_id=run_id,
                run_started_at=run_started_at,
            ),
        )

    def _add_subclass_fields(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        classified: BatchResult,
        results: dict[str, TargetClassificationResult],
    ) -> None:
        SubclassProjection(
            self._profile,
            include_effective_subclass=self._include_effective_subclass,
            include_ec=self._include_ec,
            projection_version=self._projection_version,
            reviewed_enzyme_evidence=self._reviewed_enzyme_evidence,
            component_identity_only_ec=self._component_identity_only_ec,
            candidate_cascade=self._candidate_cascade,
            composite=self._joined_ec_sources,
        ).apply(inputs, classified, results)

    def classify_batch(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        *,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationBatch:
        """Classify the supplied inputs and seal their ordered projection identities."""
        identities = request_classification_identities(inputs, run_id, run_started_at)
        profile = self._profile
        if self._include_ec:
            inputs = prepare_ec_inputs(
                inputs,
                joined=self._joined_ec_sources,
                component_identity_only=self._component_identity_only_ec,
            )
        eligible, results = adapt_inputs(
            inputs,
            profile,
            include_detail=self._include_detail,
            include_extended=self._include_extended,
        )
        classified = classify_batch(
            tuple(eligible),
            snapshot=profile.snapshot.snapshot,
            provenance=RunProvenance(
                self.snapshot_id,
                profile.normalization_version,
                profile.rules_version,
                profile.classification_schema_version,
                profile.snapshot.retrieved_at,
                run_started_at,
                matching_policy_version=profile.matching_policy_version,
            ),
            run_id=run_id,
            extended_reference=profile.extended_reference,
            require_extended_reference=profile.extended_reference is not None,
            reviewed_enzyme_evidence=self._reviewed_enzyme_evidence,
        )
        results.update(
            _project_rows(
                classified,
                self.profile_sha256,
                include_detail=self._include_detail,
                include_extended=self._include_extended,
                extended_reference=profile.extended_reference,
                project_row=_row_result,
            )
        )
        if self._include_subclass:
            self._add_subclass_fields(inputs, classified, results)
        for result in results.values():
            if result.projection.keys() != self._expected_fields:
                raise ValueError(
                    "classification projection fields do not match table contract"
                )
        return TargetClassificationBatch(
            tuple(results[key] for key in identities),
            project_batch_metrics(classified.metrics, results, len(eligible)),
            self.profile_sha256,
        )


__all__ = ["IupharTargetClassificationAdapter", "validate_adapter_compatibility"]
