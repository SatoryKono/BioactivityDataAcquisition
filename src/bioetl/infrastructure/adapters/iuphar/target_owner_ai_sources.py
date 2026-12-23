"""Verify and resolve the frozen AI provider evidence without extracting archives."""

from __future__ import annotations

import hashlib
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile, ZipInfo

from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    OwnerAIReviewArtifacts,
    _object,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import _digest


def _member_name(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid AI source bundle member name")
    path = PurePosixPath(value)
    if (
        not value
        or not path.parts
        or path.is_absolute()
        or path.as_posix() != value
        or any(part in {".", ".."} for part in path.parts)
        or "\\" in value
        or ":" in value
        or "\x00" in value
    ):
        raise ValueError("Unsafe AI source bundle member name")
    return value


def _manifest_members(raw: bytes) -> dict[str, str]:
    manifest = _object(raw, "source manifest")
    files = manifest.get("files")
    if (
        manifest.get("schema") != "bioetl_owner_ai_source_manifest_v1"
        or not isinstance(files, dict)
        or not files
    ):
        raise ValueError("AI source manifest is missing or empty")
    expected: dict[str, str] = {}
    for name, digest in files.items():
        name = _member_name(name)
        if not isinstance(digest, str) or not _digest(digest):
            raise ValueError("Invalid AI source manifest digest")
        expected[name] = digest
    return expected


def _verify_archive_member(
    archive: ZipFile, entry: ZipInfo, expected_digest: str
) -> None:
    mode = entry.external_attr >> 16
    if (
        entry.is_dir()
        or entry.orig_filename != entry.filename
        or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
        or entry.flag_bits & 1
    ):
        raise ValueError("AI source archive requires ordinary readable files")
    digest = hashlib.sha256()
    with archive.open(entry) as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if entry.file_size == 0 or digest.hexdigest() != expected_digest:
        raise ValueError("AI source archive payload differs from its manifest")


def _verified_manifest(raw: bytes, archive: ZipFile) -> dict[str, str]:
    expected = _manifest_members(raw)
    entries = archive.infolist()
    if (
        len(entries) != len(expected)
        or {_member_name(entry.filename) for entry in entries} != expected.keys()
    ):
        raise ValueError("AI source archive differs from its complete unique manifest")
    for entry in entries:
        _verify_archive_member(archive, entry, expected[entry.filename])
    return expected


def _json_pointer(document: object, pointer: object) -> object:
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError("AI source evidence lacks a JSON pointer")
    for encoded in pointer[1:].split("/"):
        key = encoded.replace("~1", "/").replace("~0", "~")
        try:
            if isinstance(document, dict):
                document = document[key]
            elif isinstance(document, list) and key.isdecimal():
                document = document[int(key)]
            else:
                raise ValueError("AI source pointer traverses a scalar")
        except (IndexError, KeyError) as exc:
            raise ValueError("AI source pointer does not resolve") from exc
    return document


def _same_uniprot_record(
    reference: Mapping[str, object], uniprot: Mapping[str, object]
) -> bool:
    pointer = reference.get("json_pointer")
    entry_pointer = uniprot.get("json_pointer")
    name = reference.get("file", reference.get("raw_record"))
    return (
        isinstance(name, str)
        and isinstance(uniprot.get("file"), str)
        and name.replace("\\", "/") == str(uniprot["file"]).replace("\\", "/")
        and reference.get("sha256") == uniprot.get("sha256")
        and isinstance(pointer, str)
        and isinstance(entry_pointer, str)
        and (pointer == entry_pointer or pointer.startswith(entry_pointer + "/"))
    )


def _same_go_record(record: object, card: Mapping[str, str]) -> bool:
    return (
        isinstance(record, dict)
        and record.get("geneProductId") == "UniProtKB:" + card["accession"]
        and str(record.get("taxonId")) == card["taxon"]
        and record.get("qualifier") == "enables"
        and isinstance(record.get("goId"), str)
    )


class AIReviewSourceBundle:
    """Read verified source bytes and cache parsed records for repeated card references."""

    def __init__(self, archive: ZipFile, manifest: bytes) -> None:
        self._archive = archive
        self._digests = _verified_manifest(manifest, archive)
        self._documents: dict[str, object] = {}

    def reference(self, reference: Mapping[str, object]) -> object | None:
        """Bind a provider pointer to an exact manifest member and resolved record."""
        filename = reference.get("file", reference.get("raw_record"))
        if not isinstance(filename, str):
            raise ValueError("AI source evidence lacks a named bundle member")
        name = _member_name(filename.replace("\\", "/"))
        if name not in self._digests or reference.get("sha256") != self._digests[name]:
            raise ValueError("AI source evidence is not bound to the verified manifest")
        if "json_pointer" not in reference:
            return None
        if name not in self._documents:
            self._documents[name] = strict_json(self._archive.read(name))
        return _json_pointer(self._documents[name], reference["json_pointer"])

    def verify_references(self, value: object) -> int:
        """Validate all nested raw file pointers and count the resolved references."""
        if isinstance(value, list):
            return sum(self.verify_references(item) for item in value)
        if not isinstance(value, dict):
            return 0
        count = 0
        if "file" in value or "raw_record" in value:
            self.reference(value)
            count = 1
        return count + sum(self.verify_references(item) for item in value.values())

    def exact_protein_references(
        self, value: object, card: Mapping[str, str], uniprot: Mapping[str, object]
    ) -> int:
        """Count source references bound to this protein, rather than another card."""
        if isinstance(value, list):
            return sum(
                self.exact_protein_references(item, card, uniprot) for item in value
            )
        if not isinstance(value, dict):
            return 0
        count = 0
        if "file" in value or "raw_record" in value:
            record = self.reference(value)
            same_uniprot_record = _same_uniprot_record(value, uniprot)
            same_go_record = _same_go_record(record, card)
            count = int(same_uniprot_record or same_go_record)
        return count + sum(
            self.exact_protein_references(item, card, uniprot)
            for item in value.values()
        )


@contextmanager
def verified_ai_sources(
    artifacts: OwnerAIReviewArtifacts,
) -> Iterator[AIReviewSourceBundle]:
    """Check the complete archive from pinned bytes before reading card evidence."""
    try:
        with ZipFile(BytesIO(artifacts.ai_source_bundle)) as archive:
            yield AIReviewSourceBundle(archive, artifacts.ai_source_manifest)
    except (BadZipFile, OSError, RuntimeError) as exc:
        raise ValueError("AI source archive cannot be verified") from exc
