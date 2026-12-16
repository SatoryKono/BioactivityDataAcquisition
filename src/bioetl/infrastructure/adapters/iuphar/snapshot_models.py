"""Immutable snapshot/profile identity models and adapter format constants."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from iuphar_target_class.effective_policy import (
    EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
    RF006_RELEASE_RULES_VERSION,
    WORKING_SUBCLASS_REVIEW_RULES_VERSION,
)
from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    EXTENDED_POLICY_CAPABILITIES,
    EXTENDED_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
)
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.policy import (
    LOCAL_CATALOG_VERSION,
    LOCAL_RULE_CATALOG_VERSION,
    PLAN_VERSION,
)
from iuphar_target_class.reference_annotations import ExactScopeReference
from iuphar_target_class.snapshot import Completeness

_EMPTY_REFERENCE_PINS: Mapping[str, str] = MappingProxyType({})

REQUIRED_ACCEPTANCE_CHECKS = frozenset(
    {
        "stage0_admission",
        "reference_cases",
        "evidence_integrity",
        "semantic_determinism",
        "pipeline_integration",
    }
)
OUTPUT_NAMES = frozenset(
    {
        "classification.json",
        "evidence.json",
        "candidates.json",
        "components.json",
        "diagnostics.json",
        "metrics.json",
    }
)
NORMALIZATION_VERSION = "bioetl-iuphar-input-v1"
CLASSIFICATION_SCHEMA_VERSION = "3.1.0"
REVIEW_CANDIDATE_PROFILE_VERSIONS = frozenset(
    (
        NORMALIZATION_VERSION,
        version,
        CLASSIFICATION_SCHEMA_VERSION,
        GOLD_FAMILY_POLICY_VERSION,
    )
    for version in (
        EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
        WORKING_SUBCLASS_REVIEW_RULES_VERSION,
    )
)
RF006_RELEASE_PROFILE_VERSIONS = (
    NORMALIZATION_VERSION,
    RF006_RELEASE_RULES_VERSION,
    CLASSIFICATION_SCHEMA_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
)


@dataclass(frozen=True, slots=True)
class AcceptanceContract:
    """Requirements for one admitted receipt and computational tuple."""

    required_checks: frozenset[str]
    output_names: frozenset[str]
    capabilities: frozenset[str] = frozenset()


_HISTORICAL_CONTRACT = AcceptanceContract(REQUIRED_ACCEPTANCE_CHECKS, OUTPUT_NAMES)
_EXTENDED_CONTRACT = AcceptanceContract(
    REQUIRED_ACCEPTANCE_CHECKS
    | {
        "coverage_exclusions",
        "method_specific_scope",
        "reference_semantic_schema",
        "extended_reference",
    },
    OUTPUT_NAMES,
    EXTENDED_POLICY_CAPABILITIES,
)
EXTENDED_PROFILE_VERSIONS = (
    NORMALIZATION_VERSION,
    LOCAL_CATALOG_VERSION,
    "3.3.0",
    EXTENDED_POLICY_VERSION,
)
PROFILE_VERSIONS = frozenset(
    {
        (
            NORMALIZATION_VERSION,
            PLAN_VERSION,
            CLASSIFICATION_SCHEMA_VERSION,
            MATCHING_POLICY_VERSION,
        ),
        (
            NORMALIZATION_VERSION,
            LOCAL_CATALOG_VERSION,
            CLASSIFICATION_SCHEMA_VERSION,
            MATCHING_POLICY_VERSION,
        ),
        *(
            (
                NORMALIZATION_VERSION,
                LOCAL_CATALOG_VERSION,
                CLASSIFICATION_SCHEMA_VERSION,
                policy,
            )
            for policy in ANCHOR_PRIORITY_POLICIES
        ),
        (
            NORMALIZATION_VERSION,
            LOCAL_RULE_CATALOG_VERSION,
            "3.2.0",
            MATCHING_POLICY_VERSION,
        ),
    }
)
ACCEPTANCE_CONTRACTS = MappingProxyType(
    {
        **{
            (receipt, *versions): _HISTORICAL_CONTRACT
            for receipt in (1, 2)
            for versions in PROFILE_VERSIONS
        },
        (2, *EXTENDED_PROFILE_VERSIONS): _EXTENDED_CONTRACT,
        (2, *RF006_RELEASE_PROFILE_VERSIONS): _HISTORICAL_CONTRACT,
    }
)


def acceptance_contract(
    receipt_version: int, versions: tuple[str, str, str, str]
) -> AcceptanceContract:
    """Select explicitly admitted requirements; unknown combinations fail closed."""
    if type(receipt_version) is not int:
        raise ValueError("unsupported IUPHAR acceptance version combination")
    try:
        return ACCEPTANCE_CONTRACTS[(receipt_version, *versions)]
    except (KeyError, TypeError) as exc:
        raise ValueError("unsupported IUPHAR acceptance version combination") from exc


@dataclass(frozen=True, slots=True)
class LoadedIupharSnapshot:
    snapshot: IndexedSnapshot
    completeness: Completeness
    snapshot_manifest_sha256: str
    immutable_uri: str
    retrieved_at: str
    species_taxon_ids: frozenset[str]
    manifest: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LoadedIupharProfile:
    snapshot: LoadedIupharSnapshot
    profile_sha256: str
    profile_uri: str
    acceptance_sha256: str | None
    normalization_version: str
    rules_version: str
    classification_schema_version: str
    matching_policy_version: str
    reference_pins: Mapping[str, str] = field(default=_EMPTY_REFERENCE_PINS)
    reference_uris: Mapping[str, str] = field(default=_EMPTY_REFERENCE_PINS)
    acceptance_uri: str | None = None
    extended_reference: ExactScopeReference | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "reference_pins", MappingProxyType(dict(self.reference_pins))
        )
        object.__setattr__(
            self, "reference_uris", MappingProxyType(dict(self.reference_uris))
        )


def validate_adapter_compatibility(
    profile: LoadedIupharProfile, *, table_contract: str
) -> None:
    """Check profile and table compatibility for shadow, replay and enrich.

    The loader and composition enforce live admission independently.
    """
    if table_contract not in {
        "3.0.0",
        "3.1.0",
        "3.2.0",
        "3.3.0",
        "3.4.0",
        "3.5.0",
        "3.6.0",
        "3.7.0",
        "4.0.0",
    }:
        raise ValueError("unknown or unsupported target table contract")
    if profile.extended_reference is not None and table_contract not in {
        "3.3.0",
        "3.4.0",
        "3.5.0",
        "3.6.0",
        "3.7.0",
        "4.0.0",
    }:
        raise ValueError("extended reference requires the V33 table contract")
    if (
        profile.extended_reference is not None
        and profile.extended_reference.snapshot_id
        != profile.snapshot.snapshot.snapshot_id
    ):
        raise ValueError("exact-scope reference belongs to a different IUPHAR snapshot")
    versions = (
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
    )
    if _validate_review_table_contract(
        versions, table_contract, profile.acceptance_sha256
    ):
        return
    if versions == EXTENDED_PROFILE_VERSIONS:
        if (
            table_contract not in {"3.3.0", "3.4.0", "3.5.0", "3.6.0", "3.7.0", "4.0.0"}
            or profile.extended_reference is None
        ):
            raise ValueError("unsupported IUPHAR computational profile tuple")
        return
    try:
        acceptance_contract(1, versions)
    except ValueError as exc:
        raise ValueError("unsupported IUPHAR computational profile tuple") from exc


def _validate_review_table_contract(
    versions: tuple[str, str, str, str],
    table_contract: str,
    acceptance_sha256: str | None,
) -> bool:
    """Apply the V37-only rules for reviewed candidate and release profiles."""
    if versions == RF006_RELEASE_PROFILE_VERSIONS:
        if table_contract != "3.7.0":
            raise ValueError("RF-006 release profile requires V37")
        return True
    if versions not in REVIEW_CANDIDATE_PROFILE_VERSIONS:
        return False
    if table_contract != "3.7.0" or acceptance_sha256 is not None:
        raise ValueError("effective-class candidate requires unadmitted V37")
    return True


def request_classification_identities(
    inputs: Sequence[TargetClassificationInput], run_id: str, run_started_at: str
) -> tuple[str, ...]:
    """Validate run identity fields and return stable input row ids."""
    if not run_id.strip() or not run_started_at.strip():
        raise ValueError("classification requires fixed run identity and start time")
    identities = tuple(row.input_row_id for row in inputs)
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate classification input row identities")
    for identity in identities:
        if not identity or any(mark in identity for mark in ("/", "\n", "\r")):
            raise ValueError("invalid classification input row identity")
    return identities
