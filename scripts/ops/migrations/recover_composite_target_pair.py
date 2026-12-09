"""Restore an interrupted local Composite Target 1.7 pair from verified evidence."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.storage.composite_target_pair_recovery import (
    recover_composite_target_pair,
)


def main(argv: list[str] | None = None) -> int:
    """Restore a sealed partial write after verifying its profile and destinations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--silver-path", type=Path, required=True)
    parser.add_argument("--gold-path", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--recovery-root", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--profile-sha256", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt-id", required=True)
    args = parser.parse_args(argv)
    try:
        profile = load_profile(
            args.profile, args.profile_sha256, require_acceptance=True
        )
        store = LocalTargetClassificationEvidenceStore(
            args.evidence_root,
            mode="enrich",
            snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
            profile_sha256=profile.profile_sha256,
            normalization_version=profile.normalization_version,
            rules_version=profile.rules_version,
            classification_schema_version=profile.classification_schema_version,
            matching_policy_version=profile.matching_policy_version,
        )
        result = recover_composite_target_pair(
            silver_path=args.silver_path,
            gold_path=args.gold_path,
            silver_table="composite/target",
            gold_table="composite/target",
            evidence_store=store,
            run_id=args.run_id,
            attempt_id=args.attempt_id,
            recovery_root=args.recovery_root,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(asdict(result), default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
