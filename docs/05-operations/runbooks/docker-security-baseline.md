______________________________________________________________________

Version: 1.0.0
Status: active
Class: internal-published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only optional Docker adjunct (ADR-010).
  Last verified: '2026-09-05'

______________________________________________________________________

# Docker security baseline

## Trigger

Use this runbook to reproduce the current RF-001/RF-002 image baseline for
`Dockerfile.bioetl`, or when a security/CI claim needs the bounded
Trivy/SBOM evidence artifact from `docker.yml`.

## Impact

- Priority: P2.
- Missing or unreproducible baseline evidence blocks RF-001/RF-002 closure
  claims and supply-chain review.
- Generated files stay under `reports/security/`, are ignored by Git, and are
  attached by `docker.yml` as the bounded
  `bioetl-security-baseline-<sha>` workflow artifact.

## Preconditions

- Runtime profile: Local-Only optional Docker adjunct (ADR-010).
- Clean checkout of the exact commit being measured (`git status --short`
  empty for Dockerfile/image inputs).
- Docker daemon available; do not substitute mutable tags or unpinned package
  versions when collecting closure evidence.
- Do not create, edit, rename, move, or delete any `.env` file.

## Procedure

### Identity

Run from a clean checkout of the exact commit being measured:

```powershell
$baselineSha = git rev-parse HEAD
git status --short
docker build --pull --no-cache --target builder `
  -f Dockerfile.bioetl -t "bioetl-builder:$baselineSha" .
docker build --pull --no-cache `
  -f Dockerfile.bioetl -t "bioetl:$baselineSha" .
docker image inspect "bioetl:$baselineSha" --format '{{.Id}} {{json .RepoDigests}}'
```

The Dockerfile pins one immutable Wolfi base digest for its builder and runtime
root stages. Direct Wolfi packages pin Python `3.13.18_git20261030-r0`, zlib
`1.3.2.1_rc20260921-r2` and `uv 0.11.26-r0`;
the final scratch stage copies the audited runtime root and locked environment.

The public package CDN currently returns HTTP 403 from the local build network.
Both stages use the official Wolfi storage origin,
`https://storage.googleapis.com/wolfi-production-registry-destination/os`,
documented in `https://github.com/wolfi-dev/os/blob/main/REPRODUCIBILITY.md`.
This retains the vendor's signed APK index and packages: TLS and signature
verification remain enabled. No third-party mirror or unpinned package fallback
is used. The zlib pin is newer than the base image's installed package, avoiding
a forced downgrade during assembly. Recheck package availability for both target
architectures before refreshing pins; an index entry alone is not a successful
clean build or vulnerability scan.

### Runtime versions

```powershell
docker run --rm --entrypoint python "bioetl:$baselineSha" --version
docker run --rm --entrypoint python "bioetl:$baselineSha" -c `
  'import importlib.util; print("pip=" + ("absent" if importlib.util.find_spec("pip") is None else "present"))'
docker run --rm --entrypoint uv "bioetl-builder:$baselineSha" `
  pip freeze --python /app/.venv/bin/python
```

The CI artifact additionally records the final image ID, source SHA, Wolfi base
and direct package identities, runtime Python version, runtime `pip` presence,
installed packages, Trivy version/DB metadata, and the GitHub Trivy alert
snapshot used to populate `alert_number` where an existing alert identity is
available. The current least-privilege runtime image has no `pip` module;
package inventory is read through `importlib.metadata` instead. The runtime is
shell-less, has no package manager, and runs as the `bioetl` non-root account
`999:999`; Compose therefore invokes `bioetl` directly instead of using
`/bin/sh -c`. Its private `/tmp` is owned by the runtime account with mode
`0700`, preventing cross-user writes while preserving Python temporary-file
support.

### Local Compose attestations

The default `bioetl` build records SLSA provenance v1 and attaches an SPDX
SBOM. Use a Compose plugin that supports the `provenance` and `sbom` build
keys, a BuildKit builder that supports SLSA v1, and a containerd image store.
The classic image store cannot retain attestation manifests. Max-mode
provenance records build argument values. Supply credentials through BuildKit
secret mounts if a build needs them.

Use Docker Scout 1.30.0 or a compatible version that reads both attestations
from the local image store. Scout 1.28.0 reported missing attestations for an
image whose saved OCI index contained both statements. Record the Scout
version and check the statements in the OCI archive if they are reported
missing.

For a new candidate, run the following commands from the same clean source
tree as the baseline. The project name gives the candidate a separate tag.

```powershell
$baselineSha = git rev-parse HEAD
$project = "bioetl-scout-$($baselineSha.Substring(0, 12))"
$candidate = "${project}-bioetl"
docker compose -p $project -f docker-compose.yml config --quiet
docker compose -p $project -f docker-compose.yml build --pull --no-cache bioetl
```

