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

from ._manifest import (
    checked_document,
    header,
    referenced_path,
    require_sha256,
    text,
)
from ._profile_acceptance import (
    load_source_verified_overlay,
    validate_profile_acceptance,
    validate_profile_snapshot,
)
from ._receipt_validation import (
    validate_acceptance_receipt as validate_acceptance_receipt,
)
from ._stage0_conversion_replay import (
    verify_stage0_canonical_conversion as verify_stage0_canonical_conversion,
)
from .snapshot_loader import load_reference_bundle, load_snapshot_manifest
from .snapshot_models import (
    CLASSIFICATION_SCHEMA_VERSION,
    EXTENDED_PROFILE_VERSIONS,
    NORMALIZATION_VERSION,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
)
from .snapshot_reviewed_inputs import (
    optional_exact_scope_overlay,
    optional_reference_pins,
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


def _load_acceptance(
    document: Mapping[str, object],
    root: Path,
    snapshot: LoadedIupharSnapshot,
    required: bool,
    reference_pins: Mapping[str, str],
) -> tuple[str, str, tuple[str, str, str, str], Mapping[str, object]] | None:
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
    return digest, path.as_uri(), versions, receipt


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
    validate_profile_snapshot(snapshot, is_extended, require_acceptance)
    versions = tuple(text(document, key) for key in _VERSION_KEYS)
    if is_extended != (versions == EXTENDED_PROFILE_VERSIONS):
        raise ValueError("IUPHAR profile versions differ from the executing adapter")
    pins, uris = optional_reference_pins(document, path.parent)
    reference = None
    reference_pin = None
    if is_extended:
        reference_path, reference_hash = referenced_path(
            path.parent, document.get("reference_bundle")
        )
        reference_pin = (reference_path, reference_hash)
        reference = load_reference_bundle(
            reference_path, reference_hash, snapshot=snapshot
        )
        snapshot = replace(
            snapshot,
            snapshot=replace(snapshot.snapshot, reference_catalog=reference.catalog),
        )
    elif require_acceptance and document.get("extended_reference") is not None:
        reference, reference_pin = load_source_verified_overlay(
            document, path.parent, snapshot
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
    acceptance_hash, acceptance_uri = validate_profile_acceptance(
        document,
        snapshot,
        versions,
        loaded_acceptance,
        reference,
        reference_pin,
        require_acceptance=require_acceptance,
        is_extended=is_extended,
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
        if reference is not None
        else optional_exact_scope_overlay(
            document,
            root=path.parent,
            snapshot_id=snapshot.snapshot.snapshot_id,
        ),
    )
