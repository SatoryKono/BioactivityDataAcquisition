"""Versioned target transformers selected only by the enrich profile.

Default contract 3.1.0; explicit 3.2.0 is opt-in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.core.record_normalization_processor import (
    RecordNormalizationProcessor,
)
from bioetl.application.pipelines.chembl.target_transformer import TargetTransformer

if TYPE_CHECKING:
    from bioetl.domain.context import PipelineContext
from bioetl.domain.entities.chembl_target_classification import (
    TargetV31,
    TargetV32,
    TargetV33,
    TargetV34,
    TargetV35,
    TargetV36,
    TargetV37,
    TargetV40,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
    target_v34_normalization_profile,
    target_v35_normalization_profile,
    target_v36_normalization_profile,
    target_v37_normalization_profile,
    target_v40_normalization_profile,
)
from bioetl.domain.types import ContentHash, GoldRecord, JsonDict


class TargetClassifiedTransformer(TargetTransformer):
    """Keep the legacy target entity and optional-classified entity separate."""

    entity_class = TargetV31

    def _classification_contract(self) -> str:
        version = getattr(self._contract_policy, "active_version", None)
        if isinstance(version, str) and version in {
            "3.1.0",
            "3.2.0",
            "3.3.0",
            "3.4.0",
            "3.5.0",
            "3.6.0",
            "3.7.0",
            "4.0.0",
        }:
            return version
        raise ValueError(f"unknown classified target contract: {version}")

    def _build_record_normalizer(self) -> RecordNormalizationProcessor:
        profiles = {
            "3.1.0": target_v31_normalization_profile,
            "3.2.0": target_v32_normalization_profile,
            "3.3.0": target_v33_normalization_profile,
            "3.4.0": target_v34_normalization_profile,
            "3.5.0": target_v35_normalization_profile,
            "3.6.0": target_v36_normalization_profile,
            "3.7.0": target_v37_normalization_profile,
            "4.0.0": target_v40_normalization_profile,
        }
        profile = profiles[self._classification_contract()]()
        return RecordNormalizationProcessor(
            provider=self.provider,
            entity_type=self.entity_type,
            profile=profile,
            content_hash_policy_authoritative=True,
            content_hash_include_fields=frozenset(self._contract_policy.hash_include),
            content_hash_exclude_fields=frozenset(self._contract_policy.hash_exclude),
        )

    def _build_pre_silver_record(
        self,
        context: PipelineContext,
        entity_id: str,
        content_hash: str,
        index: int,
        business_data: JsonDict,
    ) -> GoldRecord:
        entity_class = {
            "3.1.0": TargetV31,
            "3.2.0": TargetV32,
            "3.3.0": TargetV33,
            "3.4.0": TargetV34,
            "3.5.0": TargetV35,
            "3.6.0": TargetV36,
            "3.7.0": TargetV37,
            "4.0.0": TargetV40,
        }[self._classification_contract()]
        entity = self._create_entity(
            entity_class,
            context,
            entity_id=entity_id,
            content_hash=content_hash,
            index=index,
            **business_data,
        )
        silver_record = self.entity_to_silver_record(entity)
        return self._postprocess_pre_silver_record(
            silver_record,
            business_data=business_data,
        )

    def compute_content_hash(
        self, business_data: JsonDict, *, exclude_none: bool = True
    ) -> ContentHash:
        """Use the same canonical V31 hash semantics as staged normalization."""
        del exclude_none
        return ContentHash(
            self._get_record_normalizer().compute_content_hash(business_data)
        )

    @classmethod
    def for_physical_contract(
        cls, contract_version: str
    ) -> type[TargetClassifiedTransformer]:
        """Return the enrich transformer for one physical contract."""
        if contract_version == "3.2.0":
            return TargetClassifiedDetailTransformer
        if contract_version == "3.3.0":
            return TargetClassifiedV33Transformer
        if contract_version == "3.4.0":
            return TargetClassifiedV34Transformer
        if contract_version == "4.0.0":
            return TargetClassifiedV40Transformer
        if contract_version == "3.7.0":
            return TargetClassifiedV37Transformer
        if contract_version == "3.6.0":
            return TargetClassifiedV36Transformer
        if contract_version == "3.5.0":
            return TargetClassifiedV35Transformer
        if contract_version == "3.1.0":
            return cls
        raise ValueError(f"unknown classified target contract: {contract_version}")


class TargetClassifiedDetailTransformer(TargetClassifiedTransformer):
    """Select the 3.2.0 entity and canonical detail normalization."""

    entity_class = TargetV32

    def _build_record_normalizer(self) -> RecordNormalizationProcessor:
        return RecordNormalizationProcessor(
            provider=self.provider,
            entity_type=self.entity_type,
            profile=target_v32_normalization_profile(),
            content_hash_policy_authoritative=True,
            content_hash_include_fields=frozenset(self._contract_policy.hash_include),
            content_hash_exclude_fields=frozenset(self._contract_policy.hash_exclude),
        )


class TargetClassifiedV33Transformer(TargetClassifiedTransformer):
    """Select the 3.3.0 entity and canonical reference normalization."""

    entity_class = TargetV33


class TargetClassifiedV34Transformer(TargetClassifiedTransformer):
    """Select the subclass decision entity and matching normalization profile."""

    entity_class = TargetV34


class TargetClassifiedV35Transformer(TargetClassifiedTransformer):
    """Select the EC decision entity and canonical source evidence."""

    entity_class = TargetV35


class TargetClassifiedV36Transformer(TargetClassifiedTransformer):
    """Select the versioned EC-derived effective Enzyme subclass."""

    entity_class = TargetV36


class TargetClassifiedV37Transformer(TargetClassifiedTransformer):
    """Select the complete versioned effective subclass projection."""

    entity_class = TargetV37


class TargetClassifiedV40Transformer(TargetClassifiedTransformer):
    """Select the projection with independent EC and family decisions."""

    entity_class = TargetV40


__all__ = [
    "TargetClassifiedDetailTransformer",
    "TargetClassifiedTransformer",
    "TargetClassifiedV33Transformer",
    "TargetClassifiedV34Transformer",
    "TargetClassifiedV35Transformer",
    "TargetClassifiedV36Transformer",
    "TargetClassifiedV37Transformer",
    "TargetClassifiedV40Transformer",
]
