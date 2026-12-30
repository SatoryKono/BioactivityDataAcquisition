# Security Policy

## Threat Model

### Data Sources

BioETL integrates with the following public APIs:

- **ChEMBL** — Bioactivity data from scientific literature
- **PubChem** — Chemical compound information
- **UniProt** — Protein sequence and functional data
- **PubMed** — Scientific publication metadata

### Trust Boundaries

| Boundary           | Risk Level | Mitigation                            |
| ------------------ | ---------- | ------------------------------------- |
| API responses      | Medium     | Schema validation, input sanitization |
| User configuration | Low        | YAML schema validation                |
| Local filesystem   | Low        | Path traversal prevention             |

### Attack Vectors

| Vector                         | Description                            | Mitigation                                      |
| ------------------------------ | -------------------------------------- | ----------------------------------------------- |
| **API Injection**              | Malformed data in API responses        | Strict schema validation at adapter level       |
| **Data Poisoning**             | Corrupted or malicious records         | Multi-layer validation (Bronze → Silver → Gold) |
| **Secrets Exposure**           | Credentials in logs/code/VCR cassettes | Environment variables, sanitization hooks       |
| **Dependency Vulnerabilities** | CVEs in third-party packages           | pip-audit, OSV-Scanner, Dependency review, Dependabot |

## Secret Management

### Environment Variables

All secrets MUST follow the naming convention:

```
BIOETL_{PROVIDER}_{KEY}
```

Examples (names wired in `configs/providers/*.yaml` / `.env.example`):

- `BIOETL_UNIPROT_API_KEY`
- `BIOETL_OPENALEX_API_KEY`
- `BIOETL_PUBMED_API_KEY`
- `BIOETL_SEMANTICSCHOLAR_API_KEY`

### Security Requirements

| Requirement               | Status                                  |
| ------------------------- | --------------------------------------- |
| Never commit `.env` files | ✅ Enforced via `.gitignore`            |
| VCR cassettes sanitized   | ✅ `before_record` hooks remove secrets |
| No hardcoded credentials  | ✅ Checked by linting rules             |
| Secrets not in logs       | ✅ Structlog filtering configured       |

### Loading Secrets

```python
import os

# CORRECT: Load from environment
api_key = os.environ.get("BIOETL_UNIPROT_API_KEY")

# INCORRECT: Hardcoded value
api_key = "sk-EXAMPLE_DO_NOT_USE"  # NEVER do this
```

## Data Validation

### Multi-Layer Validation Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Bronze    │ ──► │   Silver    │ ──► │    Gold     │
│  (Raw API)  │     │  (Cleaned)  │     │ (Validated) │
└─────────────┘     └─────────────┘     └─────────────┘
      │                   │                   │
      ▼                   ▼                   ▼
 Schema checks      PyArrow schema      Pandera rules
 at adapters        enforcement         + business logic
```

### Validation Layers

| Layer        | Tool           | Validation Type                        |
| ------------ | -------------- | -------------------------------------- |
| **Adapters** | Custom schemas | Input format, required fields          |
| **Silver**   | PyArrow/Delta  | Schema enforcement, type coercion      |
| **Gold**     | Pandera        | Business rules, cross-field validation |

### Invalid Record Handling

- Records failing validation are sent to **Quarantine**
- Quarantine records include: original data, error details, timestamp
- Thresholds: >5% errors = warning, >20% errors = batch failure

## Dependencies

### Security Scanning

```bash
# Run dependency audit
pip-audit

