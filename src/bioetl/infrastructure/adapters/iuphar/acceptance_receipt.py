"""Acceptance receipt checks for a pinned IUPHAR profile."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    EXTENDED_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.policy import (
    LOCAL_CATALOG_VERSION,
    LOCAL_RULE_CATALOG_VERSION,
    PLAN_VERSION,
)

from ._manifest import checked_document, header, referenced_path, require_sha256, text
from .snapshot_loader import load_reference_bundle, load_snapshot_manifest
from .snapshot_models import (
    CLASSIFICATION_SCHEMA_VERSION,
    EXTENDED_PROFILE_VERSIONS,
    NORMALIZATION_VERSION,
    AcceptanceContract,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
    acceptance_contract,
)
from .snapshot_reviewed_inputs import (
    optional_exact_scope_overlay,
    optional_reference_pins,
)

_ADAPTER_VERSIONS = (
    NORMALIZATION_VERSION,
    LOCAL_CATALOG_VERSION,
    CLASSIFICATION_SCHEMA_VERSION,
    MATCHING_POLICY_VERSION,
)
_VERSION_KEYS = (
    "normalization_version",
    "rules_version",
    "classification_schema_version",
    "matching_policy_version",
)
_ADMITTED_PROFILE_VERSIONS = frozenset(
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


def _load_acceptance(
    document: Mapping[str, object],
    root: Path,
    snapshot: LoadedIupharSnapshot,
    required: bool,
    reference_pins: Mapping[str, str],
) -> tuple[str, str, tuple[str, str, str, str]] | None:
    reference = document.get("acceptance")
    if reference is None:
        if required:
            raise ValueError("enrich requires executed IUPHAR reference acceptance")
        return None
    path, digest = referenced_path(root, reference)
    receipt = checked_document(path, digest)
    if required and receipt.get("schema_version") != 2:
        raise ValueError("new enrich requires bounded reference acceptance schema 2")
    validate_acceptance_receipt(
        receipt,
        snapshot_manifest_sha256=snapshot.snapshot_manifest_sha256,
        reference_pins=reference_pins,
    )
    versions = (
        text(receipt, "normalization_version"),
        text(receipt, "rules_version"),
        text(receipt, "classification_schema_version"),
        text(receipt, "matching_policy_version"),
    )
    return digest, path.as_uri(), versions


def _require_reviewed_inputs(
    snapshot: LoadedIupharSnapshot,
    matching_policy: str,
    *,
    require_acceptance: bool,
) -> None:
    has_reviewed_inputs = "reviewed_inputs" in snapshot.manifest
    if has_reviewed_inputs and matching_policy not in {
        REVIEWED_CLASS_POLICY_VERSION,
        EXTENDED_POLICY_VERSION,
    }:
        raise ValueError("reviewed inputs require the reviewed matching policy")
    if (
        require_acceptance
        and matching_policy == REVIEWED_CLASS_POLICY_VERSION
        and not has_reviewed_inputs
    ):
        raise ValueError("reviewed enrich requires pinned reviewed inputs")


def _validate_profile_fields(document: Mapping[str, object], is_extended: bool) -> None:
    if "reference_catalog" in document:
        raise ValueError("reference bundle is unsupported in legacy catalog fields")
    if is_extended and (
        set(document) - {"reference_receipt"}
        != {
            "artifact",
            "schema_version",
            "snapshot",
            "acceptance",
            "reference_bundle",
            *_VERSION_KEYS,
        }
    ):
        raise ValueError("invalid extended profile fields")


def _validate_profile_snapshot(
    snapshot: LoadedIupharSnapshot, is_extended: bool, require_acceptance: bool
) -> None:
    if is_extended and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("extended profiles require source-verified snapshot schema 2")
    if require_acceptance and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("new enrich requires source-verified snapshot schema 2")
    if require_acceptance and not (
        snapshot.completeness.complete and snapshot.completeness.publishable
    ):
        raise ValueError("enrich requires a complete, publishable IUPHAR snapshot")


def load_profile(
    path: Path, expected_sha256: str, *, require_acceptance: bool = True
) -> LoadedIupharProfile:
    """Resolve the noncircular profile→snapshot+acceptance dependency graph."""
    path = path.resolve()
    document = checked_document(path, expected_sha256)
    header(document, "bioetl_iuphar_profile", versions=(1, 2, 3))
    is_extended = document["schema_version"] == 3
    _validate_profile_fields(document, is_extended)
    snapshot_path, snapshot_hash = referenced_path(
        path.parent, document.get("snapshot")
    )
    snapshot = load_snapshot_manifest(snapshot_path, snapshot_hash)
    _validate_profile_snapshot(snapshot, is_extended, require_acceptance)
    versions = tuple(text(document, key) for key in _VERSION_KEYS)
    if is_extended != (versions == EXTENDED_PROFILE_VERSIONS):
        raise ValueError("IUPHAR profile versions differ from the executing adapter")
    pins, uris = optional_reference_pins(document, path.parent)
    reference = None
    if is_extended:
        reference_path, reference_hash = referenced_path(
            path.parent, document.get("reference_bundle")
        )
        reference = load_reference_bundle(
            reference_path, reference_hash, snapshot=snapshot
        )
        snapshot = replace(
            snapshot,
            snapshot=replace(snapshot.snapshot, reference_catalog=reference.catalog),
        )
    loaded_acceptance = _load_acceptance(
        document, path.parent, snapshot, require_acceptance, pins
    )
    _require_reviewed_inputs(
        snapshot, versions[-1], require_acceptance=require_acceptance
    )
    if (
        versions[-1] in ANCHOR_PRIORITY_POLICIES
        and snapshot.manifest.get("schema_version") != 2
    ):
        raise ValueError(
            "HGNC anchor priority requires source-verified snapshot schema 2"
        )
    if versions not in _ADMITTED_PROFILE_VERSIONS and not is_extended:
        raise ValueError("IUPHAR profile versions differ from the executing adapter")
    acceptance_hash = None
    acceptance_uri = None
    if loaded_acceptance is not None:
        acceptance_hash, acceptance_uri, receipt_versions = loaded_acceptance
        if receipt_versions != versions:
            raise ValueError(
                "acceptance versions differ from the selected IUPHAR profile"
            )
    return LoadedIupharProfile(
        snapshot,
        require_sha256(expected_sha256),
        path.as_uri(),
        acceptance_hash,
        versions[0],
        versions[1],
        versions[2],
        versions[3],
        reference_pins=pins,
        reference_uris=uris,
        acceptance_uri=acceptance_uri,
        extended_reference=reference
        if is_extended
        else optional_exact_scope_overlay(
            document,
            root=path.parent,
            snapshot_id=snapshot.snapshot.snapshot_id,
            require_acceptance=require_acceptance,
        ),
    )
