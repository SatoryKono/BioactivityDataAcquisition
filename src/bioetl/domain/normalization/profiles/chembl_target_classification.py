"""Explicit V31 and V32 normalization bindings without changing the legacy registry."""

from __future__ import annotations

from collections.abc import Callable

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
)
from bioetl.domain.normalization.profiles.base import FieldRule, NormalizationProfile
from bioetl.domain.normalization.profiles.chembl_target import CHEMBL_TARGET_PROFILE
from bioetl.domain.normalization.profiles.profile_normalizers import (
    normalize_profile_passthrough,
)
from bioetl.domain.normalization.target_classification_values import (
    canonical_persisted_text,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchemaV31,
    TargetSchemaV32,
    TargetSchemaV33,
    TargetSchemaV34,
    TargetSchemaV35,
    TargetSchemaV36,
    TargetSchemaV37,
    TargetSchemaV40,
)

__all__ = [
    "target_v31_normalization_profile",
    "target_v32_normalization_profile",
    "target_v33_normalization_profile",
    "target_v34_normalization_profile",
    "target_v35_normalization_profile",
    "target_v36_normalization_profile",
    "target_v37_normalization_profile",
    "target_v40_normalization_profile",
]


def _detail_normalizer(field_name: str) -> Callable[[object], object]:
    def normalize(value: object) -> object:
        return canonical_persisted_text(field_name, value)

    normalize.__name__ = f"normalize_{field_name}"
    normalize.__qualname__ = f"normalize_{field_name}"
    normalize.__module__ = __name__
    return normalize


def target_v31_normalization_profile() -> NormalizationProfile:
    """Preserve classifier output and admit its nine explicit hash fields.

    The original rules remain the same objects. Only enrich callers select this
    additive profile; off/shadow continue using the canonical V30 registry.
    """
    rules = dict(CHEMBL_TARGET_PROFILE.field_rules)
    rules.update(
        {
            name: FieldRule(
                field_name=name,
                normalizer=normalize_profile_passthrough,
                include_in_hash=True,
                notes="Preserve the frozen IUPHAR classifier decision verbatim.",
            )
            for name in TARGET_CLASSIFICATION_FIELDS
        }
    )
    profile = NormalizationProfile(
        profile_name=CHEMBL_TARGET_PROFILE.profile_name,
        field_rules=rules,
        profile_version=CHEMBL_TARGET_PROFILE.profile_version,
        meta_fields=CHEMBL_TARGET_PROFILE.meta_fields,
        field_aliases=CHEMBL_TARGET_PROFILE.field_aliases,
        description=CHEMBL_TARGET_PROFILE.description,
    )
    profile.assert_covers_schema(tuple(TargetSchemaV31.to_schema().columns))
    return profile


def target_v32_normalization_profile() -> NormalizationProfile:
    """Canonicalize detail columns and keep the nine V31 fields verbatim."""
    profile = target_v31_normalization_profile()
    rules = dict(profile.field_rules)
    rules.update(
        {
            name: FieldRule(
                field_name=name,
                normalizer=_detail_normalizer(name),
                include_in_hash=True,
                notes=(
                    "Canonical JSON or scalar. Null means not computed; "
                    "an empty array means computed and empty."
                ),
            )
            for name in TARGET_CLASSIFICATION_DETAIL_FIELDS
        }
    )
    detailed = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    detailed.assert_covers_schema(tuple(TargetSchemaV32.to_schema().columns))
    return detailed


def target_v33_normalization_profile() -> NormalizationProfile:
    """Include the V33 scalar fields without changing V32 normalization."""
    profile = target_v32_normalization_profile()
    rules = dict(profile.field_rules)
    for name in TARGET_CLASSIFICATION_V33_FIELDS:
        rules[name] = FieldRule(
            field_name=name,
            normalizer=_detail_normalizer(name),
            include_in_hash=True,
            notes="Canonical nonblank scalar reference text or null.",
        )
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV33.to_schema().columns))
    return result


