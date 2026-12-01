"""Revalidate saved replay objects without substituting current runtime inputs."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from bioetl.domain.control_plane import RunManifest, RunSourceRef
from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationInvalidError,
)
from bioetl.domain.normalization.json import stable_json_hash
from bioetl.infrastructure.control_plane.evidence_location_path_safety import (
    assert_path_within_trusted_base,
)
from bioetl.infrastructure.control_plane.file_effective_config_artifact_store import (
    FileEffectiveConfigArtifactStore,
)
from bioetl.infrastructure.storage.atomic import atomic_write_bytes

_PROFILE_REFERENCE = re.compile(
    r"configs/reference/iuphar/[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?/profile\.json"
)
_LEGACY_WINDOWS_FILE = re.compile(r"file:///[A-Za-z]:/(?P<path>[^?#\\\x00-\x20]+)")
_INVALID_WINDOWS_SEGMENT = re.compile(r'[/\\:<>"|?*\x00-\x1f]')


def portable_iuphar_references(
    configured_profile: str | None,
    profile_uri: str,
    snapshot_uri: str,
    *,
    configs_root: Path,
) -> tuple[str, str]:
    """Keep a repository-relative reference only for the loaded release pair."""
    original = (profile_uri, snapshot_uri)
    if (
        configured_profile is None
        or _PROFILE_REFERENCE.fullmatch(configured_profile) is None
    ):
        return original
    reference = PurePosixPath(configured_profile)
    local_profile = configs_root.joinpath(*reference.parts[1:])
    if original != (
        local_profile.as_uri(),
        local_profile.with_name("snapshot.json").as_uri(),
    ):
        return original
    return reference.as_posix(), reference.with_name("snapshot.json").as_posix()


def iuphar_profile_pin(manifest: RunManifest) -> tuple[PurePosixPath, str] | None:
    """Accept the exact profile and raw digest from the saved target config."""
    if getattr(manifest, "pipeline_name", None) != "chembl_target":
        return None
    classification = manifest.resolved_config.get("target_classification")
    if not isinstance(classification, dict):
        return None
    path = classification.get("snapshot_manifest")
    digest = classification.get("snapshot_manifest_sha256")
    if not isinstance(path, str) or _PROFILE_REFERENCE.fullmatch(path) is None:
        return None
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return None
    return PurePosixPath(path), digest


def _matches_reference(uri: str | None, reference: PurePosixPath, path: Path) -> bool:
    if uri is None:
        return False
    if uri in {reference.as_posix(), path.as_uri()}:
        return True
    legacy = _LEGACY_WINDOWS_FILE.fullmatch(uri)
    if legacy is None:
        return False
    try:
        # Decode segments separately so an encoded separator cannot add a component.
        parts = tuple(
            unquote(part, errors="strict") for part in legacy["path"].split("/")
        )
    except UnicodeDecodeError:
        return False
    if any(
        part in {"", ".", ".."} or _INVALID_WINDOWS_SEGMENT.search(part)
        for part in parts
    ):
        return False
    return len(parts) > len(reference.parts) and (
        tuple(part.casefold() for part in parts[-len(reference.parts) :])
        == tuple(part.casefold() for part in reference.parts)
    )


def _checked_document(
    path: Path, digest: str
) -> tuple[bool | None, dict[str, object] | None]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None, None
    if hashlib.sha256(raw).hexdigest() != digest:
        return False, None
    try:
        document = json.loads(raw)
    except (UnicodeError, ValueError):
        return None, None
    return (True, document) if isinstance(document, dict) else (None, None)


def verify_iuphar_source(
    source: RunSourceRef,
    pin: tuple[PurePosixPath, str],
    *,
    configs_root: Path,
) -> bool | None:
    """Verify only the profile and snapshot pair emitted by the IUPHAR producer."""
    if len(source.input_snapshots) != 2:
        return None
    profile_ref, snapshot_ref = sorted(
        source.input_snapshots,
        key=lambda ref: not ref.snapshot_id.startswith("profile:"),
    )
    profile_reference, profile_digest = pin
    if (
        profile_ref.snapshot_id != f"profile:{profile_digest}"
        or profile_ref.content_hash != profile_digest
    ):
        return None

    snapshot_reference = profile_reference.with_name("snapshot.json")
    profile_path = configs_root.joinpath(*profile_reference.parts[1:])
    snapshot_path = configs_root.joinpath(*snapshot_reference.parts[1:])
    try:
        profile_path = assert_path_within_trusted_base(
            profile_path, trusted_base=configs_root, field_name="IUPHAR profile"
        )
        snapshot_path = assert_path_within_trusted_base(
            snapshot_path, trusted_base=configs_root, field_name="IUPHAR snapshot"
        )
    except EvidenceLocationInvalidError:
        return None
    if not (
        _matches_reference(profile_ref.immutable_uri, profile_reference, profile_path)
        and _matches_reference(
            snapshot_ref.immutable_uri, snapshot_reference, snapshot_path
        )
    ):
        return None

    verdict, profile = _checked_document(profile_path, profile_digest)
    if profile is None:
        return verdict
    if profile.get("artifact") != "bioetl_iuphar_profile" or profile.get(
        "snapshot"
    ) != {"path": "snapshot.json", "sha256": snapshot_ref.content_hash}:
        return None
    verdict, snapshot = _checked_document(snapshot_path, snapshot_ref.content_hash)
    if snapshot is None:
        return verdict
    return (
        snapshot.get("artifact") == "bioetl_iuphar_snapshot"
        and snapshot.get("snapshot_id") == snapshot_ref.snapshot_id
    )


def _digest(value: str | None) -> str | None:
    token = (value or "").removeprefix("sha256:")
    return token if re.fullmatch(r"[0-9a-f]{64}", token) else None


def verify_file(path: Path, expected: str | None) -> bool | None:
    """Missing/unreadable objects stay unknown; mismatching bytes fail."""
    digest = _digest(expected)
    if digest is None:
        return None
    try:
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None
    return actual == digest


@dataclass(frozen=True)
class ReplayObjectVerifier:
    """Resolve only saved config, archived lock bytes and referenced Bronze files."""

    config_root: Path
    lock_root: Path
    bronze_root: Path
    # Optional evidence-location trust anchor; when set, absolute/file URI
    # snapshot paths must resolve under this base (RF-003/RF-004).
    trusted_base: Path | None = None
    iuphar_configs_root: Path | None = None

    def verify(self, manifest: RunManifest) -> dict[str, bool]:
        """Return current object checks; never trust historical boolean flags."""
        provenance = manifest.code_provenance
        values = {
            "effective_config_hash": self._config(manifest),
            "dependency_lock_hash": self._dependency_lock(
                provenance.dependency_lock_hash
            ),
            "input_snapshot_fingerprint": self._snapshots(manifest),
        }
        return {key: value for key, value in values.items() if value is not None}

    def _dependency_lock(self, expected: str | None) -> bool | None:
        lock_digest = _digest(expected)
        if lock_digest is None:
            return None
        path = self._contained(self.lock_root / lock_digest)
        return verify_file(path, lock_digest) if path is not None else None

    def _contained(self, path: Path) -> Path | None:
        """Return resolved ``path`` when it stays under ``trusted_base`` (if set)."""
        try:
            resolved = path.resolve(strict=False)
        except OSError:
            return None
        if self.trusted_base is None:
            return resolved
        try:
            base = self.trusted_base.resolve(strict=False)
        except OSError:
            return None
        return resolved if resolved.is_relative_to(base) else None

    def _load_contained_effective_config(
        self, run_id: object
    ) -> dict[str, object] | None:
        """Load effective-config JSON only when index + record stay trusted."""
        run_index = self.config_root / "_by_run_id" / f"{run_id}.txt"
        if self._contained(run_index) is None or not run_index.exists():
            return None
        artifact_id = run_index.read_text(encoding="utf-8").strip()
        if not artifact_id:
            return None
        artifact_path = self.config_root / f"{artifact_id}.json"
        if self._contained(artifact_path) is None:
            return None
        return FileEffectiveConfigArtifactStore(self.config_root).get(artifact_id)

    @staticmethod
    def _effective_config_hash_matches(
        payload: dict[str, object],
        *,
        expected_artifact_id: object,
        expected_digest: str,
    ) -> bool | None:
        """Compare persisted effective-config bytes to the manifest digest."""
        if payload.get("artifact_id") != expected_artifact_id:
            return False
        semantic = payload.get("semantic_artifact", payload)
        if not isinstance(semantic, dict):
            return None
        section = semantic.get("effective_execution_config")
        if not isinstance(section, dict) or "config_data" not in section:
            return None
        version = section.get("identity_version")
        if version != "effective-config-v1":
            return None
        return (
            stable_json_hash(
                {
                    "identity_version": version,
                    "config_data": section["config_data"],
                }
            )
            == expected_digest
        )

    def _config(self, manifest: RunManifest) -> bool | None:
        expected = _digest(manifest.code_provenance.effective_config_hash)
        if expected is None:
            return None
        try:
            # Contain index + selected JSON before reading so an outward
            # symlink under config_root cannot forge effective_config_hash.
            payload = self._load_contained_effective_config(manifest.run_id)
            if payload is None:
                return None
            return self._effective_config_hash_matches(
                payload,
                expected_artifact_id=(
                    manifest.code_provenance.effective_config_artifact_id
                ),
                expected_digest=expected,
            )
        except (OSError, ValueError, TypeError):
            return None

    def _snapshot_path(
        self, uri: str, provider: str = "", entity: str = ""
    ) -> Path | None:
        if uri.startswith("bronze://"):
            bronze_root = self.bronze_root.resolve()
            root = (bronze_root / provider / entity).resolve()
            if not root.is_relative_to(bronze_root):
                return None
            relative = Path(uri.removeprefix("bronze://"))
            prefix = Path(provider) / entity
            anchor = (
                bronze_root
                if prefix.parts and relative.parts[: len(prefix.parts)] == prefix.parts
                else root
            )
            candidate = (anchor / relative).resolve()
            if not candidate.is_relative_to(root):
                return None
            return self._contained(candidate)
        if uri.startswith("file://"):
            return self._contained(Path(uri.removeprefix("file://")))
        if "://" in uri or not uri:
            return None
        return self._contained(Path(uri))

    def _snapshots(self, manifest: RunManifest) -> bool | None:
        results: list[bool | None] = []
        configs_root = self.iuphar_configs_root
        pin = iuphar_profile_pin(manifest) if configs_root is not None else None
        for source in manifest.source_refs:
            if (
                configs_root is not None
                and pin is not None
                and (source.provider, source.entity)
                == ("iuphar", "target_classification")
                and getattr(source, "pipeline_name", None) == "chembl_target"
            ):
                results.append(
                    verify_iuphar_source(source, pin, configs_root=configs_root)
                )
                continue
            for snapshot in source.input_snapshots:
                path = self._snapshot_path(
                    snapshot.immutable_uri or "",
                    getattr(source, "provider", ""),
                    getattr(source, "entity", ""),
                )
                results.append(
                    verify_file(path, snapshot.content_hash) if path else None
                )
        if False in results:
            return False
        return True if results and all(value is True for value in results) else None

    def archive_lock(self, expected: str | None, source: Path) -> None:
        """Archive matching lock bytes during creation, never during reads."""
        digest = _digest(expected)
        if digest is None:
            return
        for directory in (source, *source.parents):
            for name in ("uv.lock", "poetry.lock"):
                candidate = directory / name
                if verify_file(candidate, digest) is not True:
                    continue
                # Preserve exact bytes, including CRLF.
                content = candidate.read_bytes()
                if hashlib.sha256(content).hexdigest() != digest:
                    return
                destination = self.lock_root / digest
                if destination.exists():
                    return
                self.lock_root.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(destination, content)
                return