# Check for known vulnerabilities
make security-check
```

### Automated Monitoring

- **Dependabot version updates**: `.github/dependabot.yml` (pip + github-actions + docker; weekly, grouped minor/patch for pip, grouped per ecosystem otherwise)
- **Dependabot alerts + security updates**: must be enabled in GitHub Settings → Code security and analysis → Dependency graph / Dependabot alerts / Dependabot security updates (separate from `dependabot.yml` version-update PRs)
- **Dependabot triage**: owner `@SatoryKono` (CODEOWNERS), weekly; SLA Critical ≤ 24h, High ≤ 72h (see `05-github-policy.md §5`). PRs must pass all checks; auto-merge forbidden.
- **Dependency review**: PR-time scan of lockfile/manifest diffs in `.github/workflows/pr-required.yml` / `fast-governance` blocks HIGH/CRITICAL vulnerabilities in the default `runtime` scope; `development` and `unknown` scopes do not block. Snapshot warnings do not fail the check, so success does not prove a complete dependency graph. `.github/workflows/dependency-review.yml` is dispatch-only but lacks the base and head refs required for a successful manual run.
- **detect-secrets**: Runs in CI (`.github/workflows/security.yml`) to prevent credential leaks
- **GitHub secret scanning**: enabled with push protection. Partner-pattern **validity checks are disabled** (GET 2026-11-06; standing exception #10310). Non-provider patterns stay **disabled** (noisy; #10264).
- **Gitleaks**: Runs in CI (`.github/workflows/security.yml`) with `.gitleaks.toml` (`--redact`; no secret values in job summaries/comments)
- **pip-audit**: Runs in CI (`.github/workflows/security.yml`) for dependency vulnerability scanning. `PYSEC-2026-3721` / `CVE-2026-3219` is remediated at `pip==26.2.1`; do not restore `--ignore-vuln` for that advisory. The residual Mermaid/Grafana qualification exception is timeboxed to **2027-01-05** (#9853/#9859/#13605/#14441); it is not a Scorecard dismissal or scanner allowlist.
- **OSV-Scanner**: Primary lockfile scanner in CI (`.github/workflows/security.yml`) against eight Python and npm lockfiles; job fails on HIGH/CRITICAL (and unknown severity), not Medium/Low. Do **not** add `osv-scanner.toml`. Mermaid and Grafana qualification status: `05-github-policy.md` §2.3.2, re-triage #9859 and #13605. `picomatch` `GHSA-fc5q-39xc-vjpf` is remediated by local backport `4.0.8-bioetl.17` (`.github/tooling/picomatch-backport`, #13180/#13181) — **no** OSV-gate allowlist. `ws` `GHSA-37g9-w4hg-h9qr`, `minimatch` `GHSA-cf2h-pxjq-68xw`, and `websocket-driver` `GHSA-9g4r-f5gq-qjrr` / `GHSA-c4gv-fww2-jp3r` / `GHSA-v36f-rjg3-3v46` are remediated via npm `overrides`. The Grafana plugin locks pin `ws@8.23.1`, `minimatch@11.0.25`, and `websocket-driver@0.8.3`. The setup-mermaid lock also pins `ws@8.23.1`. For `GHSA-p9q2-3w37-w9wr` and `GHSA-xmcr-vgrj-vxj8`, check nested matcher copies and `ua-parser-js@1.0.42` in both plugin locks and the matcher alias in the build adapter. No OSV-gate allowlist applies. Scorecard Vulnerabilities (**#1294**) stays open.
- **Bandit**: Python anti-pattern scan in `.github/workflows/security.yml`
- **CodeQL**: excluded from required checks by owner decision (#11929). The pull-request coordinator runs in GitHub Actions. The retained CodeQL workflow does not prove active scanning. Optional analysis remains a separate decision. <!-- policy-anchor:deployment-provider --> `deployment.provider` is `github_actions`. <!-- policy-anchor:ruleset-enforcement-mode --> Ruleset `13643213` is `enforcement: active` (GET 2026-11-06); rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0). <!-- policy-anchor:stored-ruleset-contexts --> The active rule requires `pr-gate-complete` (GET 2026-11-06); the rule binds this context to GitHub Actions App 15368 (integration_id=15368). <!-- policy-anchor:target-gha-context --> Target `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02. <!-- policy-anchor:enforcement-verified-date --> Catalog `enforcement_verified_date` `2026-10-09` is not proof of active merge protection. <!-- policy-anchor:merge-block --> A successful `pr-gate-complete` does not by itself block merge; the active server rule requires it. An offline catalog match does not confirm live server rulesets. Positive/negative merge acceptance was not run in this audit. Retained configuration: advanced setup only (`.github/workflows/codeql.yml`, Python, `build-mode: none`). GitHub default setup stays `not-configured`; do not enable both and do not add `c-cpp` / `build-mode: autobuild`. Python SAST uploads to Code scanning. Alert triage: BioETL Team, weekly Monday with Scorecard.
- **OpenSSF Scorecard**: Weekly non-blocking baseline (`.github/workflows/scorecard.yml`)
- **Syft SBOM**: SPDX artifact on GitHub Release (`release.yml`) and GHCR push (`docker.yml`)
- **zizmor**: High-confidence GitHub Actions YAML audit on workflow/action changes (`.github/workflows/zizmor.yml`)
- **Trivy**: Container image scanning in `.github/workflows/docker.yml` (SHA-pinned)
- **Update policy**: Critical ≤ 24h, High ≤ 72h, Medium next sprint (see `05-github-policy.md §5`)
- **OpenSSF Scorecard**: Weekly non-blocking baseline (`.github/workflows/scorecard.yml`)
- **Syft SBOM**: SPDX artifact on GitHub Release (`release.yml`) and GHCR push (`docker.yml`)
- **zizmor**: High-confidence GitHub Actions YAML audit on workflow/action changes (`.github/workflows/zizmor.yml`)
- **Trivy**: Container image scanning in `.github/workflows/docker.yml` (SHA-pinned)
- **Update policy**: Critical ≤ 24h, High ≤ 72h, Medium next sprint (see `05-github-policy.md §5`)

