"""Pure BioETL projection onto the existing offline classification kernel."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationBatch,
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_classification_values import (
    project_effective_class,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.config.target_classification_profile import (
    target_classification_fields_for_version,
)
from iuphar_target_class.bioetl_input import allows_preliminary_ec
from iuphar_target_class.identity_channels import candidate_business_fields
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline import BatchResult, classify_batch
from iuphar_target_class.reviewed_enzyme_evidence import (
    ReviewedEnzymeEvidence,
    verify_reviewed_enzyme_sources,
)

from .adapter_inputs import adapt_inputs
from .detail_projection import project_batch_metrics
from .detail_projection import project_rows as _project_rows
from .detail_projection import row_result as _row_result
from .ec_projection import prepare_ec_input
from .effective_enzyme_projection import add_enzyme_fields
from .snapshot_loader import LoadedIupharProfile
from .snapshot_models import (
    request_classification_identities,
    validate_adapter_compatibility,
)
from .subclass_projection import subclass_projection


class IupharTargetClassificationAdapter:
    """Classify without HTTP or file writes after verified profile loading."""

    def __init__(
        self,
        profile: LoadedIupharProfile,
        *,
        table_contract: str = "3.1.0",
        joined_ec_sources: bool = False,
        reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None = None,
    ) -> None:
        # Historical physical contracts remain usable. Extended policy and
        # shadow overlays require a snapshot-bound V33 reference.
        validate_adapter_compatibility(profile, table_contract=table_contract)
        self._profile = profile
        self._include_subclass = table_contract in {
            "3.4.0",
            "3.5.0",
            "3.6.0",
            "3.7.0",
            "4.0.0",
        }
        self._include_extended = self._include_subclass or table_contract == "3.3.0"
        self._include_detail = self._include_extended or table_contract == "3.2.0"
        self._include_ec = table_contract in {"3.5.0", "3.6.0", "3.7.0", "4.0.0"}
        self._reviewed_enzyme_evidence = (
            reviewed_enzyme_evidence or verify_reviewed_enzyme_sources({})
            if table_contract == "3.6.0"
            else None
        )
        self._include_effective_subclass = table_contract in {"3.7.0", "4.0.0"}
        self._projection_version = (
            EFFECTIVE_SUBCLASS_V4_VERSION
            if table_contract == "4.0.0"
            else EFFECTIVE_SUBCLASS_VERSION
        )
        self._joined_ec_sources = joined_ec_sources
        # 3.0 retains the historical adapter projection used by shadow mode.
        self._expected_fields = frozenset(
            target_classification_fields_for_version(
                "3.1.0" if table_contract == "3.0.0" else table_contract
            )
        )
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
        """Replay against the loaded V37 profile before hashing or publishing.

        Use only the original input. In particular the proposed provider id,
        family paths, release and subgroup never select their own reference.
        """
        if (
            not self._include_effective_subclass
            or self._projection_version != EFFECTIVE_SUBCLASS_VERSION
        ):
            raise ValueError("candidate decision verification requires V37")
        if (
            item.input_row_id != result.input_row_id
            or result.projection.keys() != self._expected_fields
        ):
            raise ValueError("candidate target projection identity mismatch")
        # Only the joined feature builder may supply other independently
        # bound channels. Re-imported table columns are never such channels.
        source = (
            item
            if self._joined_ec_sources
            else TargetClassificationInput(
                item.input_row_id, candidate_business_fields(item.business_data)
            )
        )
        expected = self.classify_batch(
            (source,), run_id=run_id, run_started_at=run_started_at
        ).results[0]
        row = {**item.business_data, **result.projection}
        if not valid_effective_subclasses(row, accepted=expected.projection):
            raise ValueError("invalid candidate target decision before write")

    def _add_subclass_fields(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        classified: BatchResult,
        results: dict[str, TargetClassificationResult],
    ) -> None:
        profile = self._profile
        rows_by_id = {row.result.input_row_id: row for row in classified.rows}
        release = profile.snapshot.manifest.get("provider_release")
        for item in inputs:
            result = results[item.input_row_id]
            row = rows_by_id.get(item.input_row_id)
            reason = (
                result.diagnostic_codes[0]
                if row is None and result.diagnostic_codes
                else None
            )
            extra = subclass_projection(
                item.business_data,
                row,
                release=release if isinstance(release, str) else None,
                snapshot_id=self.snapshot_id,
                profile_sha256=self.profile_sha256,
                rejected=reason,
                family_snapshot=profile.snapshot.snapshot,
            )
            if self._include_effective_subclass:
                extra.update(project_effective_class({**result.projection, **extra}))
            if self._include_ec:
                parent = row.result.effective_class if row else None
                add_enzyme_fields(
                    item.business_data,
                    extra.get("effective_class", parent),
                    extra,
                    allow_preliminary=allows_preliminary_ec(
                        profile.matching_policy_version
                    ),
                    proof=self._reviewed_enzyme_evidence,
                )
            if self._include_effective_subclass:
                extra.update(
                    project_effective_subclass(
                        {**item.business_data, **result.projection, **extra},
                        projection_version=self._projection_version,
                    )
                )
            results[item.input_row_id] = replace(
                result, projection={**result.projection, **extra}
            )

    def classify_batch(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        *,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationBatch:
        identities = request_classification_identities(inputs, run_id, run_started_at)
        profile = self._profile
        if self._include_ec:
            inputs = tuple(
                TargetClassificationInput(
                    item.input_row_id,
                    prepare_ec_input(
                        item.business_data, joined=self._joined_ec_sources
                    ),
                )
                for item in inputs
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
