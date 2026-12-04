"""Architecture contracts for publishing an attested Docker OCI index."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("valid", None),
        ("legacy-attestation", None),
        ("unrelated-index", "does not match the scanned image ID"),
        ("single-manifest", "one linux/amd64 manifest and attestations linked"),
        ("additional-platform", "one linux/amd64 manifest and attestations linked"),
        ("swapped-platform", "does not match the platform manifest digest"),
        ("invalid-config", "does not contain a valid OCI image config"),
        ("wrong-reference", "one linux/amd64 manifest and attestations linked"),
        ("wrong-subject", "Invalid in-toto attestation manifest"),
        ("swapped-attestation", "does not match the attestation descriptor digest"),
        ("missing-sbom", "lacks BuildKit SLSA v1 provenance or SPDX SBOM"),
    ],
)
def test_ghcr_publish_verifies_scanned_image_identity(
    tmp_path: Path, case: str, error: str | None
) -> None:
    bash = shutil.which("bash")
    jq_setup = ""
    if os.name == "nt":
        git = shutil.which("git")
        git_bash = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
        bash = str(git_bash) if git_bash and git_bash.is_file() else None
        # Match the Linux runner's LF output when using native jq.exe.
        jq_setup = 'jq() { command jq -b "$@"; }\n'
    if not bash or not shutil.which("jq"):
        pytest.skip("Bash and jq are required to execute the publish step")

    image_manifest = "application/vnd.oci.image.manifest.v1+json"
    platform_bytes = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": image_manifest,
            "config": {
                "mediaType": "application/vnd.oci.image.config.v1+json",
                "digest": "invalid"
                if case == "invalid-config"
                else "sha256:" + "b" * 64,
            },
            "layers": [],
        }
    ).encode()
    platform_digest = "sha256:" + hashlib.sha256(platform_bytes).hexdigest()
    (tmp_path / "registry-platform.json").write_bytes(
        b"{}" if case == "swapped-platform" else platform_bytes
    )
    subject_digest = (
        "sha256:" + "c" * 64 if case == "wrong-subject" else platform_digest
    )
    attestation: dict[str, Any] = {
        "schemaVersion": 2,
        "mediaType": image_manifest,
        "layers": [
            {
                "mediaType": "application/vnd.in-toto+json",
                "annotations": {"in-toto.io/predicate-type": predicate},
            }
            for predicate in (
                "https://slsa.dev/provenance/v1",
                "https://spdx.dev/Document",
            )
            if not (case == "missing-sbom" and predicate == "https://spdx.dev/Document")
        ],
    }
    if case != "legacy-attestation":
        attestation["subject"] = {"digest": subject_digest}
    attestation_bytes = json.dumps(attestation).encode()
    attestation_digest = "sha256:" + hashlib.sha256(attestation_bytes).hexdigest()
    (tmp_path / "registry-attestation.json").write_bytes(
        b"{}" if case == "swapped-attestation" else attestation_bytes
    )

    platform = {
        "mediaType": image_manifest,
        "digest": platform_digest,
        "platform": {"os": "linux", "architecture": "amd64"},
    }
    attestation_descriptor = {
        "mediaType": image_manifest,
        "digest": attestation_digest,
        "platform": {"os": "unknown", "architecture": "unknown"},
        "annotations": {
            "vnd.docker.reference.type": "attestation-manifest",
            "vnd.docker.reference.digest": (
                attestation_digest if case == "wrong-reference" else platform_digest
            ),
        },
    }
    manifests = [platform, attestation_descriptor]
    if case == "additional-platform":
        manifests.append(
            {
                **platform,
                "digest": "sha256:" + "e" * 64,
                "platform": {"os": "linux", "architecture": "arm64"},
            }
        )
    index = json.dumps(
        {"schemaVersion": 2, "mediaType": image_manifest}
        if case == "single-manifest"
        else {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": manifests,
        }
    ).encode()
    (tmp_path / "registry-index.json").write_bytes(index)
    index_digest = "sha256:" + hashlib.sha256(index).hexdigest()
    scanned = tmp_path / "scanned-image"
    scanned.mkdir()
    expected_id = "sha256:" + "d" * 64 if case == "unrelated-index" else index_digest
    (scanned / "bioetl-image-id.txt").write_bytes((expected_id + "\n").encode())

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/docker-publish.yml").read_text(encoding="utf-8")
    )
    publish = next(
        step
        for step in workflow["jobs"]["docker-push"]["steps"]
        if step.get("id") == "publish"
    )
    commands = """
gh() { printf '%s\\n' "$SOURCE_SHA"; }
docker() {
  case "$1" in
    tag|push) return 0 ;;
    buildx)
      case "${5}" in
        *@"$PLATFORM_DIGEST") cat registry-platform.json ;;
        *@*) cat registry-attestation.json ;;
        *) cat registry-index.json ;;
      esac ;;
    *) return 99 ;;
  esac
}
"""
    sha = "a" * 40
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-c", jq_setup + commands + publish["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "SOURCE_SHA": sha,
            "TESTED_SHA": sha,
            "REPOSITORY": "owner/repo",
            "IMAGE_REF": f"bioetl:{sha}",
            "IMAGE_BASE": "ghcr.io/owner/bioactivitydataacquisition",
            "PLATFORM_DIGEST": platform_digest,
            "GITHUB_OUTPUT": "output.txt",
        },
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    output = tmp_path / "output.txt"
    if error is None:
        assert result.returncode == 0, result.stdout + result.stderr
        assert output.read_text(encoding="utf-8") == f"digest={index_digest}\n"
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert error in result.stdout
        assert not output.exists()
