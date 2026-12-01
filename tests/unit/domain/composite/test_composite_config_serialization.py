# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Regression snapshots for CompositeConfig serialization."""

from __future__ import annotations

import pytest

from bioetl.domain.composite.config import (
    AggregationConfig,
    AggregationFieldSpec,
    AggregationFunction,
    ColumnGroupConfig,
    CompositeConfig,
    CompositeDQConfig,
    CrossValidationConfig,
    DependencyConfig,
    DQOverrideConfig,
    EnricherCardinality,
    EnricherConfig,
    ExecutionConfig,
    LineageConfig,
    MergeConfig,
    SeedConfig,
)
from bioetl.domain.composite.config_composite_section_decoders import (
    build_cross_validation_config,
    build_dq_config,
    build_execution_config,
    build_lineage_config,
)
from bioetl.domain.composite.cross_validation import (
    ComparisonMethod,
    EnricherFieldPairing,
    FieldComparisonSpec,
)
from bioetl.domain.composite.strategy import ConflictResolution, MergeStrategy


pytestmark = pytest.mark.unit


def _build_composite_config() -> CompositeConfig:
    return CompositeConfig(
        name="composite_publication",
        version="1.0.0",
        seed=SeedConfig(
            pipeline="chembl_publication",
            output_keys=("doi", "pmid"),
            silver_table="silver/chembl/publication",
        ),
        dependencies=(
            DependencyConfig(
                pipeline="chembl_document",
                join_keys=("doi",),
                required=False,
                timeout_seconds=600,
                silver_table="silver/chembl/document",
                filter_fields=("doi",),
            ),
        ),
        enrichers=(
            EnricherConfig(
                pipeline="crossref_publication",
                join_keys=("doi",),
                required=True,
                timeout_seconds=900,
            ),
        ),
        merge=MergeConfig(
            strategy=MergeStrategy.LEFT_OUTER,
            conflict_resolution=ConflictResolution.SEED_PRIORITY,
            output_silver_path="silver/composite/publication",
            output_gold_path="gold/composite/publication",
            sort_by_silver=("doi",),
            sort_by_gold=("doi",),
        ),
    )


def test_composite_config_to_dict_snapshot() -> None:
    config = _build_composite_config()
    payload = config.to_dict()

    assert payload["name"] == "composite_publication"
    assert payload["version"] == "1.0.0"
    assert payload["seed"] == {
        "pipeline": "chembl_publication",
        "output_keys": ["doi", "pmid"],
        "silver_table": "silver/chembl/publication",
        "limit": None,
    }
    assert payload["dependencies"][0]["pipeline"] == "chembl_document"
    assert payload["dependencies"][0]["filter_fields"] == ["doi"]
    assert payload["enrichers"][0]["pipeline"] == "crossref_publication"
    assert payload["enrichers"][0]["timeout_seconds"] == 900
    assert payload["enrichers"][0]["cardinality"] == "one_to_one"
    assert payload["merge"]["strategy"] == "left_outer"
    assert payload["merge"]["sort_by_silver"] == ["doi"]
    assert payload["merge"]["preserve_all_sources"] is False
    # Lossless surface includes top-level runtime blocks.
    assert set(payload) >= {
        "dq",
        "execution",
        "lineage",
        "cross_validation",
        "expected_normalization_profile_hash",
        "merge",
        "seed",
        "enrichers",
        "dependencies",
    }
    assert payload["expected_normalization_profile_hash"] is None
    assert "gold_contract_version" not in payload


def test_composite_config_from_dict_roundtrip_snapshot() -> None:
    original = _build_composite_config()
    serialized = original.to_dict()

    restored = CompositeConfig.from_dict(serialized)

    assert restored.to_dict() == serialized
    assert restored.name == original.name
    assert restored.version == original.version
    assert restored.seed.output_keys == original.seed.output_keys
    assert restored.merge.strategy == original.merge.strategy
    assert restored.merge.conflict_resolution == original.merge.conflict_resolution


