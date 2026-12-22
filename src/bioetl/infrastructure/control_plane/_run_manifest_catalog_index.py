"""Source-bound, optional persisted projection for cold manifest-catalog reads."""

from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from bioetl.domain.control_plane import RunManifest
from bioetl.infrastructure.storage.atomic import atomic_write
from bioetl.infrastructure.storage.file_metadata_index import FileStatSignature

_INDEX_VERSION = 1
MAX_RETAINED_SOURCE_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CatalogSignature:
    manifests: dict[str, FileStatSignature]
    run_indexes: dict[str, FileStatSignature]

    @property
    def source_bytes(self) -> int:
        return sum(signature[2] for signature in self.manifests.values())


@dataclass(frozen=True, slots=True)
class CatalogSnapshot:
    signature: CatalogSignature
    by_file: dict[str, RunManifest]
    ordered: tuple[RunManifest, ...]


def _line(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        + b"\n"
    )


def _signatures(raw: object) -> dict[str, FileStatSignature]:
    if not isinstance(raw, dict):
        raise ValueError("Catalog index signature must be a mapping")
    result: dict[str, FileStatSignature] = {}
    for name, info in raw.items():
        if (
            not isinstance(name, str)
            or not isinstance(info, list)
            or len(info) != 6
            or any(type(value) is not int for value in info)
            or info[2] < 0
        ):
            raise ValueError("Catalog index signature is malformed")
        result[name] = tuple(info)
    return result


def _read_line(stream: gzip.GzipFile) -> bytes:
    line = stream.readline(MAX_RETAINED_SOURCE_BYTES + 1)
    if not line.endswith(b"\n") or len(line) > MAX_RETAINED_SOURCE_BYTES:
        raise ValueError("Catalog index line is incomplete or oversized")
    return line


def load_catalog_index(path: Path, base_path: Path) -> CatalogSnapshot:
    """Decode a checksummed index. Its signatures still require live revalidation."""
    digest = hashlib.sha256()
    with gzip.open(path, "rb") as source:
        header_line = _read_line(source)
        digest.update(header_line)
        header = json.loads(header_line)
        if (
            not isinstance(header, dict)
            or header.get("version") != _INDEX_VERSION
            or header.get("source") != str(base_path.absolute())
        ):
            raise ValueError("Catalog index source or schema mismatch")
        signature = CatalogSignature(
            _signatures(header.get("manifests")), _signatures(header.get("run_indexes"))
        )
        if signature.source_bytes > MAX_RETAINED_SOURCE_BYTES:
            raise ValueError("Catalog index exceeds the retained source budget")
        by_file: dict[str, RunManifest] = {}
        total = len(header_line)
        for _ in signature.manifests:
            record_line = _read_line(source)
            total += len(record_line)
            if total > MAX_RETAINED_SOURCE_BYTES * 2:
                raise ValueError("Catalog index exceeds the decoded size budget")
            digest.update(record_line)
            record = json.loads(record_line)
            if not isinstance(record, dict):
                raise ValueError("Catalog index record must be an object")
            file_id, payload = record.get("file_id"), record.get("manifest")
            if (
                not isinstance(file_id, str)
                or file_id not in signature.manifests
                or file_id in by_file
                or not isinstance(payload, dict)
            ):
                raise ValueError("Catalog index record identity is malformed")
            by_file[file_id] = RunManifest.from_dict(payload)
        if json.loads(_read_line(source)) != {
            "sha256": digest.hexdigest()
        } or source.read(1):
            raise ValueError("Catalog index checksum mismatch")
    return CatalogSnapshot(signature, by_file, ())


def save_catalog_index(path: Path, base_path: Path, snapshot: CatalogSnapshot) -> None:
    """Atomically publish a validated catalog projection for future processes."""
    digest = hashlib.sha256()
    with (
        atomic_write(path) as destination,
        gzip.GzipFile(
            fileobj=destination, mode="wb", compresslevel=1, mtime=0
        ) as output,
    ):
        header = _line(
            {
                "version": _INDEX_VERSION,
                "source": str(base_path.absolute()),
                "manifests": snapshot.signature.manifests,
                "run_indexes": snapshot.signature.run_indexes,
            }
        )
        digest.update(header)
        output.write(header)
        for file_id, manifest in sorted(snapshot.by_file.items()):
            record = _line({"file_id": file_id, "manifest": manifest.to_dict()})
            digest.update(record)
            output.write(record)
        output.write(_line({"sha256": digest.hexdigest()}))