### Dependency Versioning Policy

BioETL uses the canonical mixed dependency strategy:

- compatibility ranges live in `pyproject.toml`
- reproducibility is enforced through committed `uv.lock`
- exact `==` pins are reserved for justified exceptions, not the default policy

## Reporting Vulnerabilities

### Private Reporting Channel

- Use GitHub Security Advisories private reporting for this repository:
  `https://github.com/SatoryKono/BioactivityDataAcquisition/security/advisories/new`
- Initial acknowledgment target: 72 hours

### Disclosure Process

1. **Report** — Submit a private vulnerability report through GitHub Security Advisories
1. **Acknowledgment** — We respond within 72 hours
1. **Investigation** — We assess severity and impact
1. **Fix** — Patch developed and tested
1. **Disclosure** — Coordinated public disclosure after fix

### What to Include

- Description of the vulnerability
- Steps to reproduce
- Potential impact assessment
- Suggested fix (if any)

### Scope

| In Scope               | Out of Scope                   |
| ---------------------- | ------------------------------ |
| BioETL codebase        | Third-party API security       |
| Configuration handling | Infrastructure not owned by us |
| Data validation logic  | Social engineering attacks     |
| Secret management      | Physical security              |

## Security Best Practices for Contributors

### Code Review Checklist

- [ ] No hardcoded secrets or credentials
- [ ] Input validation for external data
- [ ] Proper error handling (no stack traces in production)
- [ ] VCR cassettes sanitized before commit
- [ ] Dependencies from trusted sources only

### Forbidden Patterns

```python
# ❌ Hardcoded secrets
API_KEY = "sk-secret-key-here"

# ❌ Unsanitized input in queries
query = f"SELECT * FROM {user_input}"

# ❌ Secrets in logs
logger.info(f"Using API key: {api_key}")

# ❌ Disabled SSL verification
httpx.get(url, verify=False)
```

### Recommended Patterns

```python
# ✅ Environment variables
api_key = os.environ["BIOETL_UNIPROT_API_KEY"]

# ✅ Parameterized queries
query = "SELECT * FROM compounds WHERE id = ?"

# ✅ Masked logging
logger.info("API key configured", has_key=bool(api_key))

# ✅ SSL verification enabled (default)
httpx.get(url)  # verify=True by default
```

______________________________________________________________________

*Last updated: 2026-09-10*
