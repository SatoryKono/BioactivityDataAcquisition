"""Create synthetic V36/V37 Delta tables for dry cutover rehearsal (#14011)."""

from pathlib import Path
import shutil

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
            write_deltalake(str(p), t, mode="overwrite")
            print(f"wrote {p} marker={marker} fields={len(fields)}")


def _main() -> None:
    tmp = Path("reports/local/v37-dry-data")
    if tmp.exists():
        shutil.rmtree(tmp)
    legacy = tmp / "legacy" / "data"
    candidate = tmp / "candidate" / "data"
    legacy.mkdir(parents=True, exist_ok=True)
    candidate.mkdir(parents=True, exist_ok=True)

    write_pair(legacy, "legacy-v36", _V36, None)
    write_pair(candidate, "cand-v37", _V37, EFFECTIVE_SUBCLASS_VERSION)

    cand_cfg = tmp / "candidate" / "configs"
    cand_cfg.mkdir(parents=True, exist_ok=True)
    print(f"LEGACY={legacy}")
    print(f"CANDIDATE={candidate}")


if __name__ == "__main__":
    _main()