def test_composite_config_roundtrips_expected_normalization_profile_hash() -> None:
    """Non-empty expected_normalization_profile_hash must survive to_dict/from_dict."""
    hash_value = "db230eaacf6b465d10099a22726ffa85671fd8243ad5feda26f4d94f6ce4b824"
    original = CompositeConfig(
        name="composite_activity",
        version="1.0.0",
        seed=SeedConfig(
            pipeline="chembl_activity",
            output_keys=("activity_id", "molecule_id"),
            silver_table="silver/chembl/activity",
        ),
        enrichers=(
            EnricherConfig(
                pipeline="chembl_compound_record",
                join_keys=("molecule_id",),
                required=False,
            ),
        ),
        merge=MergeConfig(
            strategy=MergeStrategy.LEFT_OUTER,
            conflict_resolution=ConflictResolution.SEED_PRIORITY,
            output_silver_path="silver/composite/activity",
            output_gold_path="gold/composite/activity",
            sort_by_silver=("activity_id",),
            sort_by_gold=("activity_id",),
        ),
        expected_normalization_profile_hash=hash_value,
    )

    restored = CompositeConfig.from_dict(original.to_dict())

    assert restored.expected_normalization_profile_hash == hash_value
    assert restored.to_dict()["expected_normalization_profile_hash"] == hash_value


def test_composite_config_codec_roundtrips_all_business_sections() -> None:
    config = CompositeConfig(
        name="composite_publication",
        version="2.0.0",
        seed=SeedConfig(
            pipeline="chembl_publication",
            output_keys=("doi",),
            silver_table="silver/chembl/publication",
            limit=100,
        ),
        dependencies=(
            DependencyConfig(
                pipeline="chembl_document",
                join_keys=("doi",),
                silver_table="silver/chembl/document",
            ),
        ),
        enrichers=(
            EnricherConfig(
                pipeline="openalex_publication",
                join_keys=("doi",),
                required=True,
                cardinality=EnricherCardinality.MANY_TO_ONE,
                aggregation=AggregationConfig(
                    group_by="doi",
                    order_by=("publication_year",),
                    fields=(
                        AggregationFieldSpec(
                            source_field="concept_name",
                            agg_function=AggregationFunction.COLLECT_SET,
                            filter_condition="concept_name IS NOT NULL",
                            output_field="concepts",
                        ),
                    ),
                ),
            ),
        ),
        merge=MergeConfig(
            strategy=MergeStrategy.LEFT_OUTER,
            conflict_resolution=ConflictResolution.SEED_PRIORITY,
            output_silver_path="silver/composite/publication",
            output_gold_path="gold/composite/publication",
            column_groups=(
                ColumnGroupConfig(
                    name="identity",
                    fields=("doi", "pmid"),
                    provider_order=("chembl", "openalex"),
                ),
            ),
        ),
        dq=CompositeDQConfig(
            soft_fail_threshold=0.2,
            hard_fail_threshold=0.6,
            strict_validation=True,
            invalid_record_policy="skip",
            required_fields=("doi", "title"),
            enricher_overrides={
                "openalex_publication": DQOverrideConfig(
                    soft_fail_threshold=0.25,
                    hard_fail_threshold=0.65,
                )
            },
        ),
        execution=ExecutionConfig(
            max_concurrency=2,
            checkpoint_enabled=False,
            retry_max_attempts=5,
            retry_backoff_multiplier=1.5,
        ),
        lineage=LineageConfig(
            track_field_sources=True,
            track_timestamps=False,
            track_status=True,
            provider_lookup_fields={"openalex": {"doi": "doi"}},
            track_source_for_fields=("title",),
        ),
        cross_validation=CrossValidationConfig(
            warning_threshold=1,
            error_threshold=3,
            quarantine_threshold=2,
            fuzzy_threshold=0.9,
            numeric_tolerance=0.05,
            enricher_pairings=(
                EnricherFieldPairing(
                    enricher_pipeline="openalex_publication",
                    fields=(
                        FieldComparisonSpec(
                            field_name="title",
                            method=ComparisonMethod.FUZZY,
                            threshold=0.9,
                        ),
                    ),
                ),
            ),
        ),
    )

    payload = config.to_dict()
    restored = CompositeConfig.from_dict(payload)

    assert restored.to_dict() == payload
    assert payload["enrichers"][0]["aggregation"] == {
        "group_by": "doi",
        "order_by": ["publication_year"],
        "fields": [
            {
                "source_field": "concept_name",
                "agg_function": "collect_set",
                "filter_condition": "concept_name IS NOT NULL",
                "output_field": "concepts",
            }
        ],
    }
    assert payload["merge"]["column_groups"][0]["name"] == "identity"
    assert payload["dq"]["strict_validation"] is True
    assert payload["dq"]["invalid_record_policy"] == "skip"
    assert restored.dq.strict_validation is True
    assert restored.dq.invalid_record_policy == "skip"
    assert payload["dq"]["enricher_overrides"]["openalex_publication"] == {
        "soft_fail_threshold": 0.25,
        "hard_fail_threshold": 0.65,
    }
    assert payload["cross_validation"]["enricher_pairings"][0]["fields"] == [
        {"field_name": "title", "method": "fuzzy", "threshold": 0.9}
    ]