For an existing Compose image, set `$candidate = 'bioetl-main-bioetl'` and
run the verification directly. Select a verified standalone Scout executable
by setting `$scoutExe` to its absolute path and `$scoutArgs` to `@()`. Record the
version of the executable used for the check.

```powershell
$scoutExe = 'docker'
$scoutArgs = @('scout')
$index = docker image inspect $candidate --format '{{.Id}}'
if ($LASTEXITCODE -ne 0 -or $index -cnotmatch '^sha256:[0-9a-f]{64}$') {
    throw 'Cannot resolve the local image digest'
}
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssffffZ')
$evidence = Join-Path 'reports/security/docker-scout' "$($index.Substring(7, 12))/$stamp"
New-Item -ItemType Directory -Path $evidence -ErrorAction Stop | Out-Null
$index | Set-Content -LiteralPath (Join-Path $evidence 'image-index-digest.txt')
& $scoutExe @scoutArgs version 2>&1 | Tee-Object -FilePath (Join-Path $evidence 'scout-version.txt')
if ($LASTEXITCODE -ne 0) { throw 'Cannot read the Docker Scout version' }
$policyJson = Join-Path $evidence 'scout-policy.json'
$policyText = Join-Path $evidence 'scout-policy.txt'
& $scoutExe @scoutArgs policy --result-file $policyJson "local://$candidate" 2>&1 |
    Tee-Object -FilePath $policyText
if ($LASTEXITCODE -ne 0) { throw 'Docker Scout policy evaluation failed' }

$verifiedIndex = docker image inspect $candidate --format '{{.Id}}'
if ($LASTEXITCODE -ne 0 -or $verifiedIndex -cne $index) {
    throw 'The local image tag moved during the Scout check'
}
$policy = Get-Content -LiteralPath $policyJson -Raw | ConvertFrom-Json
$attestations = $policy.'supply-chain-attestations'
if ($attestations.pass -ne $true -or @($attestations.violations | Where-Object { $_ -ne $null }).Count -gt 0) {
    throw 'The supply-chain attestation policy did not pass without deviations'
}
```

Use the full result and require a passing `supply-chain-attestations` entry
with zero deviations. The full output also records the copyleft policy and
whether Scout read the SBOM and provenance from attestations. Inspect the
attached statements for predicates `https://slsa.dev/provenance/v1` and
`https://spdx.dev/Document` and confirm that each subject matches the image
manifest for the recorded platform. Save the source SHA from the build record,
the OCI index digest, the platform manifest digest, and the tool output together.

For a development build on a host that uses the classic image store, pass a
Compose override on standard input:

```powershell
@'
services:
  bioetl:
    build:
      provenance: false
      sbom: false
'@ | docker compose -p $project -f docker-compose.yml -f - build bioetl
```

Use an attested build for supply-chain acceptance.

### Package license review

Keep the complete, unmodified Docker Scout policy output for the candidate
digest. Record the package-specific distribution review alongside it in the
gitignored security evidence directory. Record the source SHA, manifest digest,
platform, scan date, and the SBOM checksum.

When comparing Scout versions, count unique PURL and license pairs and record
whether Scout read the attached SBOM or generated a package inventory. Keep
the reviewed file paths and source materials bound to the exact image digest.
Independently verify package versions when comparing a local Compose image
with a published GHCR image.

1. Group duplicate records by exact PURL and keep the original SPDX rows.
   Compare both APK inventories with the merged image filesystem, including
   symlinks, libraries, documentation, and configuration files. For wheels,
   inspect the installed `.dist-info/RECORD`, license files, and native modules.
1. Verify declared licenses against the files shipped and the matching source.
   For Wolfi, record the APK origin and packaging commit from the installed
   database. Use the packaged SBOM to verify the exact recipe and upstream
   revision and check whether the downstream patches are available. Record
   the evidence and decision per package. Keep the package metadata needed
   by Trivy when changing image contents.
1. For distribution, verify the applicable license texts, notices, matching
   source access or other required materials for each retained component.
   Record unresolved terms, missing materials, and any owner decision. The
   unmodified Scout result remains the reported result for its default policy.
1. If the shipped files change, collect a new SBOM and rerun Scout and the
   canonical Trivy gate for the new digest. Check native imports and the related
   runtime behavior when changing libraries or trust stores.

### Trivy reproduction

The pinned workflow action installs Trivy `v0.70.0`. A local installation of
that exact version can reproduce both evidence formats:

```powershell
New-Item -ItemType Directory -Force reports/security | Out-Null
trivy image --severity CRITICAL,HIGH,MEDIUM,UNKNOWN --format json `
  --output reports/security/trivy-results.json "bioetl:$baselineSha"
trivy image --severity CRITICAL,HIGH,MEDIUM,UNKNOWN --format sarif `
  --output reports/security/trivy-results.sarif "bioetl:$baselineSha"
trivy image --severity CRITICAL,HIGH,MEDIUM --exit-code 1 `
  "bioetl:$baselineSha"
