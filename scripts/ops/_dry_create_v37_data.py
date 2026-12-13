"""Create synthetic V36/V37 Delta tables for dry cutover rehearsal (#14011)."""

import argparse
import os
import sys
from pathlib import Path

import pyarrow as pa
from deltalake import write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)

_V36 = sorted(target_classification_fields_for_version("3.6.0"))
_V37 = sorted(target_classification_fields_for_version("3.7.0"))


def write_pair(
    root: Path, tag: str, fields: tuple[str, ...] | list[str], marker: str | None
) -> None:
    data = {"target_id": [tag]}
    for f in fields:
        if f == EFFECTIVE_SUBCLASS_MARKER and marker is not None:
            data[f] = [marker]
        else:
            data[f] = [f + ":" + tag]
    t = pa.table(data)
    for layer in ("silver", "gold"):
        for owner in ("chembl", "composite"):
            p = root / "output" / layer / owner / "target"
            write_deltalake(str(p), t)
            print(f"wrote {p} marker={marker} fields={len(fields)}")


def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root", type=Path, help="New directory for this rehearsal's data"
    )
    root = parser.parse_args().root
    root.mkdir(parents=True)
    legacy = root / "legacy" / "data"
    candidate = root / "candidate" / "data"
    legacy.mkdir(parents=True, exist_ok=True)
    candidate.mkdir(parents=True, exist_ok=True)

    write_pair(legacy, "legacy-v36", _V36, None)
    write_pair(candidate, "cand-v37", _V37, EFFECTIVE_SUBCLASS_VERSION)

    print(f"LEGACY={legacy}")
    print(f"CANDIDATE={candidate}")


def _exit_after_flush() -> None:
    """Leave the process once the rehearsal tables are durable.

    The Delta writer keeps a native thread pool alive until interpreter
    teardown. On the Linux runner that pool is still joinable when the
    interpreter finalizes, so the process aborts after every table is already
    written and the rehearsal fails on the exit code instead of on the data.
    Flushing the streams and leaving immediately keeps the exit deterministic.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    _main()
    _exit_after_flush()
