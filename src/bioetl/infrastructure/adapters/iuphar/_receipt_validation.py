"""Validate source-bound IUPHAR acceptance receipts."""

from __future__ import annotations

from collections.abc import Mapping

from iuphar_target_class.identifier_roles import (
    EXTENDED_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
    REVIEWED_CLASS_POLICIES,
)

from ._artifact_fields import header, require_sha256, text
from .snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
    REVIEW_CANDIDATE_PROFILE_VERSIONS,
    RF006_RELEASE_PROFILE_VERSIONS,
    AcceptanceContract,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
    acceptance_contract,
)


def validate_profile_snapshot(
    snapshot: LoadedIupharSnapshot, is_extended: bool, require_acceptance: bool
) -> None:
    """Validate the snapshot schema and completeness required by a profile."""
    if is_extended and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("extended profiles require source-verified snapshot schema 2")
    if require_acceptance and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("new enrich requires source-verified snapshot schema 2")
    if require_acceptance and not (
        snapshot.completeness.complete and snapshot.completeness.publishable
    ):
        raise ValueError("enrich requires a complete, publishable IUPHAR snapshot")


def validate_acceptance_receipt(
    document: Mapping[str, object],
    *,
    snapshot_manifest_sha256: str,
    reference_pins: Mapping[str, str] | None = None,
) -> None:
    """Require executed, source-bound acceptance; hashes alone are not a waiver."""
    header(document, "bioetl_iuphar_acceptance", versions=(1, 2))
    receipt_version = document.get("schema_version")
    if not isinstance(receipt_version, int):
        raise ValueError("unsupported IUPHAR artifact schema")
    if (
        document.get("scope") != "offline_target_integration"
        or document.get("status") != "PASS"
    ):
        raise ValueError("IUPHAR reference acceptance has not passed")
    if document.get("snapshot_manifest_sha256") != snapshot_manifest_sha256:
        raise ValueError("acceptance belongs to a different IUPHAR snapshot")
    if document.get("reference_cases_accepted") is not True:
        raise ValueError("independent IUPHAR reference cases are not accepted")
    try:
        versions = (
            text(document, "normalization_version"),
            text(document, "rules_version"),
            text(document, "classification_schema_version"),
            text(document, "matching_policy_version"),
        )
        contract = acceptance_contract(receipt_version, versions)
    except ValueError as exc:
        raise ValueError(
            "acceptance versions differ from the executing adapter"
        ) from exc
    if versions[-1] == GOLD_FAMILY_POLICY_VERSION:
        registry = require_sha256((reference_pins or {}).get("gold_family_approvals"))
        if (
            receipt_version != 2
            or document.get("gold_family_approvals_sha256") != registry
        ):
            raise ValueError("acceptance belongs to a different Gold family registry")
        require_sha256(document.get("qualification_profile_sha256"))
    if versions == EXTENDED_PROFILE_VERSIONS:
        _validate_reference_pins(document, reference_pins or {})
    _executed_checks(document.get("checks"), contract)
    _validate_capabilities(document, contract)
    _bound_acceptance_outputs(document, contract)
    if receipt_version == 2:
        from iuphar_target_class.reference_coverage import (
            validate_reference_coverage_receipt,
        )

        validate_reference_coverage_receipt(document)
    text(document, "run_id")
    text(document, "reviewer_reference")


def _validate_reference_pins(
    document: Mapping[str, object], pins: Mapping[str, str]
) -> None:
    if (
        not pins.get("reference_bundle")
        or document.get("reference_bundle_sha256") != pins["reference_bundle"]
    ):
        raise ValueError("acceptance belongs to a different reference bundle")
    other_pins = {
        key: value for key, value in pins.items() if key != "reference_bundle"
    }
    if other_pins and document.get("reference_pins") != other_pins:
        raise ValueError("acceptance belongs to different reference pins")


def _validate_capabilities(
    document: Mapping[str, object], contract: AcceptanceContract
) -> None:
    if contract.capabilities:
        capabilities = document.get("capabilities")
        if (
            not isinstance(capabilities, list)
            or frozenset(capabilities) != contract.capabilities
            or len(capabilities) != len(contract.capabilities)
            or any(not isinstance(item, str) for item in capabilities)
        ):
            raise ValueError("acceptance capabilities differ from the policy")


def _executed_checks(checks: object, contract: AcceptanceContract) -> None:
    if not isinstance(checks, dict) or any(
        checks.get(name) != "PASS" for name in contract.required_checks
    ):
        raise ValueError("missing executed IUPHAR acceptance checks")


def _bound_acceptance_outputs(
    document: Mapping[str, object], contract: AcceptanceContract
) -> None:
    for key in ("stage0_manifest_sha256", "expected_labels_sha256"):
        require_sha256(document.get(key))
    outputs = document.get("output_sha256")
    if not isinstance(outputs, dict) or set(outputs) != contract.output_names:
        raise ValueError("acceptance does not bind all six classification outputs")
    for digest in outputs.values():
        require_sha256(digest)


def require_reviewed_inputs(
    snapshot: LoadedIupharSnapshot,
    matching_policy: str,
    *,
    require_acceptance: bool,
) -> None:
    has_reviewed_inputs = "reviewed_inputs" in snapshot.manifest
    if has_reviewed_inputs and matching_policy not in {
        *REVIEWED_CLASS_POLICIES,
        EXTENDED_POLICY_VERSION,
    }:
        raise ValueError("reviewed inputs require the reviewed matching policy")
    if (
        require_acceptance
        and matching_policy in REVIEWED_CLASS_POLICIES
        and not has_reviewed_inputs
    ):
        raise ValueError("reviewed enrich requires pinned reviewed inputs")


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
