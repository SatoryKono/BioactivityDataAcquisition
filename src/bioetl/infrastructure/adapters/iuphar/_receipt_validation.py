"""Validate source-bound IUPHAR acceptance receipts."""

from __future__ import annotations

from collections.abc import Mapping

from ._artifact_fields import header, require_sha256, text
from .snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
    AcceptanceContract,
    acceptance_contract,
)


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
    _validate_exact_scope(
        document, receipt_version, versions == EXTENDED_PROFILE_VERSIONS
    )
    text(document, "run_id")
    text(document, "reviewer_reference")


def _validate_exact_scope(
    document: Mapping[str, object], receipt_version: int, is_extended: bool
) -> None:
    if not is_extended and not (
        "extended_reference_sha256" in document
        or "reference_cases_schema_version" in document
        or "shadow_profile_sha256" in document
    ):
        return
    if (
        receipt_version != 2
        or type(document.get("reference_cases_schema_version")) is not int
        or document.get("reference_cases_schema_version") != 3
    ):
        raise ValueError("invalid exact-scope acceptance contract")
    reference_kind = "reference_bundle" if is_extended else "extended_reference"
    digests = {
        reference_kind: require_sha256(document.get(reference_kind + "_sha256")),
        "shadow_profile": require_sha256(document.get("shadow_profile_sha256")),
    }
    _validate_exact_scope_references(document.get("artifact_references"), digests)


def _validate_exact_scope_references(
    references: object, digests: Mapping[str, str]
) -> None:
    if not isinstance(references, list) or any(
        [
            item.get("sha256")
            for item in references
            if isinstance(item, dict) and item.get("kind") == kind
        ]
        != [digest]
        for kind, digest in digests.items()
    ):
        raise ValueError("exact-scope acceptance artifact does not match its digest")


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
    if document.get("reference_pins", {}) != other_pins:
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
