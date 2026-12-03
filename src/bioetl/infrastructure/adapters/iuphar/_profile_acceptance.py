"""Bind a selected IUPHAR profile to its executed acceptance evidence."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from iuphar_target_class.acceptance_replay import verify_extended_receipt_bindings
from iuphar_target_class.reference_annotations import ExactScopeReference

from ._stage0_conversion_replay import verify_stage0_canonical_conversion
from .snapshot_models import LoadedIupharSnapshot


def validate_profile_snapshot(
    snapshot: LoadedIupharSnapshot, is_extended: bool, require_acceptance: bool
) -> None:
    """Require a source-verified and publishable snapshot for production."""
    if is_extended and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("extended profiles require source-verified snapshot schema 2")
    if require_acceptance and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("new enrich requires source-verified snapshot schema 2")
    if require_acceptance and not (
        snapshot.completeness.complete and snapshot.completeness.publishable
    ):
        raise ValueError("enrich requires a complete, publishable IUPHAR snapshot")


def validate_profile_acceptance(
    document: Mapping[str, object],
    snapshot: LoadedIupharSnapshot,
    versions: tuple[str, ...],
    loaded: tuple[str, str, tuple[str, str, str, str], Mapping[str, object]] | None,
    reference: ExactScopeReference | None,
    reference_pin: tuple[Path, str] | None,
    *,
    require_acceptance: bool,
    is_extended: bool,
) -> tuple[str | None, str | None]:
    """Verify receipt versions and replay an accepted source-bound bundle."""
    if loaded is None:
        if require_acceptance and document.get("extended_reference") is not None:
            raise ValueError("exact-scope overlay requires acceptance")
        return None, None
    acceptance_hash, acceptance_uri, receipt_versions, receipt = loaded
    if receipt_versions != versions:
        raise ValueError("acceptance versions differ from the selected IUPHAR profile")
    if require_acceptance:
        _validate_required_acceptance_overlay(document, receipt)
        if is_extended:
            _verify_extended_profile_acceptance(
                document, snapshot, receipt, reference, reference_pin
            )
    return acceptance_hash, acceptance_uri


def _validate_required_acceptance_overlay(
    document: Mapping[str, object], receipt: Mapping[str, object]
) -> None:
    if document.get("extended_reference") is not None:
        raise ValueError(
            "exact-scope overlay has no source-verified production acceptance contract"
        )
    if receipt.get("extended_reference_sha256") is not None:
        raise ValueError("accepted exact-scope overlay is missing from profile")


def _verify_extended_profile_acceptance(
    document: Mapping[str, object],
    snapshot: LoadedIupharSnapshot,
    receipt: Mapping[str, object],
    reference: ExactScopeReference | None,
    reference_pin: tuple[Path, str] | None,
) -> None:
    if reference is None or reference_pin is None:
        raise ValueError("extended acceptance requires a reference bundle")
    reference_path, reference_hash = reference_pin
    verify_extended_receipt_bindings(
        document,
        receipt,
        snapshot=snapshot.snapshot,
        snapshot_sha256=snapshot.snapshot_manifest_sha256,
        retrieved_at=snapshot.retrieved_at,
        species_taxon_ids=snapshot.species_taxon_ids,
        reference=reference,
        reference_path=reference_path,
        reference_digest=reference_hash,
        verify_conversion=verify_stage0_canonical_conversion,
    )