```

The first two commands are evidence collection and do not hide findings. The
last command is the enforcement boundary and must remain blocking. RF-002 moved
the supported Python 3.13 runtime to the pinned Wolfi/scratch image without
changing the governed data-stack versions; the expected strict-gate result is
zero findings and exit code `0`.

The `docker-build` job loads the named BuildKit OCI archive with the containerd
image store and checks that the loaded image ID equals the BuildKit index
digest. Trivy and the standalone SPDX artifact use that local image reference.
On `main`, the workflow compresses the original OCI archive after the blocking
gate. That archive carries the scanned `linux/amd64` manifest and the BuildKit
SLSA v1 and SPDX attestation manifests.

The publish job loads the same archive and verifies the image ID before
pushing the source SHA tag. It hashes the published OCI index and attestation
manifests and checks that the SLSA and SPDX predicate descriptors refer to the
single `linux/amd64` image manifest. GitHub build provenance is attached to the
verified index digest before promotion of the `main` tag.

### Output contract

The workflow artifact contains:

- `trivy-results.sarif` and `trivy-results.json`;
- `trivy-base-results.json` for the exact pinned distro base digest;
- `reports/security/bioetl.spdx.json`;
- `trivy-alerts.csv` with
  `alert_number,CVE,package,installed,fixed,layer,status`;
- Trivy/GitHub metadata and runtime provenance files.
- `baseline.sha256`, covering every required baseline file.

These files are CI outputs, not tracked repository evidence. Closure claims
must cite the workflow URL, source SHA, image ID/digest, and artifact name.

## Verification

- Local `docker image inspect` for `bioetl:<sha>` returns an image ID.
- Strict Trivy gate (`--exit-code 1` on CRITICAL,HIGH,MEDIUM) exits `0`.
- Closure notes cite workflow URL, source SHA, image ID/digest, and artifact
  name `bioetl-security-baseline-<sha>`.
- On the `main` publish path, the BuildKit index digest, the image ID used
  for the scan, the image ID loaded by the publish job, and the published OCI
  index digest match. Both BuildKit predicate descriptors are attached to the
  `linux/amd64` manifest.

## Rollback/Recovery

Stop promotion if the registry index digest differs from the scanned image ID
or an expected predicate descriptor is absent from the `linux/amd64` manifest's
attestations. Discard local `bioetl:<sha>` / `bioetl-builder:<sha>` tags from a
failed measurement and rebuild from the same commit with pins intact.

## Post-incident

Record the source SHA, image ID/digest, Trivy version, artifact name, workflow
URL, and operator. File follow-up only against the measured commit; do not
treat `reports/security/` outputs as tracked evidence.

## Compliance

Docker remains optional under ADR-010. This runbook documents command names and
artifact filenames only; it MUST NOT record secret values, `.env` contents, or
registry credentials. Generated evidence stays in gitignored `reports/security/`.

## Historical CircleCI protected publication preparation

CircleCI is retired. The following describes the former preparation and is not
an instruction to configure credentials, approvals, or publication. GitHub
Actions `main-ghcr-publish.yml` calls `docker-publish.yml` after the qualifying
Main Integrity run; inspect those workflows and their run evidence for the
current publication path. Parity with this historical design is not established.

The `docker-publish` lane is opt-in and restricted to `main`. Its security job
uses `bioetl-github-read-only`, persists the exact scanned image and its complete
checksum manifest, then stops at `docker-publish-approval`. The publication job
requires that approval and a separate `bioetl-ghcr-publish` context. This lane is
prepared for migration acceptance; production publication is not yet verified.

Configure the publication context with project restriction
`9f037fd7-4fd9-41af-9916-33ca1e56cf7b` and an expression restriction requiring
`pipeline.git.branch == "main"` and the canonical configuration source. Keep
fork secret access disabled. The context needs `GHCR_USER` and a dedicated
`GHCR_TOKEN` with package write permission for
`ghcr.io/satorykono/bioactivitydataacquisition`. Enter credentials through the
CircleCI secret UI; never place them in a repository file, command argument,
issue or chat. The read-only GitHub context must remain read-only.

Before registry writes, the publication script verifies the current main SHA,
complete manifest, image/scan identity, canonical blocking findings and the
server-side approval plus successful producer job in the same workflow. It
rejects an existing SHA tag that points to another image. Publication reuses the
scanned archive without rebuilding. Cosign obtains a short-lived CircleCI OIDC
token with audience `sigstore`; the token is never printed or persisted.

Promotion of `main` follows verification of both SLSA provenance and SPDX SBOM
attestations against the pinned CircleCI issuer and pipeline-definition identity.
The script verifies the signed predicates and subject digest, then checks current
main again. A serial group prevents concurrent promotions. Retain
`approval.json`, `publication.json`, both attestation verification files and the
security baseline as evidence. No successful local dry-run substitutes for this
protected remote acceptance. SARIF upload and release promotion remain separate
migration requirements.
