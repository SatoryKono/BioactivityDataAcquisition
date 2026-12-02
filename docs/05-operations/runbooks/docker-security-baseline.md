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

The SBOM is generated in the same `docker-build` job from the same local image
reference as the Trivy scan. On `main`, that exact image is exported after the
blocking gate, transferred as an OCI archive, and loaded without rebuilding.
The publish job checks the loaded image ID against the scan result. Before
attestation and promotion of the main tag, it compares that ID with the
published OCI manifest digest (containerd store) or the config digest
(legacy Docker store).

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
- On the `main` publish path, the loaded image ID matches the scanned image ID.
  The registry manifest or config digest matches that same scanned ID.

## Rollback/Recovery

Stop promotion if neither the registry manifest nor its config digest matches
the scanned local image ID. Discard local `bioetl:<sha>` / `bioetl-builder:<sha>`
tags from a failed measurement and rebuild from the same commit. Do not unpin
the Wolfi base digest or direct package versions to force a green scan.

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
