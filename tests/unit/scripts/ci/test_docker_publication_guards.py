"""Fail-closed publication guards, executed without credentials or network writes."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = next(
    path
    for path in Path(__file__).resolve().parents
    if (path / "pyproject.toml").is_file()
)
SHA = "a" * 40
IMAGE_ID = "sha256:" + "b" * 64
DIGEST = "sha256:" + "c" * 64
REQUIRED = {
    "bioetl-image-id.txt",
    "bioetl-image-provenance.txt",
    "bioetl-pip-freeze.txt",
    "bioetl.spdx.json",
    "docker-build-metadata.json",
    "github-trivy-alerts.json",
    "trivy-alerts.csv",
    "trivy-base-results.json",
    "trivy-fixability-audit.json",
    "trivy-results.json",
    "trivy-results.sarif",
    "trivy-version.json",
}


def _write(path, value):
    Path(path).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def guard(tmp_path, monkeypatch):
    source = (ROOT / "scripts/engineering/ci/publish_docker_image.sh").read_text(
        encoding="utf-8"
    )
    blocks = dict(re.findall(r"python3 - <<'([A-Z]+)'\n(.*?)^\1$", source, re.M | re.S))
    monkeypatch.chdir(tmp_path)
    for key, value in {
        "CIRCLE_SHA1": SHA,
        "CIRCLE_WORKFLOW_ID": "workflow-proof",
        "IMAGE_DIGEST": DIGEST,
    }.items():
        monkeypatch.setenv(key, value)

    def execute(name, response=None):
        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda *args, **kwargs: io.BytesIO(json.dumps(response).encode()),
        )
        exec(compile(blocks[name], "publication-" + name, "exec"), {})

    return execute


@pytest.fixture
def manifest(guard):
    for name in REQUIRED | {"bioetl-scanned-image.tar.zst"}:
        Path(name).write_text("{}", encoding="utf-8")
    lines = [
        hashlib.sha256(Path(name).read_bytes()).hexdigest() + "  " + name
        for name in sorted(REQUIRED)
    ]
    Path("baseline.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path("scanned-image.sha256").write_text(
        "0" * 64 + "  bioetl-scanned-image.tar.zst\n", encoding="utf-8"
    )
    return lines


def test_complete_manifest_is_accepted(guard, manifest):
    assert guard("MANIFEST") is None


@pytest.mark.parametrize(
    "corruption", ["missing", "duplicate", "traversal", "absent-file"]
)
def test_incomplete_or_unsafe_manifest_is_rejected(guard, manifest, corruption):
    if corruption == "missing":
        manifest.pop()
    elif corruption == "duplicate":
        manifest.append(manifest[0])
    elif corruption == "traversal":
        manifest[0] = manifest[0].replace("  ", "  ../")
    else:
        Path("bioetl-image-id.txt").unlink()
    Path("baseline.sha256").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    with pytest.raises(AssertionError):
        guard("MANIFEST")


@pytest.fixture
def metadata(guard):
    value = {
        "producer": "circleci",
        "source_sha": SHA,
        "run_attempt": "workflow-proof",
        "image_ref": "bioetl:" + SHA,
        "run_id": "123",
        "image_id": IMAGE_ID,
    }
    _write("docker-build-metadata.json", value)
    Path("bioetl-image-id.txt").write_text(IMAGE_ID + "\n", encoding="utf-8")
    _write(
        "trivy-results.json",
        {
            "Metadata": {"ImageID": IMAGE_ID},
            "Results": [{"Target": "probe", "Vulnerabilities": []}],
        },
    )
    return value


def test_matching_clean_producer_is_accepted(guard, metadata):
    assert guard("VERIFY") is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_sha", "d" * 40),
        ("run_attempt", "foreign"),
        ("image_ref", "bioetl:foreign"),
        ("producer", "local"),
    ],
)
def test_foreign_provenance_is_rejected(guard, metadata, field, value):
    _write("docker-build-metadata.json", dict(metadata, **{field: value}))
    with pytest.raises(AssertionError):
        guard("VERIFY")


@pytest.mark.parametrize("corruption", ["image", "vulnerability", "empty"])
def test_scan_substitution_and_blocking_findings_are_rejected(
    guard, metadata, corruption
):
    scan = json.loads(Path("trivy-results.json").read_text())
    if corruption == "image":
        scan["Metadata"]["ImageID"] = "sha256:" + "d" * 64
    elif corruption == "empty":
        scan["Results"] = []
    else:
        scan["Results"][0]["Vulnerabilities"] = [
            {
                "VulnerabilityID": "CVE-2099-0001",
                "PkgName": "probe",
                "InstalledVersion": "1",
                "FixedVersion": "2",
                "Severity": "HIGH",
            }
        ]
    _write("trivy-results.json", scan)
    with pytest.raises((AssertionError, ValueError)):
        guard("VERIFY")


@pytest.mark.parametrize(
    "corruption", [None, "unapproved", "foreign-producer", "failed-producer"]
)
def test_server_approval_binds_successful_producer(guard, metadata, corruption):
    jobs = [
        {
            "name": "docker-publish-approval",
            "id": "approval-id",
            "status": "success",
            "approved_by": "human-id",
        },
        {"name": "docker-security-baseline", "status": "success", "job_number": 123},
    ]
    if corruption == "unapproved":
        jobs[0]["status"] = "on_hold"
    elif corruption == "foreign-producer":
        jobs[1]["job_number"] = 999
    elif corruption == "failed-producer":
        jobs[1]["status"] = "failed"
    if corruption:
        with pytest.raises(AssertionError):
            guard("APPROVAL", {"items": jobs})
    else:
        guard("APPROVAL", {"items": jobs})
        assert (
            json.loads(Path("approval.json").read_text())["producer_job_number"] == 123
        )


@pytest.mark.parametrize("current", [True, False])
def test_stale_main_is_rejected(guard, current):
    response = {"object": {"sha": SHA if current else "d" * 40}}
    if current:
        guard("CURRENT", response)
    else:
        with pytest.raises(SystemExit, match="no longer current main"):
            guard("CURRENT", response)


@pytest.mark.parametrize("same_image", [True, False])
def test_sha_tag_cannot_be_rebound(guard, metadata, same_image):
    _write(
        "existing-manifest.json",
        {"config": {"digest": IMAGE_ID if same_image else "sha256:" + "d" * 64}},
    )
    if same_image:
        guard("EXISTING")
    else:
        with pytest.raises(AssertionError, match="different image"):
            guard("EXISTING")


@pytest.mark.parametrize("corruption", [None, "predicate", "digest"])
def test_verified_attestations_bind_predicates_and_digest(guard, corruption):
    for output, source in [
        ("provenance-verification.json", "provenance.json"),
        ("sbom-verification.json", "bioetl.spdx.json"),
    ]:
        predicate = {"expected": source}
        _write(source, predicate)
        statement = {
            "subject": [{"digest": {"sha256": DIGEST.removeprefix("sha256:")}}],
            "predicate": predicate,
        }
        if corruption == "predicate":
            statement["predicate"] = {"wrong": True}
        elif corruption == "digest":
            statement["subject"][0]["digest"]["sha256"] = "d" * 64
        _write(
            output,
            {"payload": base64.b64encode(json.dumps(statement).encode()).decode()},
        )
    if corruption:
        with pytest.raises(AssertionError, match="No verified attestation"):
            guard("CLAIMS")
    else:
        guard("CLAIMS")


def test_github_publish_requires_successful_main_integrity_and_current_main():
    caller = yaml.safe_load(
        (ROOT / ".github/workflows/main-ghcr-publish.yml").read_text(encoding="utf-8")
    )
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/docker-publish.yml").read_text(encoding="utf-8")
    )
    publish = caller["jobs"]["publish"]
    assert "workflow_run.conclusion == 'success'" in publish["if"]
    assert "workflow_run.event == 'push'" in publish["if"]
    assert "workflow_run.head_branch == 'main'" in publish["if"]
    assert publish["uses"] == "./.github/workflows/docker-publish.yml"
    assert publish["with"]["artifact-run-id"] == "${{ github.event.workflow_run.id }}"
    gate = workflow["jobs"]["docker-publish-gate"]
    push = workflow["jobs"]["docker-push"]
    assert gate["if"] == "github.ref == 'refs/heads/main'"
    assert gate["permissions"]["actions"] == "read"
    assert gate["steps"][0]["env"]["RUN_ID"] == "${{ github.run_id }}"
    gate_script = gate["steps"][0]["run"]
    assert "--status waiting" in gate_script
    assert "--status pending" in gate_script
    assert "--limit 100" in gate_script
    assert "main-ghcr-publish.yml" in gate_script
    assert push["needs"] == ["docker-publish-gate"]
    assert "needs.docker-publish-gate.outputs.current == 'true'" in push["if"]
    assert push["environment"] == "ghcr-publish"
    assert push["concurrency"]["cancel-in-progress"] is False


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("valid", None),
        ("wrong-platform", "image config is not linux/amd64"),
        ("missing-revision", "image revision differs from checkout"),
        ("wrong-revision", "image revision differs from checkout"),
        ("wrong-layer-hash", "digest mismatch"),
        ("wrong-predicate", "invalid in-toto predicate"),
        ("wrong-subject", "in-toto subject does not match the platform"),
        ("missing-sbom", "missing SLSA v1 or SPDX SBOM statement"),
    ],
)
def test_buildkit_oci_checks_attestation_payloads(tmp_path, case, error):
    manifest_type = "application/vnd.oci.image.manifest.v1+json"
    index_type = "application/vnd.oci.image.index.v1+json"
    members = {}

    def put_blob(media_type, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        digest = hashlib.sha256(raw).hexdigest()
        members["blobs/sha256/" + digest] = raw
        return {"digest": "sha256:" + digest, "size": len(raw), "mediaType": media_type}

    labels = {}
    if case != "missing-revision":
        labels["org.opencontainers.image.revision"] = (
            "b" * 40 if case == "wrong-revision" else SHA
        )
    config = put_blob(
        "application/vnd.oci.image.config.v1+json",
        {
            "os": "linux",
            "architecture": "arm64" if case == "wrong-platform" else "amd64",
            "config": {"Labels": labels},
        },
    )
    layer = put_blob("application/vnd.oci.image.layer.v1.tar+gzip", b"layer")
    if case == "wrong-layer-hash":
        members["blobs/sha256/" + layer["digest"][7:]] = b"other"
    image = put_blob(
        manifest_type,
        {
            "schemaVersion": 2,
            "mediaType": manifest_type,
            "config": config,
            "layers": [layer],
        },
    )
    image["platform"] = {"os": "linux", "architecture": "amd64"}
    layers = []
    for predicate in ("https://slsa.dev/provenance/v1", "https://spdx.dev/Document"):
        is_sbom = predicate == "https://spdx.dev/Document"
        if is_sbom and case == "missing-sbom":
            continue
        statement = {
            "_type": "https://in-toto.io/Statement/v1",
            "predicateType": "wrong"
            if is_sbom and case == "wrong-predicate"
            else predicate,
            "subject": [
                {
                    "digest": {
                        "sha256": (
                            DIGEST if case == "wrong-subject" else image["digest"]
                        )[7:]
                    }
                }
            ],
            "predicate": {},
        }
        attest_layer = put_blob("application/vnd.in-toto+json", statement)
        attest_layer["annotations"] = {"in-toto.io/predicate-type": predicate}
        layers.append(attest_layer)
    attachment = put_blob(
        manifest_type,
        {
            "schemaVersion": 2,
            "mediaType": manifest_type,
            "config": put_blob("application/vnd.oci.empty.v1+json", {}),
            "layers": layers,
        },
    )
    attachment["platform"] = {"os": "unknown", "architecture": "unknown"}
    attachment["annotations"] = {
        "vnd.docker.reference.type": "attestation-manifest",
        "vnd.docker.reference.digest": image["digest"],
    }
    index = put_blob(
        index_type,
        {"schemaVersion": 2, "mediaType": index_type, "manifests": [image, attachment]},
    )
    members["index.json"] = json.dumps({"manifests": [index]}).encode()
    path = tmp_path / "image.tar"
    with tarfile.open(path, "w") as archive:
        for name, data in members.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/docker.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["docker-build"]["steps"]
    build = next(step for step in steps if step.get("id") == "build")
    assert "org.opencontainers.image.revision=${{ github.sha }}" in (
        build["with"]["labels"].splitlines()
    )
    step = next(
        step
        for step in steps
        if step["name"] == "Verify BuildKit OCI blobs and attestation subjects"
    )
    assert '"${BUILD_DIGEST}" "${GITHUB_SHA}"' in step["run"]
    script = step["run"].split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(path), index["digest"], SHA],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if error is None:
        assert result.returncode == 0, result.stderr
        assert image["digest"] in result.stdout
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert error in result.stderr


@pytest.mark.parametrize("failure", [None, "index-digest", "stale-main"])
def test_github_publication_checks_live_guards(tmp_path, monkeypatch, failure):
    bash = shutil.which("bash")
    jq_setup = ""
    if sys.platform == "win32":
        git = shutil.which("git")
        git_bash = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
        bash = str(git_bash) if git_bash and git_bash.is_file() else None
        jq_setup = 'jq() { command jq -b "$@"; }\n'
    if not bash or not shutil.which("jq"):
        pytest.skip("Bash and jq are required to execute the publication steps")

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/docker-publish.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["docker-push"]["steps"]
    publish = next(step["run"] for step in steps if step.get("id") == "publish")
    promote = next(
        step["run"]
        for step in steps
        if step["name"] == "Promote the attested image to the main tag"
    )
    (tmp_path / "scanned-image").mkdir()
    media_type = "application/vnd.oci.image.manifest.v1+json"
    platform = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": media_type,
            "config": {
                "mediaType": "application/vnd.oci.image.config.v1+json",
                "digest": IMAGE_ID,
            },
            "layers": [],
        }
    )
    platform_digest = "sha256:" + hashlib.sha256(platform.encode()).hexdigest()
    attestation = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": media_type,
            "subject": {"digest": platform_digest},
            "layers": [
                {
                    "mediaType": "application/vnd.in-toto+json",
                    "annotations": {"in-toto.io/predicate-type": predicate},
                }
                for predicate in (
                    "https://slsa.dev/provenance/v1",
                    "https://spdx.dev/Document",
                )
            ],
        }
    )
    attestation_digest = "sha256:" + hashlib.sha256(attestation.encode()).hexdigest()
    index = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [
                {
                    "mediaType": media_type,
                    "digest": platform_digest,
                    "platform": {"os": "linux", "architecture": "amd64"},
                },
                {
                    "mediaType": media_type,
                    "digest": attestation_digest,
                    "platform": {"os": "unknown", "architecture": "unknown"},
                    "annotations": {
                        "vnd.docker.reference.type": "attestation-manifest",
                        "vnd.docker.reference.digest": platform_digest,
                    },
                },
            ],
        }
    )
    expected_digest = "sha256:" + hashlib.sha256(index.encode()).hexdigest()
    scanned_id = DIGEST if failure == "index-digest" else expected_digest
    (tmp_path / "scanned-image/bioetl-image-id.txt").write_bytes(
        (scanned_id + "\n").encode()
    )
    (tmp_path / "index.json").write_text(index, encoding="utf-8")
    (tmp_path / "platform.json").write_text(platform, encoding="utf-8")
    (tmp_path / "attestation.json").write_text(attestation, encoding="utf-8")
    for key, value in {
        "SOURCE_SHA": SHA,
        "TESTED_SHA": SHA,
        "MAIN_SHA": SHA,
        "REPOSITORY": "owner/repo",
        "IMAGE_REF": f"bioetl:{SHA}",
        "IMAGE_BASE": "ghcr.io/owner/repo",
        "PLATFORM_DIGEST": platform_digest,
        "GITHUB_REF_NAME": "main",
        "GITHUB_OUTPUT": "github-output",
    }.items():
        monkeypatch.setenv(key, value)

    stubs = r"""
    gh() { printf '%s\n' "$MAIN_SHA"; }
    docker() {
        printf '%s\n' "$*" >> docker-calls
        case "$1 $2 ${3-}" in
            'buildx imagetools inspect')
                case "${5}" in
                    *@"$PLATFORM_DIGEST") cat platform.json ;;
                    *@*) cat attestation.json ;;
                    *) cat index.json ;;
                esac ;;
        esac
    }
    """
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-c", jq_setup + stubs + publish],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = tmp_path / "docker-calls"
    assert ":main" not in calls.read_text(encoding="utf-8")
    if failure == "index-digest":
        assert result.returncode == 1
        assert (
            "Published OCI index does not match the scanned image ID" in result.stdout
        )
        assert not (tmp_path / "github-output").exists()
        return

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == (
        f"digest={expected_digest}\n"
    )
    monkeypatch.setenv("EXPECTED_DIGEST", expected_digest)
    if failure == "stale-main":
        monkeypatch.setenv("MAIN_SHA", "d" * 40)
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-c", jq_setup + stubs + promote],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    log = calls.read_text(encoding="utf-8")
    if failure == "stale-main":
        assert "no longer main HEAD" in result.stdout
        assert "imagetools create" not in log
    else:
        assert (
            f"imagetools create --prefer-index=false --tag ghcr.io/owner/repo:main "
            f"ghcr.io/owner/repo@{expected_digest}"
        ) in log