def _subclass_normalizer(field_name: str) -> Callable[[object], object]:
    from bioetl.domain.normalization.target_subclass_decision import (
        normalize_subclass_value,
    )

    def normalize(value: object) -> object:
        return normalize_subclass_value(field_name, value)

    normalize.__name__ = normalize.__qualname__ = f"normalize_{field_name}"
    return normalize


def target_v34_normalization_profile() -> NormalizationProfile:
    """Extend the V33 hash inputs with normalized subclass evidence."""
    profile = target_v33_normalization_profile()
    rules = dict(profile.field_rules)
    for field_name in TARGET_CLASSIFICATION_V34_FIELDS:
        rules[field_name] = FieldRule(
            field_name=field_name,
            normalizer=_subclass_normalizer(field_name),
            include_in_hash=True,
        )
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV34.to_schema().columns))
    return result


def _ec_normalizer(field_name: str) -> Callable[[object], object]:
    def normalize(value: object) -> object:
        from bioetl.domain.normalization.target_ec_decision import normalize_ec_value

        return normalize_ec_value(field_name, value)

    normalize.__name__ = normalize.__qualname__ = f"normalize_{field_name}"
    return normalize


def target_v35_normalization_profile() -> NormalizationProfile:
    """Hash the canonical EC groups, decision and evidence alongside V34 fields."""
    profile = target_v34_normalization_profile()
    rules = dict(profile.field_rules)
    for field_name in TARGET_CLASSIFICATION_V35_FIELDS:
        rules[field_name] = FieldRule(
            field_name=field_name,
            normalizer=_ec_normalizer(field_name),
            include_in_hash=True,
        )
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV35.to_schema().columns))
    return result


def target_v36_normalization_profile() -> NormalizationProfile:
    """Hash the projection policy and preserve V35 normalization rules."""
    profile = target_v35_normalization_profile()
    version_field = "enzyme_subclass_projection_version"
    rules = {
        **profile.field_rules,
        version_field: FieldRule(
            field_name=version_field,
            normalizer=normalize_profile_passthrough,
            include_in_hash=True,
            notes="Version of the EC-derived effective Enzyme subclass projection.",
        ),
    }
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV36.to_schema().columns))
    return result


def target_v37_normalization_profile() -> NormalizationProfile:
    """Hash the projection policy and preserve V35 normalization rules."""
    profile = target_v35_normalization_profile()
    version_field = "effective_subclass_projection_version"
    rules = {
        **profile.field_rules,
        version_field: FieldRule(
            field_name=version_field,
            normalizer=normalize_profile_passthrough,
            include_in_hash=True,
            notes="Version of the complete effective subclass projection.",
        ),
    }
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV37.to_schema().columns))
    return result


def _normalize_v40_status(value: object) -> object:
    from bioetl.domain.normalization.target_subclass_decision import (
        normalize_subclass_value,
    )

    if isinstance(value, str) and value == "owner_approved":
        return value
    return normalize_subclass_value("target_subclass_status", value)


def target_v40_normalization_profile() -> NormalizationProfile:
    """Include the pinned family catalog alongside the projection marker."""
    profile = target_v37_normalization_profile()
    field = EFFECTIVE_SUBCLASS_V4_POLICY_FIELD
    status = "target_subclass_status"
    rules = {
        **profile.field_rules,
        status: FieldRule(
            field_name=status,
            normalizer=_normalize_v40_status,
            include_in_hash=True,
        ),
        field: FieldRule(
            field_name=field,
            normalizer=normalize_profile_passthrough,
            include_in_hash=True,
        ),
    }
    result = NormalizationProfile(
        profile_name=profile.profile_name,
        field_rules=rules,
        profile_version=profile.profile_version,
        meta_fields=profile.meta_fields,
        field_aliases=profile.field_aliases,
        description=profile.description,
    )
    result.assert_covers_schema(tuple(TargetSchemaV40.to_schema().columns))
    return result
