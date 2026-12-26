"""Offline RF-007 qualification snapshot from the pinned ChEMBL Bronze batches."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import io
import json
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

import zstandard

from bioetl.application.core.record_normalization_processor import (
    RecordNormalizationProcessor,
)
from bioetl.application.pipelines.chembl.target_classified_transformer import (
    TargetClassifiedV40Transformer,
)
from bioetl.domain.context import PipelineContext
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v40_normalization_profile,
)
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)
from iuphar_target_class.identity_channels import candidate_business_fields
from tests.helpers.protocol_stubs import RecordingLogger
from tests.helpers.transformer_dependencies import build_test_transformer_dependencies

_ROOT = Path(__file__).resolve().parents[3]
_EVIDENCE = _ROOT / "reports/evidence"
_BATCHES = _EVIDENCE / "14807/batches.csv"
_SCENARIOS = _EVIDENCE / "14801/scenarios.csv"
_BATCHES_SHA = "ca726c51075d2e77bba0f43a7c47100a66466315a81c7a088fc2d3a340743b15"
_SCENARIOS_SHA = "e855990d09931ccce3b3c4bfecd646f0ed5d3b96821a682f23aa6a0373af05bb"
# #15351: canonical V4 inputs from #14807, independent of model answers.
BUSINESS_SHA256 = "69f92d95a7e34f14f846b6557c43bb3e7a81290973d80e446704eac1de8b08fe"


def _checked(data: bytes, expected: str, label: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch: {label}")
    return data


def _registry(path: Path, expected: str) -> list[dict[str, str]]:
    raw = _checked(path.read_bytes(), expected, path.name)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def scenarios() -> list[dict[str, str]]:
    """Return the original scenario order, including repeated target references."""
    return [
        row
        for row in _registry(_SCENARIOS, _SCENARIOS_SHA)
        if row["group"] in {"LABEL_BYPASS", "RECONSTRUCTED_103"}
    ]


def load_business(
    data: bytes, cases: list[dict[str, str]], *, expected: str = BUSINESS_SHA256
) -> dict[str, dict[str, object]]:
    """Check exact membership and original bytes before constructing classifier inputs."""
    rows = {}
    for line in data.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or row != candidate_business_fields(row):
            raise ValueError("non-business fields in RF-007 input")
        key = row.get("target_id")
        if not isinstance(key, str) or not key.strip() or key in rows:
            raise ValueError(f"missing or duplicate target_id: {key}")
        rows[key] = row
    if rows.keys() != {case["target_id"] for case in cases}:
        raise ValueError("RF-007 target_id set mismatch")
    _checked(data, expected, "business.jsonl")
    return rows


def _batch_lines(root: Path, entry: dict[str, str]) -> list[bytes]:
    relative = entry["relative_path"]
    path = root / relative
    if path.resolve(strict=True) != path:
        raise ValueError(f"redirected Bronze batch: {relative}")
    compressed = _checked(path.read_bytes(), entry["sha256"], relative)
    with zstandard.ZstdDecompressor().stream_reader(compressed) as stream:
        raw = _checked(stream.read(), entry["jsonl_sha256"], relative)
    lines = raw.splitlines()
    if len(lines) != int(entry["rows"]) or len(compressed) != int(entry["bytes"]):
        raise ValueError(f"Bronze batch size mismatch: {relative}")
    return lines


async def _capture(
    bronze: Path, cases: list[dict[str, str]]
) -> tuple[bytes, dict[str, dict[str, object]]]:
    transformer = TargetClassifiedV40Transformer(
        entity_type="target", dependencies=build_test_transformer_dependencies()
    )
    normalizer = RecordNormalizationProcessor(
        provider="chembl",
        entity_type="target",
        profile=target_v40_normalization_profile(),
    )
    wanted = {case["target_id"] for case in cases}
    rows: dict[str, bytes] = {}
    sources: dict[str, dict[str, object]] = {}
    for entry in _registry(_BATCHES, _BATCHES_SHA):
        if not entry["relative_path"].startswith("chembl/target/"):
            continue
        context = PipelineContext(
            run_id=RunID(UUID(entry["batch_id"])),
            run_type=RunType.INCREMENTAL,
            logger=RecordingLogger(),
        )
        for index, line in enumerate(_batch_lines(bronze, entry)):
            record = json.loads(line)
            key = record["target_chembl_id"]
            if key not in wanted:
                continue
            if key in rows:
                raise ValueError(f"duplicate Bronze target_id: {key}")
            staged = await transformer.transform_pre_silver(context, record, index)
            if staged is None:
                raise ValueError(f"target not staged: {key}")
            # Stop where finalize_pre_silver_record would call enrichment.
            fields = normalizer.normalize_business_data(staged.business_data)
            if fields.get("target_id") != key or fields != candidate_business_fields(
                fields
            ):
                raise ValueError(f"unexpected RF-007 business schema: {key}")
            rows[key] = (
                json.dumps(
                    fields,
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
                + b"\n"
            )
            sources[key] = {
                "batch_id": entry["batch_id"],
                "line": index + 1,
                "raw_sha256": hashlib.sha256(line).hexdigest(),
                "business_sha256": hashlib.sha256(rows[key]).hexdigest(),
            }
    return b"".join(rows[k] for k in sorted(rows)), sources


def capture(bronze: Path, root: Path) -> None:
    """Publish a fresh, verified snapshot only under an isolated qualification root."""
    destination = root / "rf007"
    validate_rehearsal_paths(
        {"snapshot": destination}, workspace=_ROOT, rehearsal_root=root
    )
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    cases = scenarios()
    data, sources = asyncio.run(_capture(bronze.resolve(strict=True), cases))
    rows = load_business(data, cases)
    manifest = {
        "schema": "rf007-business-v1",
        "contract": "4.0.0",
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=_ROOT, text=True
        ).strip(),
        "capture_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "batches_sha256": _BATCHES_SHA,
        "scenarios_sha256": _SCENARIOS_SHA,
        "business_sha256": BUSINESS_SHA256,
        "fields": sorted(next(iter(rows.values()))),
        "cases": [[r["case_id"], r["target_id"]] for r in cases],
        "sources": sources,
    }
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staged = Path(temp) / "rf007"
        staged.mkdir()
        snapshot = staged / "business.jsonl"
        snapshot.write_bytes(data)
        (staged / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        load_business(snapshot.read_bytes(), cases)
        staged.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    capture(args.bronze_root, args.output_root)