def test_composite_section_decoders_fail_closed_on_invalid_nested_shapes() -> None:
    # CR stream #8644 composite-014: reject malformed nested shapes at boundary.
    with pytest.raises(
        ValueError, match=r"enricher_overrides\[ignored\] must be a dictionary"
    ):
        build_dq_config(
            {
                "required_fields": ["doi"],
                "enricher_overrides": {
                    "openalex": {
                        "soft_fail_threshold": 0.2,
                        "hard_fail_threshold": 0.7,
                    },
                    "ignored": "not-an-object",
                },
            }
        )

    with pytest.raises(
        ValueError, match=r"provider_lookup_fields\[ignored\] must be a mapping"
    ):
        build_lineage_config(
            {
                "provider_lookup_fields": {
                    "openalex": {"work_id": "id"},
                    "ignored": "not-an-object",
                },
                "track_source_for_fields": ["title"],
            }
        )

    with pytest.raises(ValueError, match="enricher_pairings"):
        build_cross_validation_config({"enricher_pairings": "not-a-list"})
    with pytest.raises(ValueError, match="must be a dictionary"):
        build_cross_validation_config({"enricher_pairings": ["bad"]})
    with pytest.raises(ValueError, match="must be a dictionary"):
        build_cross_validation_config(
            {
                "enricher_pairings": [
                    "not-an-object",
                    {
                        "enricher_pipeline": "openalex_publication",
                        "fields": [
                            {
                                "field_name": "doi",
                                "method": ComparisonMethod.EXACT,
                                "threshold": 0.0,
                            },
                        ],
                    },
                ]
            }
        )

    with pytest.raises(ValueError, match="fields entries must be dictionaries"):
        build_cross_validation_config(
            {
                "enricher_pairings": [
                    {
                        "enricher_pipeline": "openalex_publication",
                        "fields": [
                            "not-an-object",
                            {
                                "field_name": "doi",
                                "method": ComparisonMethod.EXACT,
                                "threshold": 0.0,
                            },
                        ],
                    },
                ]
            }
        )

    # Valid payloads still decode successfully.
    dq = build_dq_config(
        {
            "required_fields": ["doi"],
            "strict_validation": True,
            "invalid_record_policy": "skip",
            "enricher_overrides": {
                "openalex": {
                    "soft_fail_threshold": 0.2,
                    "hard_fail_threshold": 0.7,
                },
            },
        }
    )
    assert dq.strict_validation is True
    assert dq.invalid_record_policy == "skip"
    execution = build_execution_config({})
    lineage = build_lineage_config(
        {
            "provider_lookup_fields": {
                "openalex": {"work_id": "id"},
            },
            "track_source_for_fields": ["title"],
        }
    )
    cross_validation = build_cross_validation_config(
        {
            "enricher_pairings": [
                {
                    "enricher_pipeline": "openalex_publication",
                    "fields": [
                        {
                            "field_name": "doi",
                            "method": ComparisonMethod.EXACT,
                            "threshold": 0.0,
                        },
                    ],
                },
            ]
        }
    )

    assert set(dq.enricher_overrides) == {"openalex"}
    assert execution.max_concurrency == 4
    assert lineage.provider_lookup_fields == {"openalex": {"work_id": "id"}}
    assert cross_validation.enricher_pairings[0].fields[0].method is (
        ComparisonMethod.EXACT
    )


