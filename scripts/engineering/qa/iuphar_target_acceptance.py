"""Run the approved offline integration acceptance on pinned inputs only."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import (
    checked_bytes,
    object_document,
    referenced_path,
)
from bioetl.infrastructure.adapters.iuphar._profile_acceptance import (
    load_source_verified_overlay,
)
from iuphar_target_class.delivery_verification import publish_acceptance_reports
from iuphar_target_class.integration_acceptance import (
    IntegrationAcceptanceRequest,
    run_integration_acceptance,
)
from iuphar_target_class.models import RunProvenance


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--profile-sha256", required=True)
    parser.add_argument("--stage0-manifest", type=Path, required=True)
    parser.add_argument("--expected-labels", type=Path, required=True)
    parser.add_argument("--expected-labels-sha256", required=True)
    parser.add_argument("--pipeline-proof", type=Path)
    parser.add_argument("--pipeline-report", type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-started-at", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    profile = load_profile(args.profile, args.profile_sha256, require_acceptance=False)
    profile_bytes = checked_bytes(args.profile, args.profile_sha256)
    profile_document = object_document(profile_bytes)
    overlay_bytes = None
    bundle_bytes = None
    bundle_review_bytes = None
    if profile_document.get("extended_reference") is not None:
        overlay_path, overlay_digest = referenced_path(
            args.profile.resolve().parent, profile_document["extended_reference"]
        )
        overlay_bytes = checked_bytes(overlay_path, overlay_digest)
        if profile_document.get("reference_bundle") is not None:
            load_source_verified_overlay(
                profile_document, args.profile.resolve().parent, profile.snapshot
            )
    if profile_document.get("schema_version") == 3:
        bundle_path, bundle_digest = referenced_path(
            args.profile.resolve().parent, profile_document.get("reference_bundle")
        )
        bundle_bytes = checked_bytes(bundle_path, bundle_digest)
        bundle_document = object_document(bundle_bytes)
        review_path, review_digest = referenced_path(
            bundle_path.parent, bundle_document.get("reviewed_inputs")
        )
        bundle_review_bytes = checked_bytes(review_path, review_digest)
    if not profile.snapshot.completeness.publishable:
        parser.error("reference acceptance requires a publishable snapshot")
    provenance = RunProvenance(
        profile.snapshot.snapshot.snapshot_id,
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.snapshot.retrieved_at,
        args.run_started_at,
        matching_policy_version=profile.matching_policy_version,
    )
    request = IntegrationAcceptanceRequest(
        args.stage0_manifest,
        args.expected_labels,
        args.expected_labels_sha256,
        profile.snapshot.snapshot_manifest_sha256,
        provenance,
        args.run_id,
        args.pipeline_proof,
        args.pipeline_report,
        species_taxon_ids=profile.snapshot.species_taxon_ids,
        extended_reference_bytes=overlay_bytes,
        shadow_profile_bytes=profile_bytes,
        reference_bundle_bytes=bundle_bytes,
        bundle_review_bytes=bundle_review_bytes,
        bundle_reference=profile.extended_reference
        if bundle_bytes is not None
        else None,
    )
    output_dir = args.output_dir.expanduser().resolve(strict=False)
    receipt = run_integration_acceptance(
        request,
        snapshot=profile.snapshot.snapshot,
        output_dir=output_dir,
    )
    try:
        publish_acceptance_reports(
            output_dir,
            root=output_dir,
            receipt=receipt,
            profile_sha256=args.profile_sha256,
            source_name=args.profile.name,
            pipeline_proof=args.pipeline_proof,
            pipeline_report=args.pipeline_report,
        )
    except (OSError, ValueError) as error:
        print(f"verification reports not published: {error}", file=sys.stderr)
        return 2
    print(f"{receipt['status']}: {output_dir / 'acceptance.json'}")
    return 0 if receipt["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
