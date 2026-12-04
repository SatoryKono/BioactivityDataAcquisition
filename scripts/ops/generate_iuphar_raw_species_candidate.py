"""Render the source-bound, unreviewed raw species candidate on explicit request."""

from __future__ import annotations

import argparse
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    render_raw_candidate,
)
from iuphar_target_class.reference_catalog import Limits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    output = args.output.resolve()
    source = output.parent / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    profile, snapshot = render_raw_candidate(
        source, limits=Limits(1000000, 10000), version=args.version
    )
    output.mkdir(parents=True, exist_ok=True)
    # Never overwrite an existing candidate, even if only one file exists.
    paths = (output / "candidate-profile.json", output / "snapshot.json")
    if any(path.exists() for path in paths):
        raise FileExistsError("candidate output already exists")
    for path, data in zip(paths, (profile, snapshot), strict=True):
        with path.open("xb") as stream:
            stream.write(data)


if __name__ == "__main__":
    main()