def test_composite_decoder_uses_defaults_when_optional_sections_are_absent() -> None:
    payload = _build_composite_config().to_dict()
    for section in ("dq", "execution", "lineage", "cross_validation"):
        payload.pop(section)

    restored = CompositeConfig.from_dict(payload)

    assert restored.dq == CompositeDQConfig()
    assert restored.execution == ExecutionConfig()
    assert restored.lineage == LineageConfig()
    assert restored.cross_validation == CrossValidationConfig()


def test_cross_validation_decoder_fail_closed_on_malformed_nested_values() -> None:
    """CR #8644 composite-014: reject malformed collection shapes at the boundary."""
    with pytest.raises(ValueError, match="enricher_pairings must be a sequence"):
        build_cross_validation_config({"enricher_pairings": "not-a-sequence"})

    with pytest.raises(ValueError, match="fields must be a sequence"):
        build_cross_validation_config(
            {
                "enricher_pairings": [
                    {
                        "enricher_pipeline": "openalex_publication",
                        "fields": "not-a-sequence",
                    }
                ]
            }
        )


def test_composite_merge_column_groups_optional_paths() -> None:
    """Cover merge.column_groups None/empty/list decoding (CR #8644)."""
    base: dict[str, object] = {
        "name": "c",
        "version": "1",
        "seed": {"pipeline": "seed", "output_keys": ["id"], "silver_table": "s"},
        "dependencies": [
            {
                "pipeline": "dep",
                "output_keys": ["id"],
                "join_keys": ["id"],
                "silver_table": "d",
            }
        ],
        "enrichers": [],
        "merge": {
            "strategy": "left_outer",
            "conflict_resolution": "seed_priority",
            "output_silver_path": "silver/c",
            "output_gold_path": "gold/c",
        },
    }
    assert CompositeConfig.from_dict(base).merge.column_groups == ()

    empty = dict(base)
    empty["merge"] = {**base["merge"], "column_groups": []}  # type: ignore[index]
    assert CompositeConfig.from_dict(empty).merge.column_groups == ()

    groups = dict(base)
    groups["merge"] = {
        **base["merge"],  # type: ignore[dict-item]
        "column_groups": [{"name": "ids", "fields": ["id"]}],
    }
    assert len(CompositeConfig.from_dict(groups).merge.column_groups) == 1


@pytest.mark.parametrize("policy", ["discard", "", "QUARANTINE"])
def test_invalid_policy_is_rejected_at_both_configuration_boundaries(policy):
    with pytest.raises(ValueError, match="invalid_record_policy must be one of"):
        CompositeDQConfig(invalid_record_policy=policy)
    message = "must be a non-empty string" if not policy else "must be one of"
    with pytest.raises(ValueError, match="dq.invalid_record_policy " + message):
        build_dq_config({"invalid_record_policy": policy})


@pytest.mark.parametrize("policy", ["quarantine", "skip", "fail"])
def test_supported_policy_survives_decoding(policy):
    assert (
        build_dq_config({"invalid_record_policy": policy}).invalid_record_policy
        == policy
    )


def test_dq_config_rejects_invalid_record_policy() -> None:
    with pytest.raises(ValueError, match="invalid_record_policy"):
        CompositeDQConfig(invalid_record_policy="silently_accept")
