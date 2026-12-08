"""Run an opt-in target subclass qualification against a local Bronze copy."""

from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path

import yaml

from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_destinations,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)

_WORKSPACE = Path(__file__).resolve().parents[2]
_TARGET = Path("entities/chembl/target.yaml")
_COMPOSITE = Path("composites/target.yaml")


def _run(kind: str, root: Path, bronze_date: date) -> int:
    configs = root / "configs"
    data = root / "data"
    output = data / "output"
    reports = root / "run-reports"
    archive = root / "archive"
    bronze = output / "bronze"
    marker = root / ".target-subclass-qualification"
    destinations = {
        owner: (
            output / "silver" / owner / "target",
            output / "gold" / owner / "target",
        )
        for owner in ("chembl", "composite")
    }
    paths = (
        configs,
        data,
        reports,
        archive,
        bronze,
        marker,
        *(path for pair in destinations.values() for path in pair),
    )
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(paths)},
        workspace=_WORKSPACE,
        rehearsal_root=root,
    )
    if any(
        path.is_symlink() or path.is_junction()
        for item in paths
        for path in (item, *item.parents)
    ):
        raise ValueError("qualification paths cannot use symlinks or junctions")
    if not bronze.is_dir() or not configs.is_dir():
        raise ValueError("prepare local configs and data/output/bronze first")
    target = yaml.safe_load((configs / _TARGET).read_bytes())["pipeline"][
        "target_classification"
    ]
    if target.get("mode") != "enrich" or target.get("table_contract") != "3.6.0":
        raise ValueError(
            "qualification requires an isolated enrich config with target 3.6.0"
        )
    if kind == "composite":
        composite = yaml.safe_load((configs / _COMPOSITE).read_bytes())["composite"]
        if composite.get("gold_contract_version") != "1.6.0":
            raise ValueError("Composite qualification requires Gold 1.6.0")
    if any(
        path.exists()
        for path in (
            reports,
            archive,
            *destinations["chembl"],
            *destinations["composite"],
        )
    ):
        raise ValueError(
            "qualification requires fresh output tables, reports and archive"
        )

    command = (
        ["workflow", "run", "chembl_target"]
        if kind == "workflow"
        else [
            "run-composite",
            "--composite",
            "target",
            "--cached-bronze-dependencies",
            "--no-health-server",
        ]
    )
    command += [
        "--limit",
        "1000",
        "--use-cached-bronze",
        "--cached-bronze-date",
        bronze_date.isoformat(),
        "--required-persistence-profile",
        "degraded_observable",
        "--no-ensure-observability-backend",
    ]
    marker.mkdir()
    os.environ.update(
        BIOETL_CONFIGS_ROOT=str(configs),
        BIOETL_DATA_DIR=str(data),
        BIOETL_REPORT_ROOT=str(reports),
        BIOETL_ARCHIVE_ROOT=str(archive),
    )
    # Delay CLI imports until the isolated configuration is installed.
    from bioetl.interfaces.cli.main import cli

    with isolated_target_v36_destinations(
        workspace=_WORKSPACE,
        rehearsal_root=root,
        standalone=destinations["chembl"],
        composite=destinations["composite"] if kind == "composite" else None,
    ):
        return int(cli.main(args=command, standalone_mode=False) or 0)


def main(argv: list[str] | None = None) -> int:
    """Parse the requested run and report isolation or CLI errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("workflow", "composite"))
    parser.add_argument("--attempt-root", type=Path, required=True)
    parser.add_argument("--bronze-date", type=date.fromisoformat, required=True)
    args = parser.parse_args(argv)
    try:
        return _run(args.kind, args.attempt_root, args.bronze_date)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
