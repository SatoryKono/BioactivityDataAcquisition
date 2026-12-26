"""Archive evidence must include each verified IUPHAR file exactly once."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest

from bioetl.domain.control_plane import (
    ControlPlaneArtifactLifecycleDecision,
    ControlPlaneArtifactSurface,
)
from bioetl.infrastructure.control_plane import iuphar_archive_inputs as archive
from bioetl.infrastructure.control_plane._file_artifact_lifecycle_refs import (
    build_artifact_ref,
)
from bioetl.infrastructure.control_plane.evidence_location_path_safety import (
    matches_iuphar_reference,
    portable_iuphar_dependency_uri,
    portable_iuphar_references,
)
from bioetl.infrastructure.control_plane.file_artifact_lifecycle_types import (
    _ProtectedRefs,
)

pytestmark = pytest.mark.unit

_PROFILE = PurePosixPath("configs/reference/iuphar/release-1/profile.json")


def _dependencies(release: Path, payload: object) -> list[Path]:
    manifest = release / "profile.json"
    raw = json.dumps(payload).encode()
    manifest.write_bytes(raw)
    return [
        path
        for _, path in archive._verified_dependencies(
            release.parent, manifest, hashlib.sha256(raw).hexdigest(), set()
        )
    ]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"artifact": "bioetl_iuphar_snapshot", "supplemental_csvs": []},
        {"artifact": "bioetl_iuphar_scope_review", "evidence_references": {}},
        {"artifact": "bioetl_iuphar_profile", "snapshot": "snapshot.json"},
        {
            "artifact": "bioetl_iuphar_profile",
            "snapshot": {"path": "../outside.json", "sha256": "a" * 64},
        },
        {
            "artifact": "bioetl_iuphar_profile",
            "snapshot": {"path": "snapshot.json", "sha256": "truncated"},
        },
    ],
)
def test_malformed_dependency_document_cannot_be_archived(
    tmp_path: Path, payload: object
) -> None:
    with pytest.raises(ValueError, match="iuphar_archive_reference_unverified"):
        _dependencies(tmp_path, payload)


def test_repeated_content_requires_consistent_pins(tmp_path: Path) -> None:
    data = tmp_path / "input.csv"
    data.write_bytes(b"id\n1\n")
    pin = {"path": data.name, "sha256": hashlib.sha256(data.read_bytes()).hexdigest()}
    conflicting = {**pin, "sha256": "0" * 64}
    manifest = {"artifact": "bioetl_iuphar_scope_review"}
    assert _dependencies(tmp_path, {**manifest, "evidence_references": [pin, pin]}) == [
        data.resolve()
    ]
    for claims in ([pin, conflicting], [conflicting]):
        with pytest.raises(ValueError, match="iuphar_archive_reference_unverified"):
            _dependencies(tmp_path, {**manifest, "evidence_references": claims})


def test_shared_manifest_with_untyped_payload_is_a_leaf(tmp_path: Path) -> None:
    leaf = tmp_path / "snapshot.json"
    leaf.write_bytes(b'{"targets": "unregistered input"}')
    edge = {"path": leaf.name, "sha256": hashlib.sha256(leaf.read_bytes()).hexdigest()}
    manifest = {
        "artifact": "bioetl_iuphar_profile",
        "snapshot": edge,
        "reference_bundle": edge,
    }
    assert _dependencies(tmp_path, manifest) == [leaf.resolve()]


def test_reference_input_is_retained_even_past_the_cutoff(tmp_path: Path) -> None:
    artifact = tmp_path / "profile.json"
    artifact.write_text('{"created_at":"2026-01-01T00:00:00+00:00"}', encoding="utf-8")
    refs = _ProtectedRefs(
        **{field.name: frozenset() for field in fields(_ProtectedRefs)}
    )
    result = build_artifact_ref(
        surface=ControlPlaneArtifactSurface.REFERENCE_INPUT,
        path=artifact,
        cutoff=datetime(2026, 2, 1, tzinfo=UTC),
        protected_refs=refs,
    )
    assert result.decision is ControlPlaneArtifactLifecycleDecision.RETAIN
    assert result.protected_by == ("pinned_reference_input",)


def test_portable_references_must_stay_within_the_loaded_release(
    tmp_path: Path,
) -> None:
    root = tmp_path / "configs"
    release = root.joinpath(*_PROFILE.parts[1:-1])
    profile = (release / _PROFILE.name).as_uri()
    foreign = (release.parent / "release-2" / "snapshot.json").as_uri()
    assert portable_iuphar_references(
        _PROFILE.as_posix(), profile, foreign, configs_root=root
    ) == (profile, foreign)
    for uri in (
        foreign,
        release.as_uri() + "/%FF.json",
        release.as_uri() + "/%2E%2E/file",
    ):
        assert (
            portable_iuphar_dependency_uri(uri, _PROFILE.as_posix(), configs_root=root)
            == uri
        )


@pytest.mark.parametrize(
    "uri", [None, "file:///D:/%FF/configs/reference/iuphar/release-1/profile.json"]
)
def test_missing_or_invalid_legacy_uri_is_not_a_profile_match(
    tmp_path: Path, uri: str | None
) -> None:
    assert not matches_iuphar_reference(uri, _PROFILE, tmp_path / _PROFILE)
