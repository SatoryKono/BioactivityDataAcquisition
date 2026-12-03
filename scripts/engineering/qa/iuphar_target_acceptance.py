"""Run the approved offline integration acceptance on pinned inputs only."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
)
from iuphar_target_class.delivery_verification import publish_acceptance_reports
from iuphar_target_class.integration_acceptance import (
    IntegrationAcceptanceRequest,
    ProfileReferenceBinding,
    QualificationPlanBinding,
    VerifiedProfileReference,
    run_integration_acceptance,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.reference_annotations import ExactScopeReference


def _verify_profile_reference(path: Path, digest: str) -> VerifiedProfileReference:
    """Reload the pinned shadow profile and all its verified reference inputs."""
    profile = load_profile(path, digest, require_acceptance=False)
    if profile.extended_reference is None:
        raise ValueError("profile has no verified extended reference")
    return VerifiedProfileReference(
        snapshot=profile.snapshot.snapshot,
        reference=profile.extended_reference,
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        species_taxon_ids=profile.snapshot.species_taxon_ids,
        retrieved_at=profile.snapshot.retrieved_at,
        versions=(
            profile.normalization_version,
            profile.rules_version,
            profile.classification_schema_version,
            profile.matching_policy_version,
        ),
        reference_pins=profile.reference_pins,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--profile-sha256", required=True)
    parser.add_argument(
        "--candidate",
        action="store_true",
        help="qualify a reviewed extended candidate offline; does not admit it",
    )
    parser.add_argument("--stage0-manifest", type=Path, required=True)
    parser.add_argument("--expected-labels", type=Path, required=True)
    parser.add_argument("--expected-labels-sha256", required=True)
    parser.add_argument(
        "--qualification-plan",
        type=Path,
        help="pinned V33 statistical diagnostic plan; not an admission receipt",
    )
    parser.add_argument("--qualification-plan-sha256")
    parser.add_argument("--qualification-policy", type=Path)
    parser.add_argument("--qualification-policy-sha256")
    parser.add_argument("--pipeline-proof", type=Path)
    parser.add_argument("--pipeline-report", type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-started-at", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    qualification_inputs = (
        args.qualification_plan,
        args.qualification_plan_sha256,
        args.qualification_policy,
        args.qualification_policy_sha256,
    )
    if any(value is not None for value in qualification_inputs) and any(
        value is None for value in qualification_inputs
    ):
        parser.error(
            "qualification diagnostics require the plan and policy with both SHA-256 pins"
        )
    qualification_plan = (
        QualificationPlanBinding(*qualification_inputs)
        if all(value is not None for value in qualification_inputs)
        else None
    )
    extended_reference: ExactScopeReference | None
    profile_reference = None
    if args.candidate:
        candidate = load_extended_candidate(args.profile, args.profile_sha256)
        try:
            extended_reference = candidate.to_exact_scope_reference()
        except ValueError as error:
            parser.error(str(error))
        snapshot = candidate.snapshot
        base = candidate.base
        normalization, rules, schema, matching_policy = EXTENDED_PROFILE_VERSIONS
        snapshot_sha256 = candidate.snapshot_sha256
        profile_sha256 = candidate.profile_sha256
    else:
        profile = load_profile(
            args.profile, args.profile_sha256, require_acceptance=False
        )
        base = profile.snapshot
        snapshot = base.snapshot
        extended_reference = profile.extended_reference
        normalization = profile.normalization_version
        rules = profile.rules_version
        schema = profile.classification_schema_version
        matching_policy = profile.matching_policy_version
        snapshot_sha256 = base.snapshot_manifest_sha256
        profile_sha256 = args.profile_sha256
        if matching_policy == EXTENDED_PROFILE_VERSIONS[-1]:
            profile_reference = ProfileReferenceBinding(
                args.profile, profile_sha256, _verify_profile_reference
            )
    if not base.completeness.publishable:
        parser.error("reference acceptance requires a publishable snapshot")
    provenance = RunProvenance(
        snapshot.snapshot_id,
        normalization,
        rules,
        schema,
        base.retrieved_at,
        args.run_started_at,
        matching_policy_version=matching_policy,
    )
    request = IntegrationAcceptanceRequest(
        args.stage0_manifest,
        args.expected_labels,
        args.expected_labels_sha256,
        snapshot_sha256,
        provenance,
        args.run_id,
        args.pipeline_proof,
        args.pipeline_report,
        species_taxon_ids=base.species_taxon_ids,
        extended_reference=extended_reference,
        require_extended_reference=args.candidate,
        profile_reference=profile_reference,
        qualification_plan=qualification_plan,
    )
    output_dir = args.output_dir.expanduser().resolve(strict=False)
    receipt = run_integration_acceptance(
        request,
        snapshot=snapshot,
        output_dir=output_dir,
    )
    try:
        publish_acceptance_reports(
            output_dir,
            root=output_dir,
            receipt=receipt,
            profile_sha256=profile_sha256,
            source_name=args.profile.name,
            pipeline_proof=args.pipeline_proof,
            pipeline_report=args.pipeline_report,
        )
    except (OSError, ValueError) as error:
        print(f"verification reports not published: {error}", file=sys.stderr)
        return 2
    label = "candidate qualification (not admission): " if args.candidate else ""
    print(f"{label}{receipt['status']}: {output_dir / 'acceptance.json'}")
    return 0 if receipt["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
