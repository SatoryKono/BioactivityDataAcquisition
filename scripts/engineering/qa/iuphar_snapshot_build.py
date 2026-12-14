"""Build an immutable IUPHAR snapshot from pinned offline official export bytes."""

from __future__ import annotations

import argparse
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar._manifest import (
    checked_bytes,
    object_document,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    build_snapshot_bundle,
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    MATCHING_POLICY_VERSION,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquisition", type=Path, required=True)
    parser.add_argument("--acquisition-sha256", required=True)
    parser.add_argument("--coverage", type=Path, required=True)
    parser.add_argument("--coverage-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--reviewed-inputs", type=Path)
    parser.add_argument("--reviewed-inputs-sha256")
    parser.add_argument("--supplemental-csv-dir", type=Path)
    parser.add_argument("--gold-family-approvals", type=Path)
    parser.add_argument("--gold-family-approvals-sha256")
    parser.add_argument("--species-review", type=Path)
    parser.add_argument("--species-review-sha256")
    parser.add_argument("--extended-candidate", action="store_true")
    parser.add_argument("--admission-policy", type=Path)
    parser.add_argument("--admission-policy-sha256")
    parser.add_argument("--normalization-sha256")
    parser.add_argument(
        "--matching-policy-version",
        choices=(MATCHING_POLICY_VERSION, *sorted(ANCHOR_PRIORITY_POLICIES)),
        default=MATCHING_POLICY_VERSION,
    )
    args = parser.parse_args(argv)
    if args.extended_candidate:
        if any(
            value is not None
            for value in (
                args.gold_family_approvals,
                args.gold_family_approvals_sha256,
                args.species_review,
                args.species_review_sha256,
            )
        ):
            parser.error(
                "Gold registry and species review require a non-extended profile"
            )
        if not all(
            (
                args.reviewed_inputs,
                args.reviewed_inputs_sha256,
                args.supplemental_csv_dir,
                args.admission_policy,
                args.admission_policy_sha256,
            )
        ):
            parser.error(
                "extended candidate requires reviewed inputs, policy, sources and their SHA-256 pins"
            )
        if args.matching_policy_version != MATCHING_POLICY_VERSION:
            parser.error(
                "extended candidate does not support a v2 matching policy override"
            )
        reviewed = checked_bytes(args.reviewed_inputs, args.reviewed_inputs_sha256)
        pins = object_document(reviewed).get("source_sha256")
        if not isinstance(pins, dict) or set(pins) != {
            "_IUPHAR_target.csv",
            "_IUPHAR_family.csv",
        }:
            raise ValueError(
                "extended candidate requires the two supported source names"
            )
        sources = {
            name: checked_bytes(args.supplemental_csv_dir / name, digest)
            for name, digest in pins.items()
        }
        evidence = load_source_evidence(
            args.acquisition,
            args.acquisition_sha256,
            args.coverage,
            args.coverage_sha256,
        )
        bundle = compile_extended_snapshot_bundle(
            evidence,
            reviewed_inputs=reviewed,
            admission_policy=checked_bytes(
                args.admission_policy, args.admission_policy_sha256
            ),
            supplemental_csvs=sources,
            normalization_sha256=args.normalization_sha256,
        )
        publish_extended_snapshot_bundle(bundle, args.output_dir)
        print(f"snapshot_sha256={bundle.snapshot_sha256}")
        print(f"profile_sha256={bundle.profile_sha256}")
        return 0
    if (
        args.admission_policy
        or args.admission_policy_sha256
        or args.normalization_sha256
    ):
        parser.error("extended candidate options require --extended-candidate")
    bundle = build_snapshot_bundle(
        acquisition=args.acquisition,
        acquisition_sha256=args.acquisition_sha256,
        coverage=args.coverage,
        coverage_sha256=args.coverage_sha256,
        output_dir=args.output_dir,
        matching_policy_version=args.matching_policy_version,
        reviewed_inputs=args.reviewed_inputs,
        reviewed_inputs_sha256=args.reviewed_inputs_sha256,
        supplemental_csv_dir=args.supplemental_csv_dir,
        gold_family_approvals=args.gold_family_approvals,
        gold_family_approvals_sha256=args.gold_family_approvals_sha256,
        species_review=args.species_review,
        species_review_sha256=args.species_review_sha256,
    )
    print(f"snapshot_sha256={bundle.snapshot_sha256}")
    print(f"profile_sha256={bundle.profile_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
