"""Check that staged normalization and direct transformation agree on physical target contracts."""

from unittest.mock import Mock

import pytest

from bioetl.application.pipelines.chembl.target_classified_transformer import (
    TargetClassifiedTransformer,
)
from bioetl.composition.factories.services.pipeline_processing_components_builder import (
    _target_normalization_profile,
)
from bioetl.composition.factories.transformer_dependencies import (
    build_transformer_dependencies,
)
from bioetl.domain.normalization.profiles.base import NormalizationProfile
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("version", "entity"),
    [
        ("3.2.0", "TargetV32"),
        ("3.5.0", "TargetV35"),
        ("3.6.0", "TargetV36"),
        ("4.0.0", "TargetV40"),
    ],
)
def test_active_contract_selects_same_classification_fields_for_both_paths(
    version: str, entity: str
) -> None:
    config = Mock(pipeline_name="chembl_target")
    config.content_hash_policy_by_version.active_version = version
    profile = _target_normalization_profile(config)
    assert profile is not None
    cls = TargetClassifiedTransformer.for_physical_contract(version)
    assert cls.entity_class.__name__ == entity
    dependencies = build_transformer_dependencies(
        contract_policy=Mock(active_version=version, hash_include=(), hash_exclude=())
    )
    transformer = cls(
        provider="chembl", entity_type="target", dependencies=dependencies
    )
    direct = transformer._build_record_normalizer()
    assert isinstance(direct.profile, NormalizationProfile)
    assert set(direct.profile.field_rules) == set(profile.field_rules)
    required = target_classification_fields_for_version(version)
    assert set(required) <= set(profile.field_rules)
    if "ec_assignment_status" in required:
        rule = profile.field_rules["ec_assignment_status"]
        assert rule.include_in_hash
        assert rule.normalizer(None) is None
        with pytest.raises(ValueError, match="invalid EC classification field"):
            rule.normalizer("unknown-status")
