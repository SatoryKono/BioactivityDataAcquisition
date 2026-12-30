______________________________________________________________________

Version: 1.2.21
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-12-10'

______________________________________________________________________

# GitHub Interaction Policy

*Synced with RULES.md and ADR-047 | Last updated: 2026-11-16*

______________________________________________________________________

## Overview

This document defines how the BioETL project interacts with GitHub:
CI/CD pipelines, branch protection, code review, dependency management,
security scanning, release process, and issue/PR workflows.

______________________________________________________________________

## 1. Branch Strategy

| Branch           | Purpose                         | Protection                                             |
| ---------------- | ------------------------------- | ------------------------------------------------------ |
| `main` | Production-ready code | Ruleset `13643213` active; PR, resolved review threads and up-to-date GitHub Actions checks `pr-gate-complete` and `bioetl/no-partial-tree` are required (2026-12-10 readback). The 2026-10-16 disabled ruleset snapshot is historical; see §3. |
| `develop`        | Integration branch (optional)   | Commit lint enforced                                   |
| Feature branches | `feat/*`, `fix/*`, `refactor/*` | None                                                   |

### Branch Naming Convention

```
<type>/<short-description>
```

**Types:** `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `ci`

**Examples:**

- `feat/pubchem_compound-pipeline`
- `fix/chembl-rate-limit-429`
- `refactor/storage-clear-contract`

Automation-owned branches MAY use a provider prefix already established by
the integration (`dependabot/`, `renovate/`, `devin/`, `bolt/`, `copilot/`, `codex/`). Human-created
branches MUST use one of the project types above and a lowercase kebab-case
description. Opaque names (`a1`, `tmp`, `temp-branch`, numeric-only names such as
`12323`), date-only names, and persistent `backup/*` branches are non-compliant.
Dated snapshots such as `master20260910`, `master20260910-*`, and
`codex/fix-main-*` are recovery points, not working branches: inventory them as
`tag` or `review`, and do not rebase them into `main`. Bare `jules-*` names are
non-compliant; use an approved automation prefix or a project type.

### Branch Lifecycle

| State | Required action | Retention |
| --- | --- | --- |
| Active PR or active worktree | Keep; never delete automatically | Until merged, closed, or explicitly abandoned |
| Merged branch | Delete after the merge commit is reachable from `main` | Within 7 days |
| Closed/unmerged branch | Owner review before deletion | Review after 30 days without activity |
| Release or durable recovery point | Create an annotated tag; do not retain a backup branch | Tags follow release retention |

Before deleting a local or remote branch, the operator MUST verify all of:

1. it is not `main`, a protected branch, an active PR head, or checked out by
   any worktree;
1. its tip and merge status were refreshed from GitHub rather than taken from
   a historical cleanup list;
1. unmerged branches have an explicit owner decision (`keep`, `tag`, or
   `delete`);
1. the cleanup command is reviewed in dry-run form before apply. A dry-run
   `delete` proposal is an owner decision, not an applied deletion. Active PR
   heads stay `keep`. Dated `masterYYYYMMDD` snapshots that are not protected
   prefixes are proposed as `tag`, not deleted by age or branch count.

Branch-count ceilings MUST NOT be enforced by failing unrelated pull requests.
CI may reject the current PR head when its name violates this policy. Scheduled
branch inventory is report-only; deletion remains an explicit maintainer
operation. Cleanup tooling MUST default to dry-run and MUST NOT infer deletion
solely from age or a global branch-count target.

Compliant examples: `fix/vcr-lfs-preflight`, `ci/branch-name-policy`,
`docs/branch-lifecycle`. Non-compliant examples: `master_20260801`,
`backup-before-merge`, `12345`, `temp-fix`.

______________________________________________________________________

## 2. CI/CD Workflows

BioETL uses **63 GitHub Actions workflows** (including reusable helper workflows).
That number is the tracked `.github/workflows/*.yml` inventory, not GitHub's
`GET /actions/workflows` `total_count` (live GET `2026-09-17`: **79** objects =
50 tracked files + hosted `dynamic/**` workflows + GitHub-only orphan/residual
IDs, snapshotted before `no-partial-tree-commits.yml` landed). For the
file-level inventory and the 52-vs-79 breakdown, see
[GitHub Actions Workflows](../../04-reference/github-actions-workflows.md).
Temporary and Codex diagnostic workflows MUST NOT remain `active` after merge;
GitHub-only orphan objects are disabled, not treated as canonical PR gates.

### 2.1 Core Quality Workflows

These workflows form the core quality surface, but their `pull_request`
filters differ. Section 3 distinguishes checks that materialize on every PR
from checks that run only for matching paths.

| Workflow                        | File                | Key Jobs                                                                                                                              | What It Checks                                                                                                                                                                                                                                      |
| ------------------------------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Lint and Architecture Gates** | `import-linter.yml` | `lint`, `c901-governance`, `arch-tests`, `checks-complete`                                                                            | Ruff lint+format, changed-file formatting enforcement, C901 baseline governance, architecture tests, import-linter, dependency boundary checks                                                                                                      |
| **Tests**                       | `tests.yml`         | `smoke-check`, `governance-preflight`, `config-schema-preflight`, `test-fast`, `test-matrix`, `coverage-verify`, `duration-telemetry` | VCR cassettes, config validation, governance preflight, smoke tests, **3.12** fail-fast `test-fast` vs full test matrix (Python 3.13, 6 groups). The matrix is job `test-matrix` in workflow `Tests`; scoped pytest/Hypothesis cache fingerprints, independent 85% line and branch gates over combined shards, slow-test telemetry artifact. Not a leaf required check: the `tests` gate is path-scoped, so docs-only changes do not run it; the nightly coordinator runs the full matrix and `pr-gate-complete` remains the PR aggregator. |
| **Type Checking (Strict)**      | `type-checking.yml` | `type-check`                                                                                                                          | mypy strict, NewType/Protocol verification, `Any` usage analysis                                                                                                                                                                                    |
| **Commit Lint**                 | `commit-lint.yml`   | `commit-lint`                                                                                                                         | Conventional Commits format enforcement                                                                                                                                                                                                             |

### 2.2 Architecture & Schema Enforcement

| Workflow                     | File                         | Key Jobs                                                                               | What It Checks                                                                                |
| ---------------------------- | ---------------------------- | -------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| **Architecture Metrics**     | `architecture.yml`           | `architecture-fast-baseline`, `architecture-heavy-nightly`                             | Manual fast architecture gate and scheduled/on-demand heavy architecture + coverage profile   |
| **Schema Governance**        | `schema-governance.yml`      | `generated-artifacts`, `contracts-export`, `schema-parity`, `schema-governance-status` | Generated schema artifacts up-to-date, contract imports, Domain-Silver-Gold parity            |
| **Port Contract Tests**      | `port-contracts.yml`         | `port-contracts`, `hypothesis-contracts`, `contracts-status`                           | Port contract compliance, property-based testing (Hypothesis)                                 |
| **Duplication & Complexity** | `duplication-complexity.yml` | `duplication-complexity`, `constructor-args-check`, `executor-complexity`              | Radon CC, xenon grade limits (B max, A for domain), jscpd duplication, constructor arg counts |

### 2.3 Security

| Workflow               | File                     | Key Jobs                                                                | What It Checks                                                                                          |
| ---------------------- | ------------------------ | ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| **Security Scans**     | `security.yml`           | `detect-secrets`, `pip-audit`, `bandit`, `gitleaks`, `osv-scanner`      | Credential leak prevention, lockfile CVE scanning, Bandit, Gitleaks                                     |
| **Dependency review**  | `pr-required.yml`        | `fast-governance`                                                       | PR-time HIGH/CRITICAL vulnerable dependency block in `runtime` scope on lockfile/manifest changes; `dependency-review.yml` is dispatch-only and lacks required base/head refs |
| **CodeQL**             | `codeql.yml`             | `analyze`                                                               | Python and Actions SAST uploaded to GitHub code scanning                                                            |
| **OpenSSF Scorecard**  | `scorecard.yml`          | `analysis`                                                              | Weekly non-blocking supply-chain scorecard baseline (SARIF to Security tab)                             |
| **zizmor**             | `zizmor.yml`             | `zizmor`                                                                | High-confidence GitHub Actions YAML audit on workflow/action changes                                    |
| **Docker Build**       | `docker.yml`, `docker-publish.yml` | `docker-lint`, `docker-compose-validate`, `docker-build`, `docker-complete`, `docker-publish-gate`, `docker-push` | Hadolint, compose syntax, full Trivy evidence (CRITICAL+HIGH+MEDIUM+UNKNOWN), blocking CRITICAL+HIGH+MEDIUM gate, complete PR SBOM/baseline artifact. Validation checks out `github.sha` only. Main Integrity ends at `docker-complete`. `main-ghcr-publish.yml` calls `docker-publish.yml`, which has no checkout, and promotes the exact scanned image through Environment `ghcr-publish` (tested SHA and ref name only, no `:latest`). A stale SHA does not request the environment. The same gate also skips the request while another `main-ghcr-publish.yml` run is `waiting` or `pending` |

### 2.3.1 CodeQL ownership and alert triage

CodeQL is excluded from required checks by owner decision (#11929). Its legacy
**advanced CodeQL setup** is retained in `.github/workflows/codeql.yml` until
workflow retirement (#11930). The retained workflow file does not prove active
CodeQL scanning. Optional external analysis is a separate decision.
GitHub code-scanning **default setup MUST remain `not-configured`**. Do not
enable default setup in parallel: that would duplicate Python scans and split
alert ownership.

| Item | Contract |
| --- | --- |
| Configuration owner | Advanced workflow `.github/workflows/codeql.yml` |
| Languages | Python, Actions (`build-mode: none`) |
| Token permissions | Workflow `contents: read`; job `security-events: write` for SARIF upload |
| Cadence | Monday Nightly via `workflow_call`, plus manual `workflow_dispatch` on the selected ref |
| Freshness | Daily Nightly check fails if the latest CodeQL analysis on `main` is missing or more than seven days old |
| Alert triage owner | BioETL Team (security lane); CODEOWNERS fallback `@SatoryKono` |
| Alert triage cadence | Weekly on Monday, together with OpenSSF Scorecard |
| Duplicate scans | Forbidden. Default setup stays off. |

Do not merge GitHub's CodeQL starter matrix with `c-cpp` / `build-mode: autobuild`.
BioETL has no C/C++ sources; the root `Makefile` is Python DX, not a C++ build.
`cpp/tools/autobuild.sh` exit 1 is expected for that template and is not a product
defect.

GitHub may still list `dynamic/github-code-scanning/codeql` as an Actions
workflow. The Actions API cannot disable that hosted workflow (HTTP 422). Keep
default setup `not-configured` and keep advanced Python and Actions CodeQL as the only
analysis. Do not enable default setup to clear the ghost workflow: that
duplicates Python scans.

Actionable CodeQL alerts get a follow-up issue the same triage week. Alerts are
closed only with SARIF/workflow proof, not by silent dismiss.

### 2.3.2 Residual OSV after RF-009 (#9853)

After supply-chain pin closeout (#9801) the BioETL **runtime image** (Wolfi/scratch)
stays Trivy-clean. OpenSSF Scorecard **Vulnerabilities** (check **#1294**) still
reports residual OSV/GHSA on **non-runtime** surfaces. That Scorecard check
**MUST remain open** until the packages are upgraded or this exception expires.
Do **not** add `osv-scanner.toml`, do **not** disable the Scorecard Vulnerabilities
check, and do **not** dismiss #1294 as a false green.

| ID | Package | Surface | Current status | Exposure |
| --- | --- | --- | --- | --- |
| GHSA-jmr9-qjv8-65gv | `extract-zip` | `.github/actions/setup-mermaid` via mermaid-cli 10.6.1 / puppeteer | Vendored 2.0.2 symlink-target patch (`vendor/extract-zip`); no upstream 2.x release | CI diagram render only |
| GHSA-5p4m-2wfm-xmqj | `js-yaml` | mermaid-cli lockfile | Pinned **4.3.2** (patched; `< 4.3.1` was affected) | CI diagrams |
| GHSA-2p49 / GHSA-xpqw | `svgo` | mermaid lockfile | Override **3.3.5** | CI diagrams |
| GHSA-42h4-gpjh-8xhf | `domutils` | Mermaid lockfile via SVGO CSS selectors | Override **4.1.0** with `css-select` **7.0.0** (patched dependency chain); retain SVGO **3.3.5** | CI diagrams |
| GHSA-8cj5 / pq67 / vj76 | `tar-fs` | mermaid puppeteer | Override **2.1.5** | CI diagrams |
| GHSA-3h5v / 58qx / 96hv / 37g9 | `ws` | Mermaid Puppeteer and Grafana plugins | Override **8.23.1** | CI diagrams and optional monitoring |
| GHSA-9g4r / c4gv / v36f | `websocket-driver` | Grafana plugin lockfiles | Override **0.8.3** | Optional monitoring |
| PYSEC-2026-3721 / CVE-2026-3219 | `pip==26.2.1` | `uv.lock` | Remediated 2026-08-31; `pip-audit --strict` is clean without `--ignore-vuln` | CI/dev extra; not runtime image |
| GHSA-2v37, 337j, wrjc, jjmj, 5c6j, qj8w, w5hq | Grafana npm | `grafana/plugins/*` | Plugin locks use Router 7.18.7 bridge, uuid 11.1.1 in scenes, nested glob 14.0.6 and cross-spawn 7.1.2; host acceptance remains unqualified | Optional monitoring (ADR-010); not BioETL runtime |
| GHSA-fc5q-39xc-vjpf | `picomatch` | `grafana/plugins/*`, `.github/tooling/jscpd` | Remediated via local backport `4.0.8-bioetl.17` (`.github/tooling/picomatch-backport`: #194 + fail-closed ASCII-word repeated-extglob + compile-time nest bound + outer quantifier guard); **no** OSV-gate allowlist (#13180/#13181) | CI tooling / optional monitoring; not BioETL runtime |

Expiry (mermaid/Grafana/#9853 family): **2027-01-05**. Owner: BioETL Team.
On 2026-12-16, #14441 renewed the existing scope after the 2026-12-15
deadline. Lockfile and vendored patch checks cover CI diagram tooling and
optional Grafana plugins only. Reassess both surfaces before expiry.
The bounded #13605 extension replaces the 2026-11-30 deadline: npm registry
`extract-zip` latest is 2.0.1, while the local 2.0.2 carries a symlink patch;
Mermaid CLI 10.6.1 remains pinned for golden diagrams. A full Mermaid migration
and Grafana bridge host acceptance have not yet been qualified. This is not a
scanner allowlist or proof of a clean OSV gate. Re-triage and qualify the
migration before expiry. Accepted on #9853 (closed); re-triage: #9859.
CI fail-closed gate:
`tests/architecture/test_residual_osv_9853.py::test_residual_osv_exception_has_not_expired`.
Upgrade mermaid-cli (keep diagram golden pins) and/or Grafana plugin majors, or
renew the exception with a new dated issue. Scorecard Vulnerabilities **#1294**
stays undismissed.

`picomatch` (#13180/#13181) is **not** an OSV-gate residual: consumers install
`.github/tooling/picomatch-backport/picomatch-4.0.8-bioetl.17.tgz` through npm
`overrides` so lockfiles leave the vulnerable `<=4.0.7` range. Gate stays
fail-closed for any remaining HIGH/CRITICAL. Do **not** add `osv-scanner.toml`
and do **not** grow tech-debt exemptions.

`ws` `GHSA-37g9-w4hg-h9qr`, `minimatch` `GHSA-cf2h-pxjq-68xw`, and
`websocket-driver` `GHSA-9g4r-f5gq-qjrr` / `GHSA-c4gv-fww2-jp3r` /
`GHSA-v36f-rjg3-3v46` (published 2026-12-01) are likewise remediated without an
OSV-gate allowlist. The Grafana plugin locks pin `ws@8.23.1`,
`minimatch@11.0.25`, and `websocket-driver@0.8.3`. The setup-mermaid lock
also pins `ws@8.23.1`.

For `GHSA-p9q2-3w37-w9wr`, check every 11.x copy of `minimatch` in both
plugin locks and the `minimatch-fixed` alias in the private build adapter.
For `GHSA-xmcr-vgrj-vxj8`, the plugin overrides resolve the Faro SDK's
`ua-parser-js@1.0.41` dependency to 1.0.42. Verify the rebuilt bundles
separately before making a claim about the deployed Grafana image.

### 2.3.3 GitHub supply-chain settings (#10264)

The table records required values. The 2026-12-16 Actions settings readback
returned `sha_pinning_required=true` and `allowed_actions=selected`, with
read-only defaults and token approval of PR reviews disabled. Keep workflow
pin checks and CodeQL default setup `not-configured`. Do not weaken gates,
raise tech-debt budgets, or treat Grafana plugin dependency upgrades as host qualification.

| Setting | Required value | Notes |
| --- | --- | --- |
| `sha_pinning_required` | `true` | Workflow SHA-pin SSOT: [`check_github_actions_runtime_policy.py`](../../../scripts/engineering/repo/check_github_actions_runtime_policy.py) `ALLOWED_USES` |
| `allowed_actions` | `selected` | `github_owned_allowed: true`, `verified_allowed: false`. Third-party patterns are `owner/repo@*` plus nested `owner/repo/path@*` from `ALLOWED_USES` (GitHub `*` does not cross `/`). Live selected vs allowlist is [`github_settings_review.py`](../../../scripts/engineering/repo/github_settings_review.py) `GH-ACTIONS-003`; the SHA-pin checker does not call the Actions allowlist API. |
| Secret scanning | enabled | Push protection enabled |
| `secret_scanning_validity_checks` | desired: enabled; observed: disabled (GET 2026-11-06) | Partner-pattern validity. GitHub documents validity checks as GitHub Team/Enterprise **Secret Protection** only. This repo is user-owned public: `PATCH /repos/{owner}/{repo}` returns HTTP 200 and GET stays `disabled` (re-verified `2026-09-10`). Do not git-claim `enabled`. Standing exception #10310. `GH-SECRET-002.known_issue: 10310`. |
| `secret_scanning_non_provider_patterns` | disabled | Intentionally off (noisy). Do not enable without a dated issue. |
| Unused environments | absent | `staging` MUST NOT exist. `copilot` is an **agent-runtime** environment (`GH-ENV-003`, #10371), not unused. Live GET `2026-09-11`: `copilot` present with required reviewers + custom branch policy `copilot/**`; `staging` absent. Publish environments stay `ghcr-publish`, `observability-render-host`, `pypi`, `testpypi`. `GH-ENV-002.known_issue: null`. |
| Agent-runtime environment | protected, non-publish | `copilot`: reviewer `@SatoryKono`, custom refs `copilot/**` only, zero environment secrets, no tracked workflow `environment: copilot`. Must not overlap `protected_environments`. `#10311` DELETE is superseded. |
| `allow_auto_merge` | `false` (GET 2026-11-30) | See §3 for the active `main` ruleset and its required checks. |

Controls live in [`github_governance_policy.json`](../../../configs/quality/github_governance_policy.json): `GH-SECRET-002`, `GH-SECRET-003`, `GH-ACTIONS-002`, `GH-ACTIONS-003`, `GH-ENV-002`, `GH-ENV-003`.

`security.yml` OSV-Scanner scans eight Python and npm lockfiles and fails on HIGH/CRITICAL or unknown severity.
`pip-audit --strict` no longer ignores `PYSEC-2026-3721` / `CVE-2026-3219`
because `uv.lock` pins `pip==26.2.1`.

### 2.4 Code Hygiene

| Workflow                     | File                           | Key Jobs                                                                                           | What It Checks                                                                                                                                     |
| ---------------------------- | ------------------------------ | -------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Block Compiled Artifacts** | `compiled-artifacts-block.yml` | `no-pyc-check`                                                                                     | No `*.pyc` / `--pycache--` committed                                                                                                               |
| **Root Hygiene**             | `root-hygiene.yml`             | `root-hygiene`                                                                                     | Repository root cleanliness audit                                                                                                                  |
| **Docs & Diagrams**          | `docs.yml`                     | `docs-governance`, `validate-mkdocs`, `validate-mermaid`, `check-diagram-drift` (`render-diagrams` disabled) | Docs-only PR path, lightweight architecture doc-sync tests, strict MkDocs build, Mermaid syntax, targeted rendering, rendered-artifact drift checks; full-corpus rendering is disabled |
| **Validate vendored Mermaid assets** | `validate-vendored-mermaid-assets.yml` | `check-mermaid` | Vendored Mermaid asset presence check |

### 2.5 Scheduled & On-Demand

YAML `on.schedule` is a cadence claim only. A `keep-disabled` workflow does
**not** run while GitHub Actions `state` is `disabled_manually`. Do not describe
those lanes as currently executing on their YAML cron. Live map: #10263 and
[GitHub Actions Workflows](../../04-reference/github-actions-workflows.md).

Required scheduled lanes stay `active`. Optional scheduled lanes stay
`keep-disabled` until a measured spend/safety decision. Do not enable heavy
nightlies from this section.

`mutation-testing.yml` is the explicit #10263 exception and stays `active`.
The Sunday step is `nightly.yml` calling this workflow. Push and pull_request stay off.
CircleCI workflow `mutation` stays in `.circleci/config.yml` as the manual
`ci-lane=mutation` backup on `main`. Native `scheduled_pipeline` triggers do not
start it; keep any Sunday schedule paused so an API-attributed schedule cannot
double-run it. Thresholds stay 70/60/60/60.

| Workflow | File | YAML cadence | Lane class | GitHub live state | Decision |
| --- | --- | --- | --- | --- | --- |
| Architecture Metrics | `architecture.yml` | `workflow_dispatch` (manual heavy) | required | `active` | `active` |
| Diagram Nightly Regression | `diagram-nightly.yml` | `schedule` + `workflow_dispatch` | required | `active` | `active` |
| OpenSSF Scorecard | `scorecard.yml` | Monday step in `nightly.yml` + `workflow_dispatch` | required | `active` | `active` |
| Quarterly GitHub Settings Review | `github-settings-quarterly-review.yml` | quarter-day step in `nightly.yml` + `workflow_dispatch` | required | `active` | `active` |
| Mutation Testing | `mutation-testing.yml` | Weekly Sunday step in `nightly.yml` + `workflow_dispatch` | Sunday owner | `active` | `active` |
| Contract Tests | `contract-tests.yml` | `workflow_dispatch` only (no schedule) | optional | `disabled_manually` | `keep-disabled` |
| Weekly VACUUM | `vacuum.yml` | Weekly Sun 02:00 UTC (YAML only) | optional | `disabled_manually` | `keep-disabled` |
| Docs KPI Weekly | `docs-kpi-weekly.yml` | `workflow_dispatch` only (no schedule) | optional | `disabled_manually` | `keep-disabled` |
| Quality Debt Weekly | `quality-debt-weekly.yml` | Weekly Mon 04:45 UTC (YAML only) | optional | `disabled_manually` | `keep-disabled` |
| Stale | `stale.yml` | Weekly Mon 06:00 UTC (YAML only) | optional | `disabled_manually` | `keep-disabled` |
| PR Hygiene | `pr-hygiene.yml` | Weekly Mon 06:30 UTC (YAML only) | optional | `disabled_manually` | `keep-disabled` |
| Release | `release.yml` | `workflow_dispatch` only (YAML only; `release` event removed) | optional | `disabled_manually` | `keep-disabled` |

`release.yml` stays **KEEP-DISABLED** for the removed `release` event and for
production PyPI / GitHub Release asset jobs. YAML still **Build and test on Python 3.13**. The only remaining publish job is manual TestPyPI
(`publish-testpypi`) when that optional lane is intentionally run with
`workflow_dispatch` and `dry_run == false` — TestPyPI only, not a substitute
for PyPI. Unreachable `publish-pypi` / `create-github-release-assets` jobs
(conditioned on the removed `release` event) are deleted from the workflow.

______________________________________________________________________

## 3. Status Checks and Ruleset Contract

### Current ruleset readback — 2026-12-16

At 23:02 UTC, GET of ruleset `13643213` returned `active` on `refs/heads/main`,
with no bypass actors. The `RepositoryRole:5` bypass seen at 21:17 UTC was
already absent before the merge-method update. The effective branch rules
alone do not show bypass actors. The rule requires `pr-gate-complete` and
`bioetl/no-partial-tree`, both from GitHub Actions App `15368`, with strict
up-to-date checks. The PR rule requires conversation resolution and sets the
required approval count to zero. The repository's manual review checklist is documented in
`.github/CONTRIBUTING.md`. Re-read the server settings before a change.

The ruleset and repository both permit only squash (`PR_TITLE` + `PR_BODY`).
The 23:02 UTC update narrowed the ruleset from `merge`, `squash`, and
`rebase` to `squash`. Full and effective rule readbacks confirmed no other
policy changes.
Auto-merge was off; branch updates and automatic head deletion were on.
Ruleset deletion and non-fast-forward protections were active. Preserve
all unrelated fields from a fresh GET when changing merge methods.

### Historical ruleset readback — 2026-11-06

Post-change snapshot: `reports/governance/github-settings-A1-post-change-20261106.json`. The unchanged pre-change receipt is `reports/governance/github-settings-A1-readback-20261106.json`. It is dated evidence, not a live test.

This readback records the ruleset at the end of the A1 change. The
2026-12-16 readback above supersedes it.

1. **Enforcement.** GET `/rulesets/13643213` at `2026-11-06T16:45:56.783001Z` returned `active`, targeting `refs/heads/main`, with no bypass actors. GET `/rulesets/26429996` returned `disabled` for `refs/tags/v*`. These are settings observations, separate from source commit identity and merge acceptance.
2. **Stored contexts, including while disabled.** Since the 2026-11-02 settings-audit phase 0, `13643213` stores the GitHub Actions context `pr-gate-complete`; before that read it stored `ci/circleci: pr-gate-complete`, and the deleted `15730586` had stored `ci/circleci: pr-gate-complete` and `ci/circleci: root-hygiene`. The current active rule requires `pr-gate-complete`; the earlier disabled snapshot remains historical below.
3. **Target GitHub Actions context.** Catalog `deployment.required_context` is `pr-gate-complete`, the job name in `.github/workflows/pr-required.yml`. Since 2026-11-02 that name is the context stored on ruleset `13643213`; the 2026-10-16 read had not shown configured GitHub Actions ruleset enforcement.
4. **What the date covers.** <!-- policy-anchor:enforcement-verified-date --> Catalog `enforcement_verified_date` stays `2026-10-09`. `enforcement_verified_date_is_live_protection_evidence` is false: that stamp is not proof of active merge protection. The schema has no stored-context snapshot. The 2026-10-16 read verified enforcement mode and stored contexts only, so the date was not moved to 2026-10-16.

<!-- policy-anchor:deployment-provider --> `deployment.provider` is `github_actions`. <!-- policy-anchor:ruleset-enforcement-mode --> Ruleset `13643213` is `enforcement: active` (GET 2026-11-06); rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0). <!-- policy-anchor:stored-ruleset-contexts --> The active rule requires `pr-gate-complete` (GET 2026-11-06); the rule binds this context to GitHub Actions App 15368 (integration_id=15368). <!-- policy-anchor:target-gha-context --> Target job `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02. <!-- policy-anchor:merge-block --> A successful `pr-gate-complete` does not by itself block merge; the active server rule requires it. An offline catalog match does not confirm live server rulesets. Positive/negative merge acceptance was not run in this audit.

Classic branch protection `GET /repos/SatoryKono/BioactivityDataAcquisition/branches/main/protection` returned HTTP 404 `Branch not protected` (`Date: Fri, 16 Oct 2026 07:38:08 GMT`). That is an answered read, not an unknown access failure. Org-parent rulesets beyond `includes_parents=true` on this list were not returned.

`deployment.provider` and `policy.enforcement_provider` remain `github_actions` because they name the runnable coordinator in this catalog. Provider names alone do not establish server enforcement. `policy.github_ruleset_13643213_enforcement` is `active`, matching the 2026-11-06 GET. `policy.github_ruleset_15730586_enforcement` is now `deleted`, matching the 2026-11-02 phase-0 deletion of that ruleset. `24517966` is outside those two catalog keys, was also `disabled` on that read, did not target `main`, and was deleted in the same phase-0 step.

Post-change GETs also confirm `approval_policy=all_external_contributors`
(2026-11-06T16:45:58.684529Z), `allow_update_branch=true` and
`allow_auto_merge=false` (2026-11-06T16:45:59.654943Z). B2 remains disabled;
no tag rule or bypass actor was added. These settings were read back; their
behavioral acceptance remains NOT_RUN. The first cached B4 GET showed the
previous value; a cache-bypassing re-read confirmed the new value without a
second write.

### Historical ruleset readback — 2026-10-16 (#12009)

This subsection preserves the earlier repo-side description. It is a read-only GET,
not a server change. Four facts stay separate:

1. **Enforcement.** `GET /repos/SatoryKono/BioactivityDataAcquisition/rulesets?per_page=100&includes_parents=true` returned one page (`Link` absent, HTTP 200, `Date: Fri, 16 Oct 2026 07:38:05 GMT`). The page listed three repository rulesets, all `enforcement: disabled`: `13643213` (`main`), `15730586` (`root-hygiene-required-check`), and `24517966` (`ci-11928-isolated-negative-acceptance`). Only `13643213` and `15730586` include `refs/heads/main`. `24517966` includes `refs/heads/codex/ci-11928-negative-base-20261005` and excludes `refs/heads/main`, so it does not apply to `main`. `GET /repos/SatoryKono/BioactivityDataAcquisition/rules/branches/main` returned HTTP 200 and an empty rule list.
2. **Stored contexts, including while disabled.** Since the 2026-11-02 settings-audit phase 0, `13643213` stores the GitHub Actions context `pr-gate-complete`; before that read it stored `ci/circleci: pr-gate-complete`, and the deleted `15730586` had stored `ci/circleci: pr-gate-complete` and `ci/circleci: root-hygiene`. A stored context on a disabled ruleset is not active merge protection.
3. **Target GitHub Actions context.** Catalog `deployment.required_context` is `pr-gate-complete`, the job name in `.github/workflows/pr-required.yml`. Since 2026-11-02 that name is the context stored on ruleset `13643213`; the 2026-10-16 read had not shown configured GitHub Actions ruleset enforcement.
4. **What the date covers.** Catalog `enforcement_verified_date` stays `2026-10-09`. `enforcement_verified_date_is_live_protection_evidence` is false: that stamp is not proof of active merge protection. The schema has no stored-context snapshot. The 2026-10-16 read verified enforcement mode and stored contexts only, so the date was not moved to 2026-10-16.

`deployment.provider` is `github_actions`. Ruleset `13643213` is `enforcement: disabled`; rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0). Since 2026-11-02 it stores the GitHub Actions context `pr-gate-complete`, which is not active merge protection while the ruleset stays disabled. Target job `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02. A successful `pr-gate-complete` does not by itself block merge: classic branch protection returned HTTP 404 and the applicable rulesets are disabled. Matching `prose_claims` is an offline catalog check and does not confirm live server rulesets.

Classic branch protection `GET /repos/SatoryKono/BioactivityDataAcquisition/branches/main/protection` returned HTTP 404 `Branch not protected` (`Date: Fri, 16 Oct 2026 07:38:08 GMT`). That is an answered read, not an unknown access failure. Org-parent rulesets beyond `includes_parents=true` on this list were not returned.

`deployment.provider` and `policy.enforcement_provider` remain `github_actions` because they name the runnable coordinator in this catalog. They do not mean the ruleset stores or enforces that provider. `policy.github_ruleset_13643213_enforcement` stays `disabled`, matching the enforcement field from this read. `policy.github_ruleset_15730586_enforcement` is now `deleted`, matching the 2026-11-02 phase-0 deletion of that ruleset. `24517966` is outside those two catalog keys, was also `disabled` on that read, did not target `main`, and was deleted in the same phase-0 step.

### Historical CircleCI activation — #11928

As of 2026-10-05, a previous read recorded ruleset `main` (13643213) with stored context `ci/circleci: pr-gate-complete` and companion `root-hygiene-required-check` (15730586) with `ci/circleci: root-hygiene`, both then treated as active. The GET receipt (`reports/governance/ruleset-11928-closeout-get-2026-10-05.json`) is that historical record. It does not describe the 2026-10-16 enforcement mode. Main pipelines 218–220 and negative PR #11954 belong to that historical activation.

### Historical Actions protection — #10267

Historical as of `2026-09-10T02:53:01+03:00`, not the 2026-10-16 readback.
Updates to `main` were blocked by repository ruleset `main` (13643213)
with `enforcement: active` (#10267 owner-approved PUT). That GET of
`.../rules/branches/main` applied `deletion`, `non_fast_forward`,
`pull_request` (`required_approving_review_count: 0`), and required status check
`pr-gate-complete` (`strict_required_status_checks_policy: true`). Companion
ruleset `root-hygiene-required-check` (15730586) remained `enforcement: disabled`
(updated `2026-09-02T09:41:27+03:00`) and still stored legacy
`checks-complete` and `root-hygiene`; those leaf names were **not** GitHub-required.
There are no bypass actors (`current_user_can_bypass: never`). The former shadow
coordinator `pr-gate-complete` was the live required context.

### Final always-on required-check set

The 2026-11-30 readback lists both contexts below in the active `main` ruleset.
Check both on the current PR head SHA.

| Check Name | Workflow | Why it is safe to require globally |
| --- | --- | --- |
| `pr-gate-complete` | `pr-required.yml` check run | Fail-closed aggregator with SHA-bound applicability decisions for each lane |
| `bioetl/no-partial-tree` | `no-partial-tree-commits.yml` commit status | Trusted-base guard publishes the candidate result on the PR head SHA |

### PR satellites (GHA-017)

These workflows may still run on `pull_request` but are **not** GitHub-required
and are **not** `pr-gate-complete` owners. Do not add them to ruleset 13643213
or `configs/quality/github_required_checks.yaml`.

| Workflow | Why it stays a satellite |
| --- | --- |
| `branch-hygiene.yml` | Advisory branch-name / hygiene; coordinator does not require it |
| `dashboard-first-window-noscroll.yml` | DASH-FIT-004 first-window no-scroll; path-unfiltered, not merge wall |
| `e2e-matrix-health.yml` | Advisory/nightly `e2e-smoke` and matrix health (#10412 variant B) |
| `dependency-review.yml` | Dispatch-only GitHub Dependency review; missing base/head refs prevent a successful manual run. PR-time review runs in `pr-required.yml` / `fast-governance` |
| `zizmor.yml` | Static Actions audit; keep enabled, not a required context |

`e2e-smoke` remains a serial test-matrix lane. It is not PR-blocking and must
not be added to the merge wall. `e2e-nightly-full-replay` runs from the nightly
coordinator via `workflow_call` and on `workflow_dispatch`. Pull requests skip
it, and it is not a `pr-gate-complete` owner.

`checks-complete` and `root-hygiene` are historical contexts from ruleset
`15730586`, which was deleted on 2026-11-02. `pr-gate-complete` classifies the
exact PR head SHA and fails closed on failure, cancellation, skip, missing
result, invalid N/A evidence, or SHA mismatch.

### Rollback procedure for the active main ruleset

Before an approved change, save a fresh authenticated GET of
`/repos/SatoryKono/BioactivityDataAcquisition/rulesets/13643213` outside the
tracked tree. Verify that the snapshot includes the ID, `target`, `enforcement`,
`conditions`, full `rules`, and `bypass_actors`. Record a GET of the effective
rules for `main` alongside it. Prepare the restore payload from the editable
fields in the fresh snapshot and get owner approval to apply it to the same ID.
After rollback, re-read the ruleset and effective rules. Verify refs, bypass,
strictness, review policy, both required contexts, and their integration IDs.
Use the dated #10267 records below for historical reference.

### Canonical CI owner map (#9974)

`configs/quality/github_required_checks.yaml` is the machine-readable source of
truth. A duplicate selector is forbidden unless that catalog records a distinct
purpose; the current catalog contains no allowed duplicate.

| Gate | Canonical workflow / job | Selector | Events | Artifacts | Status |
| --- | --- | --- | --- | --- | --- |
| Ruff | `import-linter.yml / lint` | `ruff check`, `ruff format --check` | coordinator PR, main push, call, manual | none | blocking |
| mypy | `type-checking.yml / type-check` | strict `mypy` | coordinator PR, main push, call, manual | failure report | blocking |
| dependency lock | `tests.yml / dependency-preflight` | `uv lock --check` | coordinator PR, main push, call, manual | failure report | blocking |
| architecture | `import-linter.yml / arch-tests` | non-slow architecture pytest lane | coordinator PR, main push, call, manual | architecture telemetry | blocking |
| integration | `tests.yml / test-matrix` | integration shard | coordinator PR, main push, call, manual | coverage/test telemetry | blocking |
| DQ consistency | `tests.yml / dq-consistency-gate` | `validate-dq-consistency` | coordinator PR, main push, call, manual | none | blocking |
| root hygiene | `root-hygiene.yml / root-hygiene` | root policy scan | coordinator PR, main push, call, manual | none | blocking |
| compiled artifacts | `compiled-artifacts-block.yml / no-pyc-check` | tracked bytecode scan | coordinator PR, main push, call | none | blocking |
| security | `pr-required.yml / class-lane` for PR and `security.yml` for Nightly and Release | secrets/dependency/SAST scanners | PR when classification requires security. Nightly and Release call the reusable workflow. | security reports | blocking via the owning gate |
| commit governance | `commit-lint.yml / commit-lint` | Conventional Commits | coordinator PR, call | none | blocking |
| docs governance | `docs.yml` governance jobs | documentation, MkDocs, diagram drift | coordinator PR, main push, call | rendered diagrams | blocking |
| canonical manifest hashes | `consolidation-gates.yml / canonical-manifest-hashes` | source/test SHA-256 manifests | manual | hash manifests | advisory evidence |

### Path-scoped core checks

The following leaf checks remain required by policy whenever the canonical
catalog classifies their changed paths as `required`. The always-materialized
coordinator emits an explicit, SHA-bound `not_applicable` decision otherwise;
raw leaf contexts MUST NOT be configured as unconditional repository required
statuses. GET 2026-11-06 shows ruleset `13643213` as `enforcement: active`,
requiring `pr-gate-complete`; no additional leaf context is proposed.

| Check Name                 | Workflow              | Purpose                                                       |
| -------------------------- | --------------------- | ------------------------------------------------------------- |
| `coverage-verify`          | tests.yml             | Independent 85% line and branch thresholds over the matrix shards and serial pass. Not a leaf required check: the `tests` gate is path-scoped, so docs-only changes do not run it; the nightly coordinator runs coverage-verify and `pr-gate-complete` remains the PR aggregator. |
| `schema-governance-status` | schema-governance.yml | Schema parity and contracts                                   |
| `detect-secrets`           | security.yml          | No credential leaks                                           |
| `commit-lint`              | commit-lint.yml       | Conventional Commits                                          |
| `type-check`               | type-checking.yml     | mypy strict compliance                                        |

Docs-only PRs run the documentation subset inside the PR coordinator.
Docker and schema owners stay path-scoped and are not applicable when the
catalog proves those lanes irrelevant. The full test matrix and coverage-verify
run from the nightly coordinator; PR gate `tests` is path-scoped, so a
docs-only diff does not run them.

### Architecture lane names (`architecture-full`)

`architecture-full` is the **non-slow** architecture gate. The three operator
surfaces below MUST stay 1:1 (same pytest marker expression). Do **not** brand
the slow sweep as `architecture-full`. Do **not** add `test-matrix` or `coverage-verify` as
independent unconditional GitHub required checks; their results are consumed by `pr-gate-complete`
(#9738, #9723, #9975).

| Surface | Name | Markers / command | GitHub required? |
| --- | --- | --- | --- |
| Pre-commit hook (manual) | `architecture-full` | `pytest tests/architecture/ -m "not slow and not benchmark and not memory"` | No (local `stages: [manual]`) |
| CI job | `arch-tests` in `import-linter.yml` | same markers | Yes, via `pr-gate-complete` (not a leaf required context) |
| `test_matrix` lane | `architecture` | same `marker_expression` | No |
| IDE daily | `pytest-architecture` | `architecture and not slow and not benchmark and not memory` | No |
| IDE / local slow | `pytest-architecture-slow-governance` | `architecture and not benchmark and not memory` (includes slow) | No |
| `test_matrix` slow lane | `architecture-slow-governance` | same as IDE slow | No (nightly / full audit; not PR `arch-tests`) |
| `tests.yml` job `test-matrix` | 6 path groups on Python **3.13** | not architecture | Not a leaf required check. Gate `tests` is path-scoped, so docs-only does not run it. The nightly coordinator runs the full matrix. `pr-gate-complete` stays the PR aggregator |
| `tests.yml` job `test-fast` | unit-fast on Python **3.12** | fail-fast compatibility, no coverage | No |
| `coverage-verify` | 85% lines and 85% branches, checked independently | `tests.yml` | Not a leaf required check. Gate `tests` is path-scoped, so docs-only does not run it. The nightly coordinator runs coverage-verify. `pr-gate-complete` stays the PR aggregator |

`test-fast` (3.12, no coverage) and `test-matrix` unit shards (3.13, coverage)
share unit **paths** on purpose as a version split, not as two copies of the
same interpreter (#9740). Do not drop `coverage-verify`.

### Additional recommended checks

| Check Name         | Workflow                     | Purpose                       |
| ------------------ | ---------------------------- | ----------------------------- |
| `contracts-status` | port-contracts.yml           | Port contract compliance      |
| `no-pyc-check`     | compiled-artifacts-block.yml | No compiled artifacts         |
| `docker-build`     | docker.yml                   | Container builds successfully |

### Unified quality gates (canonical names)

To remove drift between workflow-specific job names and governance language, BioETL uses these canonical gate names:

| Canonical Gate | Required check job(s) | Fail/Warn rule |
| --- | --- | --- |
| `gate.lint-arch` | `checks-complete` | **FAIL** on any lint/C901/architecture/import-linter failure |
| `gate.tests-coverage` | `coverage-verify` | **FAIL** when either the line threshold or the branch threshold is not met |
| `gate.types` | `type-check` | **FAIL** on mypy strict errors |
| `gate.schema-contracts` | `schema-governance-status` | **FAIL** on schema parity/contract export drift |
| `gate.security-secrets` | `detect-secrets` | **FAIL** on secret findings |
| `gate.commit-policy` | `commit-lint` | **FAIL** on non-Conventional Commit messages |
| `gate.repo-hygiene` | `root-hygiene` | **FAIL** on root policy violations |
| `gate.docs-governance` | `docs-governance` (docs-only changesets) | **WARN→FAIL escalation**: warn for non-blocking drift, fail for contract/governance breakage |

### Escalation policy for fail/warn

- **FAIL**: failures in `checks-complete` and `root-hygiene` fail those
  workflows and **block** merge or direct push while ruleset enforcement is
  `active`. Failures in other policy gates MUST still
  be fixed or explicitly risk-accepted in the PR discussion.
- **WARN**: merge MAY proceed only with documented justification and a follow-up issue with owner and due date.
- **WARN→FAIL**: repeated warning in 2 consecutive runs for the same surface, or warning on governance-contract surfaces (`RULES.md`, ADR-linked checks, schema parity, secrets) escalates to FAIL.

### Workflow → Gate → Source of truth

| Workflow file | Gate(s) surfaced | Source of truth |
| --- | --- | --- |
| `import-linter.yml` | `gate.lint-arch` via `checks-complete` | `.github/workflows/import-linter.yml` (job IDs) + this policy section |
| `tests.yml` | `gate.tests-coverage` via `coverage-verify` | `.github/workflows/tests.yml` + this policy section |
| `type-checking.yml` | `gate.types` via `type-check` | `.github/workflows/type-checking.yml` + this policy section |
| `schema-governance.yml` | `gate.schema-contracts` via `schema-governance-status` | `.github/workflows/schema-governance.yml` + this policy section |
| `pr-required.yml`, `security.yml` | PR `gate.security-secrets` via `class-lane` and `pr-gate-complete`. Nightly and Release use the reusable scanner jobs. | `.github/workflows/pr-required.yml`, `.github/workflows/security.yml` and the reusable callers |
| `commit-lint.yml` | `gate.commit-policy` via `commit-lint` | `.github/workflows/commit-lint.yml` + this policy section |
| `root-hygiene.yml` | `gate.repo-hygiene` via `root-hygiene` | `.github/workflows/root-hygiene.yml` + live GitHub ruleset state |
| `docs.yml` | `gate.docs-governance` via `docs-governance` | `.github/workflows/docs.yml` + docs governance policy surfaces |
| `port-contracts.yml` | Supporting gate: `contracts-status` | `.github/workflows/port-contracts.yml` |
| `compiled-artifacts-block.yml` | Supporting gate: `no-pyc-check` | `.github/workflows/compiled-artifacts-block.yml` |
| `docker.yml` | Supporting gate: `docker-build` | `.github/workflows/docker.yml` |

### Branch Protection Verification

Use the latest readback in §3 for the current settings. The dated verification
history below preserves prior states.

PR merges and direct pushes to `main` are blocked by repository ruleset
`main` (13643213) only while its enforcement is `active`. On 2026-10-16 that
enforcement was `disabled` and `GET .../rules/branches/main` returned no
applied rules. Leaf jobs still emit `checks-complete` and `root-hygiene` on
coordinator-owned PRs; those names are not GitHub-required.

Activated and re-verified on `2026-08-28` with repository admin credentials via the GitHub REST API (closeout for #9782). Re-verified disabled on `2026-08-30` via the GitHub REST API (maintainer request during 72h branch consolidation). Re-activated on `2026-08-31` via the GitHub REST API (closeout for #9800; owner-approved required-check set). On `2026-09-01`, strict up-to-date enforcement was enabled and the companion `main` ruleset was activated for deletion and non-fast-forward protection. On `2026-09-10`, owner-approved PUT activated `13643213` with required context `pr-gate-complete` (#10267).

Live GitHub enforcement state (as of `2026-09-10T02:53:01+03:00`, GET-verified):

- Repository ruleset `main` (13643213) targets `refs/heads/main`.
- Enforcement: `active` (PUT `2026-09-10T02:53:01+03:00` for #10267).
- GitHub required status check: exactly `pr-gate-complete`
  (`strict_required_status_checks_policy: true`).
- `pull_request.required_approving_review_count`: `0` (solo-maintainer; Scorecard
  `#1295` remains open).
- Companion ruleset `root-hygiene-required-check` (15730586) targets
  `refs/heads/main`.
- Enforcement: `disabled` (unchanged since `2026-09-02T09:41:27+03:00`; no PUT
  in #10267).
- Legacy stored contexts on `15730586` only: `checks-complete` and `root-hygiene`.
- Direct updates to `main` are blocked by `13643213` (`deletion`,
  `non_fast_forward`, `pull_request`, `required_status_checks`).
- Both rulesets have no bypass actors (`current_user_can_bypass: never`).
- Classic branch protection on `main` is unused (HTTP 404). Rulesets are the
  SSOT; a 404 on `GET .../branches/main/protection` is expected.
- Applied rules on `main`: `deletion`, `non_fast_forward`, `pull_request`,
  `required_status_checks` (`GET .../rules/branches/main`).
- Tracking references: `#3380`, `#8619`, `#9800`, `#9975`, `#9979` (closed),
  `#10267` (activation), `#10268` (docs live-state), Scorecard `#1272`.
- Evidence: `https://github.com/SatoryKono/BioactivityDataAcquisition/rules/13643213`
- Companion (deleted 2026-11-02, settings-audit phase 0): `https://github.com/SatoryKono/BioactivityDataAcquisition/rules/15730586`
- API: `GET /repos/SatoryKono/BioactivityDataAcquisition/rulesets/13643213`
- Applied rules: `GET /repos/SatoryKono/BioactivityDataAcquisition/rules/branches/main`
- Rollback payload: `reports/governance/ruleset-10267-rollback-13643213.json`

The companion repository ruleset `main`
(`https://github.com/SatoryKono/BioactivityDataAcquisition/rules/13643213`)
targets `refs/heads/main`. As of the 2026-09-10 GET it was **active**, with
stored rules `deletion`, `non_fast_forward`, `pull_request`
(`required_approving_review_count: 0`, dismiss stale reviews, required thread
resolution), and `required_status_checks` (`pr-gate-complete`). The 2026-10-16
read found the same ruleset `enforcement: disabled` and a CircleCI stored
context, which is not the context stored in that 2026-09-10 snapshot. Required
signatures remain omitted. Scorecard CodeReview alert `#1295` therefore remains
open: an independent-approval rule would deadlock a one-collaborator repository.

For a stale classic branch-protection context left after disconnecting an
external GitHub App, preview the bounded maintenance helper with
`bash scripts/ops/maintenance/github/remove_required_status_check.sh --dry-run`.
It does not edit rulesets; use the GitHub ruleset settings or API for those.

Repeat this verification at least quarterly and after any branch-protection or
ruleset migration.

______________________________________________________________________

## 4. Code Review & CODEOWNERS

### CODEOWNERS

File: `.github/CODEOWNERS`

```
# Default owner for all files
* @SatoryKono

# Architecture-critical paths
src/bioetl/domain/       @SatoryKono
src/bioetl/composition/  @SatoryKono
.github/workflows/       @SatoryKono
```

### Review Rules

| Path                      | Required Reviewers    | Reason                        |
| ------------------------- | --------------------- | ----------------------------- |
| `src/bioetl/domain/`      | @SatoryKono           | Domain purity, port contracts |
| `src/bioetl/composition/` | @SatoryKono           | DI wiring, factory changes    |
| `.github/workflows/`      | @SatoryKono           | CI/CD pipeline integrity      |
| Everything else           | @SatoryKono (default) | Project governance            |

### Review Checklist

Every PR reviewer **MUST** verify:

- [ ] `make lint` passes
- [ ] `make test` passes
- [ ] No hardcoded secrets or credentials
- [ ] Architecture tests pass (`pytest tests/architecture/ -v`)
- [ ] Documentation updated if behavior changed
- [ ] Follows Conventional Commits format

______________________________________________________________________

## 5. Dependency Management

### Dependabot

File: `.github/dependabot.yml`

| Ecosystem      | Schedule | PR Limit | Labels            | Grouping                |
| -------------- | -------- | -------- | ----------------- | ----------------------- |
| pip (Python)   | Weekly   | 10       | `dependencies`    | `pip-minor-patch` (minor+patch) |
| github-actions | Weekly   | 5        | `ci/cd`           | `github-actions` (all)  |
| docker         | Weekly   | 5        | `dependencies,ci/cd` | `docker` (all)        |
| npm (`/`) | Weekly | 5 | `dependencies` | `npm-root` |
| npm (`/.github/actions/setup-mermaid`) | Weekly | 5 | `dependencies,ci/cd` | `npm-mermaid` |
| npm (`/.github/tooling/jscpd`) | Weekly | 5 | `dependencies,ci/cd` | `npm-jscpd` |
| npm (`/grafana/plugins/bioetl-scenes-app`) | Weekly | 5 | `dependencies` | `npm-grafana-scenes` |
| npm (`/grafana/plugins/bioetl-selectorshell-panel`) | Weekly | 5 | `dependencies` | `npm-grafana-selectorshell` |

Minor/patch grouping keeps weekly PR volume manageable; security-relevant major bumps stay as individual PRs for review.

Triage owner: `@SatoryKono` (CODEOWNERS fallback), weekly cadence. Critical CVE ≤ 24h, High ≤ 72h — see SLA table below and `.github/SECURITY.md`.
Dependabot creates update PRs; repository-level **Dependabot alerts + security updates** must be enabled separately in GitHub Settings → Code security (not just `dependabot.yml`). Security PRs must pass all project checks; auto-merge is forbidden.

### Dependency Update Policy

| Priority            | Action               | SLA           |
| ------------------- | -------------------- | ------------- |
| **Critical CVE**    | Immediate patch      | 24 hours      |
| **High CVE**        | Priority patch       | 72 hours      |
| **Medium CVE**      | Normal update        | Next sprint   |
| **Routine updates** | Dependabot PR review | Weekly triage |

### Supply Chain Security

- All GitHub Actions **MUST** be full-SHA-pinned (`owner/action@<40-hex>` with ` # vX.Y.Z` comment) — tag references are rejected by the enforcer and by the repository Actions setting `sha_pinning_required` when enabled. Local `./` actions are exempt.
- `scripts/engineering/repo/check_github_actions_runtime_policy.py` enforces the
  pinned-action allowlist (`ALLOWED_USES`) across `.github/workflows/**` and composite actions
  under `.github/actions/**`, plus `configs/quality/github_actions_remote_artifacts.yaml` for remote `curl|wget … | sh` patterns.
- Updating a pinned Action: bump the workflow SHA **and** add the new SHA to `ALLOWED_USES` (keep the ` # vX.Y.Z` comment). `ALLOWED_USES` stays the SHA-pin SSOT. If `pr-required.yml` uses that action, set the same SHA in `configs/quality/reusable_action_pins.yaml`; the fast-governance pin check rejects a registry path or SHA that is not in `ALLOWED_USES`. Then run `python -m scripts.engineering.repo check-actions-runtime-policy` and `pytest tests/architecture/test_github_actions_runtime_policy.py`. zizmor (`zizmor.yml`) runs as high-confidence gate on workflow/action changes.
- Trivy records CRITICAL, HIGH, MEDIUM, and UNKNOWN findings and blocks the
  Docker image on CRITICAL, HIGH, or MEDIUM vulnerabilities
  - Residual Mermaid/Grafana qualification exception #9853/#9859 extended under #14441 until **2027-01-05**; see §2.3.2 for the local `extract-zip` patch and pending migration/host qualification. `PYSEC-2026-3721` / `CVE-2026-3219` is remediated at `pip==26.2.1` (no `--ignore-vuln`). Scorecard Vulnerabilities #1294 stays **undismissed**; CI fail-closed `tests/architecture/test_residual_osv_9853.py::test_residual_osv_exception_has_not_expired`; do **not** add `osv-scanner.toml` and do **not** dismiss #1294.
- `pip-audit --strict` checks all Python dependencies
- `detect-secrets` prevents credential leaks in commits

______________________________________________________________________

## 6. Issue & PR Templates

### Issue Templates

Located in `.github/ISSUE_TEMPLATE/`. GitHub Issue Forms are the sole active
intake format:

| Form | File | Labels | Role |
| --- | --- | --- | --- |
| Bug Report | `bug_report.yml` | `bug` | Primary |
| Feature Request | `feature_request.yml` | `enhancement` | Primary |
| Retention-Sensitive Cleanup | `retention_sensitive_cleanup.yml` | `cleanup,guardrails` | Specialized |

`config.yml` disables blank issues and routes vulnerability reports to
private Security Advisories. The two `*.md` files are inactive migration
references without YAML front matter and are retained until the label/template
migration review completes.

### Labels and Wiki

Use Issues for actionable work and PRs for review. Discussions is already
enabled: use it for announcements and exploratory questions, not decisions
or a second documentation site. Link resulting work to an issue and record
accepted decisions in the repository. Never report vulnerabilities publicly.

When Projects is unavailable, use these repository-scoped searches in the
Issues or Pull requests tab. They require no extra token scopes or new labels:

| Queue | Search |
| --- | --- |
| Unclassified work | `is:issue is:open no:label` |
| Urgent work | `is:issue is:open label:"priority:critical","priority:high"` |
| Available tasks | `is:issue is:open no:assignee` |
| Ready for review | `is:pr is:open draft:false review:none` |
| Failing PRs | `is:pr is:open status:failure` |
| Passing PRs | `is:pr is:open draft:false status:success` |

Passing checks alone do not establish merge eligibility. Verify the current
head and the manual review checklist. Before creating a project, check for
an existing linked board and reuse its fields and views where possible.

The canonical classifications, migration window, automation consumers, Issue
Forms ownership, and the decision to disable GitHub Wiki are defined in
[GitHub label taxonomy, intake, and Wiki ownership](github-label-taxonomy.md)
and `configs/quality/github_governance_policy.json`. Unknown labels default to
`retained`; label deletion requires the documented human review and MUST NOT
occur before 2026-11-30.

### Quarterly settings review

`.github/workflows/github-settings-quarterly-review.yml` performs a read-only
review when `nightly.yml` calls it on the first day of each quarter and on
manual dispatch. It discovers
the repository/default branch dynamically, writes evidence, and does not edit
settings, secrets, branches, labels, environments, or issues. Follow
[Quarterly read-only GitHub settings review](../../05-operations/runbooks/github-settings-quarterly-review.md)
for escalation and evidence requirements.

### Pull Request Template

File: `.github/pull_request_template.md`

Record the summary, validation, risk, rollback and links to both required
checks on the current head. Expand the applicable checklists. Architecture,
debt, gate and refactor changes still require before/after evidence and TD-10
verification; collapsing the checklist does not waive these requirements.

______________________________________________________________________

## 7. Commit Convention

BioETL uses **Conventional Commits** (enforced by `commit-lint.yml`).

```
<type>(<scope>): <description>

[optional body]

[optional footer]
```

### Types

| Type       | Purpose            | Example                                   |
| ---------- | ------------------ | ----------------------------------------- |
| `feat`     | New feature        | `feat(chembl): add assay pipeline`        |
| `fix`      | Bug fix            | `fix(pubchem): handle 429 rate limit`     |
| `refactor` | Code restructuring | `refactor(storage): extract delta writer` |
| `docs`     | Documentation      | `docs: update architecture diagram`       |
| `test`     | Test changes       | `test(unit): add transformer coverage`    |
| `chore`    | Maintenance        | `chore(deps): update httpx to 0.27`       |
| `ci`       | CI/CD changes      | `ci: add pip-audit to security workflow`  |

### Scopes

Common scopes: `chembl`, `pubchem`, `uniprot`, `pubmed`, `crossref`, `openalex`,
`semanticscholar`, `storage`, `domain`, `cli`, `deps`, `docker`

______________________________________________________________________

## 8. Release Process

### Git tags (release vs archive)

Canonical tag classes, retention, rewrite bans, object-backup requirements, and
the separate activation path for ruleset `release-tags-v-protection`
(26429996, currently `disabled`) are defined in
[09-git-tag-policy.md](09-git-tag-policy.md). Inventory and restore evidence for
#14051 live under `reports/governance/issue-14051/`. This section does not
authorize enabling Releases, creating the first `v*` tag, or deleting
`archive/*` links.

### Workflow: `release.yml`

The build job attests `dist/*` after SBOM generation, including manual dry-run
validation. Attestation is independent of package publication; the `testpypi`
environment review still governs TestPyPI upload when publish runs.
Signed-Releases acceptance must be checked against a subsequently published
artifact path outside this workflow, not inferred from YAML alone.

Triggered by manual dispatch only (`workflow_dispatch` with `dry_run` default
`true`). The `release` event trigger was removed; jobs that required
`github.event_name == 'release'` were unreachable and are deleted.

Environment: `testpypi` only
(`if: workflow_dispatch && dry_run == 'false'`), OIDC trusted publishing
(`id-token: write`, `pypa/gh-action-pypi-publish`). Configure deployment branch
policy and a reviewer/wait-timer in GitHub Settings → Environments; repository
docs do not replace the live protection rule. The live `pypi` GitHub Environment
may still exist for inventory/protection history, but **no** `release.yml` job
binds it after `publish-pypi` removal.

```
1. Build         → wheel + sdist + twine verify
2. Test Install  → Python 3.13
3. TestPyPI      → Publish to test index (manual non-dry-run only)
```

### Versioning

BioETL follows **Semantic Versioning** (SemVer):

| Change Type     | Version Bump | Example        |
| --------------- | ------------ | -------------- |
| Breaking change | MAJOR        | 5.0.0 -> 6.0.0 |
| New feature     | MINOR        | 6.0.0 -> 6.1.0 |
| Bug fix         | PATCH        | 6.1.0 -> 6.1.1 |

______________________________________________________________________

## 9. Security Policy

Full security policy: [.github/SECURITY.md](https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/.github/SECURITY.md) (mirrored at /SECURITY.md for GitHub community profile detection)

### Key Points

- Secrets: Environment variables only (`BIOETL_{PROVIDER}_{KEY}`)
- VCR cassettes: Sanitized via `before-record` hooks
- Vulnerability reporting: GitHub Security Advisories private reporting for this repository (72h response SLA)
- Automated scanning: detect-secrets, pip-audit, Trivy, Dependabot

______________________________________________________________________

## 10. Workflow Permissions

All workflows follow the **least-privilege principle**:

```yaml
permissions:
  contents: read    # Default for most workflows
```

| Permission               | Workflows That Use It                             |
| ------------------------ | ------------------------------------------------- |
| `contents: read`         | All workflows (default)                           |
| `actions: read`          | docker-publish.yml `docker-publish-gate` lists waiting and pending `main-ghcr-publish.yml` runs; `docker-push` cross-run artifact download; `main-ghcr-publish.yml` grants it |
| `contents: write`        | (none in `release.yml`. The asset-upload job was removed.) |
| `packages: write`        | docker-publish.yml `docker-push` (GHCR; Environment `ghcr-publish`) |
| `security-events: write` | docker.yml (Trivy SARIF upload)                   |

`docker-push` publishes GHCR images only when `main-ghcr-publish.yml` calls
`docker-publish.yml`, the ref is `main`, and `source-sha` is still `main` HEAD.
`docker-publish.yml` does not check out code. `main-integrity.yml` calls
`docker.yml` for validation only, so the Main Integrity conclusion ends at
`docker-complete` and does not wait on `ghcr-publish`. Tags are `source-sha`
and `github.ref_name`. The job does not publish `:latest`. The protected job
signs provenance for the verified published manifest digest with the SHA-pinned
`actions/attest-build-provenance` action and pushes the attestation to GHCR.
It does not rebuild the image. The reusable caller declares the same permission
ceiling. A stale SHA is skipped by `docker-publish-gate` before the environment
request. The same gate also skips the request while another `main-ghcr-publish.yml`
run is `waiting` or `pending`. After approval, the head-guard still no-ops if HEAD moved. Reviewer
`@SatoryKono` and branch `main` stay on `ghcr-publish`. `cancelled` and
`waiting` are not success. Ref-wide `cancel-in-progress: true` is not restored.
The publish job uses run-scoped concurrency so one protected publish cannot
cancel a newer validation run.
| `id-token: write` | release.yml build provenance and TestPyPI trusted publishing (`publish-testpypi`); docker-publish.yml protected `docker-push` provenance |
| `attestations: write` | release.yml `build` for `dist/*`; docker-publish.yml `docker-push` for the published manifest digest |
| `issues: write`          | contract-tests.yml (auto-create issue on failure); memory-freshness.yml `open-review-issue`; diagram-nightly.yml `nightly-phase2`; stale.yml; pr-hygiene.yml |
| `pull-requests: write`   | stale.yml; pr-hygiene.yml; labeler.yml |

Live publishing/deployment environment controls (API-verified 2026-08-30):

| Environment | Owner / reviewer | Allowed refs | Purpose |
| --- | --- | --- | --- |
| `ghcr-publish` | `@SatoryKono` | branch `main` | `main-ghcr-publish.yml` calls `docker-publish.yml` `docker-push` for immutable tested-SHA and ref-name GHCR tags |
| `observability-render-host` | `@SatoryKono` | branch `main` | reviewed manual execution on the self-hosted render runner |
| `testpypi` | `@SatoryKono` | branch `main`; tags `v*` | reviewed manual `workflow_dispatch` OIDC publish (`dry_run == false`) |
| `pypi` | `@SatoryKono` | tags `v*` | retained Environment; **unbound** by `release.yml` after `publish-pypi` removal |
| `copilot` | `@SatoryKono` | branch glob `copilot/**` | GitHub Copilot coding agent runtime (#10371). Not a publish surface. |

Each listed **publish** environment has a required-reviewer rule and a custom deployment
branch/tag policy. Self-review remains allowed because the repository currently
has one maintainer; this prevents deployment lockout while retaining an explicit
approval gate. The environment-secret inventory was empty at verification time;
PyPI uses OIDC trusted publishing. `staging` MUST remain absent. `copilot` is the
agent-runtime environment (`GH-ENV-003`): required reviewer `@SatoryKono`, custom
branch policy `copilot/**` only, zero environment secrets, no tracked workflow
`environment: copilot`. It MUST NOT be added to `protected_environments` and MUST
NOT receive GHCR/PyPI/OIDC secrets. `#10311` DELETE is superseded; do not recreate
`copilot` as a write-capable **publish** stub. Environment secrets,
if later added to the publish environments above, must be scoped/rotated and
never echoed in logs.

`contract-tests.yml` keeps `contents: read` as the workflow baseline and grants
`issues: write` only to the live contract-test job that creates a failure issue.

### Concurrency

All PR-triggered workflows use concurrency groups to cancel outdated runs:

```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.sha }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
```

Retained push workflow definitions on `main` (Tests, Lint and Architecture Gates, CodeQL)
MUST NOT share a ref-wide group. Queued runs for an older SHA are otherwise
discarded when a newer `main` SHA arrives, even with `cancel-in-progress: false`.
Those three workflows use:

```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.sha }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
```

______________________________________________________________________

## Quick Reference

### For Contributors

1. Fork/branch from `main`
1. Follow Conventional Commits
1. Ensure all CI checks pass
1. Request review (auto-assigned via CODEOWNERS)
1. Squash-merge after approval

### For Maintainers

1. Review CODEOWNERS paths on PRs
1. Triage Dependabot PRs weekly
1. Monitor monthly contract test results
1. Check mutation testing reports for domain coverage
1. Create releases via GitHub Releases UI

______________________________________________________________________

*See also: [CONTRIBUTING.md](https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/.github/CONTRIBUTING.md) | [SECURITY.md](https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/.github/SECURITY.md) | [RULES.md](../RULES.md)*


### Historical main rulesets snapshot (2026-09-10; #10267)

This dated snapshot is historical; the current SSOT is §3 above. At that time,
ruleset `main` (13643213) was **`enforcement: active`** and companion
`root-hygiene-required-check` (15730586) was **`enforcement: disabled`**.
Applied rules on `refs/heads/main` came only from `13643213`. Closed
`#9975` / `#9979` preceded the activation in [#10267](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/10267).

Historical GET `2026-09-10T02:53:01+03:00`:

- `13643213` `main`: `enforcement: active` (required check `[pr-gate-complete]`,
  `strict_required_status_checks_policy: true`, `required_approving_review_count: 0`).
- `15730586` `root-hygiene-required-check`: `enforcement: disabled` (stored checks
  `[checks-complete, root-hygiene]`; no PUT in #10267).
- No bypass actors (`current_user_can_bypass: never`).

The historical rollback payload was
`reports/governance/ruleset-10267-rollback-13643213.json`; it is not a rollback
plan for the 2026-10-16 ruleset state. Historical tracking: #10267,
Scorecard #1272 (BranchProtection), #1295 (CodeReview), #1296 (CIIBestPractices).

### Quarterly Read-Only Review Runbook (read-only, no mutations)

Owner: @SatoryKono · Cadence: first UTC day of January, April, July and
October via `nightly.yml`, plus a manual review after settings migrations.
Verify completion within five days of the scheduled date. Check the actual
review job, not the overall Nightly conclusion or the reusable workflow's
standalone history. Retain JSON and Markdown evidence with the review record
before Actions artifacts expire after 30 days (`automation_mutated_github:false`).

Checklist (read-only `GET`, `--paginate` where paginated, no `PUT/PATCH/POST/DELETE`):
`GET /repos/{owner}/{repo}/rulesets?per_page=100&includes_parents=true` (follow `Link` until absent; do not assume the two historical ids are the full list) → `GET /rulesets/{id}` for every returned id → record enforcement and stored contexts separately, including ids that do not target `main` → `GET /rules/branches/main` → `GET /branches/main/protection` (HTTP 404 `Branch not protected` is an answered empty classic protection, not an unknown failure) → `GET /code-scanning/alerts?per_page=100` → `GET /labels?per_page=100 --paginate` (record the current label count) → `GET /repos/{repo} --jq '{has_wiki,default_branch}'`. A stored `ci/circleci:*` context on a disabled ruleset is not active CircleCI protection and is not GitHub Actions enforcement. Compare the result with §3; do not expect `enforcement: active` unless that GET shows it.
Escalation: drift → open/update governance issue (high-risk → Security lane/Release engineering day of review); do not expand token scopes.
Verification (no token, dry-run): `pytest tests/architecture/test_github_governance_review.py` (read-only command shapes, `workflow_dispatch` and quarterly `nightly.yml` delegation).

### Evidence (2026-08-28)

```json
{
  "name": "root-hygiene-required-check",
  "enforcement": "active"
}
```

### Evidence (2026-08-30)

```json
{
  "name": "root-hygiene-required-check",
  "enforcement": "disabled"
}
```

### Evidence (2026-09-02) — live disabled + shadow aggregator

```json
{
  "rulesets": [
    {"id": 13643213, "name": "main", "enforcement": "disabled", "updated_at": "2026-09-02T09:24:27.854+03:00"},
    {"id": 15730586, "name": "root-hygiene-required-check", "enforcement": "disabled", "updated_at": "2026-09-02T09:41:27.708+03:00"}
  ],
  "required_status_checks": ["checks-complete", "root-hygiene"],
  "aggregator_shadow": {"context": "pr-gate-complete", "workflow": ".github/workflows/pr-required.yml", "materializes_on": "every pull_request targeting main", "enforcement": "not shadow-validated", "catalog": "configs/quality/github_required_checks.yaml"}
}
```

The #10267 rollback payload was historical. Use the fresh-snapshot procedure
in §3 for a current rollback.

### Evidence (2026-09-10) — pre-PUT disabled; #9979 closed ≠ enforcement

```json
{
  "captured_at": "2026-09-10T00:00:00Z",
  "source": "GET /repos/SatoryKono/BioactivityDataAcquisition/rulesets/{id} and GET .../rules/branches/main and GET .../actions/workflows",
  "rulesets": [
    {"id": 13643213, "name": "main", "enforcement": "disabled", "updated_at": "2026-09-02T09:24:27.854+03:00"},
    {"id": 15730586, "name": "root-hygiene-required-check", "enforcement": "disabled", "updated_at": "2026-09-02T09:41:27.708+03:00"}
  ],
  "applied_rules_main": [],
  "stored_required_status_checks": ["checks-complete", "root-hygiene"],
  "aggregator_shadow": {"context": "pr-gate-complete", "enforcement": "not GitHub-required"},
  "workflows_api_total_count": 77,
  "tracked_workflow_yml": 48,
  "closed_issues_do_not_restore_enforcement": [9975, 9979],
  "activation_issue": 10267
}
```

### Evidence (2026-09-10) — post-PUT #10267

```json
{
  "captured_at": "2026-09-09T23:53:01Z",
  "source": "PUT /repos/SatoryKono/BioactivityDataAcquisition/rulesets/13643213 then GET rulesets/{id} and GET .../rules/branches/main",
  "put_updated_at": "2026-09-10T02:53:01.264+03:00",
  "rulesets": [
    {
      "id": 13643213,
      "name": "main",
      "enforcement": "active",
      "updated_at": "2026-09-10T02:53:01.264+03:00",
      "required_status_checks": ["pr-gate-complete"],
      "required_approving_review_count": 0,
      "bypass_actors": []
    },
    {
      "id": 15730586,
      "name": "root-hygiene-required-check",
      "enforcement": "disabled",
      "updated_at": "2026-09-02T09:41:27.708+03:00"
    }
  ],
  "applied_required_status_checks": ["pr-gate-complete"],
  "current_user_can_bypass": "never",
  "rollback": "reports/governance/ruleset-10267-rollback-13643213.json"
}
```

### Evidence (2026-08-31)

```json
{
  "name": "root-hygiene-required-check",
  "enforcement": "active",
  "bypass_actors": [],
  "current_user_can_bypass": "never",
  "required_status_checks": ["checks-complete", "root-hygiene"]
}
```

Merge-block proof: `PUT /repos/SatoryKono/BioactivityDataAcquisition/pulls/9895/merge` returned HTTP 405 `Required status check "checks-complete" is expected.` while ruleset 15730586 was `active`.

### Evidence (2026-09-01)

```json
{
  "rulesets": [
    {
      "id": 15730586,
      "name": "root-hygiene-required-check",
      "enforcement": "active",
      "strict_required_status_checks_policy": true,
      "required_status_checks": ["checks-complete", "root-hygiene"],
      "bypass_actors": []
    },
    {
      "id": 13643213,
      "name": "main",
      "enforcement": "active",
      "include": ["refs/heads/main"],
      "rules": ["deletion", "non_fast_forward"],
      "bypass_actors": []
    }
  ]
}
```

### Migration notes (1.2.2)

- Changed `root-hygiene-required-check` from defined-only, disabled enforcement
  to active GitHub enforcement on `refs/heads/main`.
- Preserved the required contexts `checks-complete` and `root-hygiene` and
  disabled the legacy `main` ruleset.
- Related decision context: [ADR-047: Workflow Control Plane for Declarative
  Workflows](../../02-architecture/decisions/ADR-047-workflow-control-plane.md).

### Migration notes (1.2.3)

- Re-verified live API state on `2026-08-30`: both `root-hygiene-required-check`
  (15730586) and legacy `main` (13643213) have `enforcement: disabled`.
- Policy SSOT now matches that live state. Workflows still emit
  `checks-complete` and `root-hygiene`; they are not GitHub-required while the
  ruleset is disabled.

### Migration notes (1.2.4)

- Documented residual OSV exception #9853 (expiry 2026-11-30) for mermaid-cli
  puppeteer, Grafana plugins, and `PYSEC-2026-3721` / `CVE-2026-3219`.
- Scorecard Vulnerabilities check #1294 stays undismissed; `osv-scanner.toml`
  remains forbidden.

### Migration notes (1.2.5)

- #9853 closeout: residual OSV exception was accepted. Re-triage moved to #9859.
  The original 2026-11-30 deadline was extended to 2026-12-15 under #13605 and to 2027-01-05 under #14441. CI fails closed after the new deadline
  (`test_residual_osv_exception_has_not_expired`). Scorecard #1294 remains
  undismissed.

### Migration notes (1.2.6)

- #9859 re-triage: `pip==26.2.1` remediates `PYSEC-2026-3721` / `CVE-2026-3219`;
  `pip-audit --strict` no longer uses `--ignore-vuln`. Mermaid-cli 10.6.1
  vendored `extract-zip` 2.0.2 and Grafana qualification require re-triage by
  2027-01-05 under #14441. Scorecard #1294 stays undismissed.

### Migration notes (1.2.7)

- #9800 closeout: ruleset `15730586` `root-hygiene-required-check` is `active`
  on `refs/heads/main` with required contexts `checks-complete` and
  `root-hygiene`, no bypass actors. Rollback remains `enforcement=disabled`.

### Migration notes (1.2.8)

- Scorecard #1272 partial remediation: activated ruleset `13643213` on
  `refs/heads/main` with only deletion and non-fast-forward protection.
- Enabled strict up-to-date policy for the existing required contexts in
  ruleset `15730586`; no bypass actors were added.
- Scorecard #1295 stays open because the live repository has one direct
  collaborator and an independent-approval rule would deadlock maintenance.

### Migration notes (1.2.9)

- #9975 repo-side cutover: `pr-gate-complete` now materializes on every pull
  request targeting `main` and owns one reusable invocation per catalog gate.
- Direct PR triggers were removed from the twelve called leaf workflows in the
  same change; their push, schedule, and manual triggers remain intact. Reusable
  concurrency groups use owner-specific prefixes because `github.workflow`
  resolves to the common caller name inside called workflows.
- The coordinator uses exact-head classification, explicit SHA-bound N/A
  evidence, and fail-closed aggregation. Rulesets remain unchanged and disabled;
  #9979 still requires five-class shadow evidence, 20 unambiguous runs, timing
  confirmation from streams 1 and 3, and separate owner approval.

### Migration notes (1.2.11)

- Live GET on `2026-09-03` reconfirmed both rulesets `disabled` and an empty
  applied-rules list for `refs/heads/main`. Policy text no longer claims the
  companion `main` ruleset is active or that it stores only `deletion` and
  `non_fast_forward`.
- `pr-gate-complete` remains shadow evidence for #9975. #9979 must not mutate
  rulesets until the aggregator is proven on a fresh exact SHA.

### Migration notes (1.2.12)

- #10264: `allowed_actions` is `selected` (GitHub-owned plus third-party
  `ALLOWED_USES` patterns), unused `copilot`/`staging` environments are
  removed, and SHA-pin remains required. Non-provider secret patterns stay
  disabled. `secret_scanning_validity_checks` is required by
  `GH-SECRET-002`; the REST PATCH is a no-op on this user-owned repository
  and must be enabled in the GitHub UI. Auto-merge still depends on #10267
  for required checks.
- #10283 / #10263: mapped GitHub live `active` vs `keep-disabled` lanes and
  restored PR-gate reusable owners `docs.yml` and `compiled-artifacts-block.yml`.
- #10268: RF-008 / quarterly checklist now match live GET `2026-09-10`
  (`enforcement: disabled`, applied rules `[]`). Closing `#9979` does not
  restore a merge wall. Activation remains #10267. `GH-RULESET-001.known_issue`
  points at #10267. Workflow inventory distinguishes 48 tracked files from
  GitHub API `total_count` 77.

### Migration notes (1.2.13)

- #10267: owner-approved PUT activated ruleset `13643213` `main` on
  `refs/heads/main` with required context exactly `pr-gate-complete`,
  `strict_required_status_checks_policy: true`, `required_approving_review_count: 0`,
  and no bypass actors. Companion `15730586` stayed `disabled` (no PUT).
- Rollback payload: `reports/governance/ruleset-10267-rollback-13643213.json`.
- Auto-merge may remain enabled now that a required check is applied.
- `GH-RULESET-001.known_issue` returns to `null` because an active ruleset exists.
- Scorecard #1295 stays open (solo-maintainer; independent approval would deadlock).

### Migration notes (1.2.14)

- Remaining operator SSOT after the #10267 PUT now matches live GET:
  `ci-workflow-map.md` records `pr-gate-complete` as the GitHub required
  context; `allow_auto_merge` is no longer gated on a future activation.
- Closeout GET `2026-09-10` reconfirmed `13643213` `active` (updated
  `2026-09-10T02:53:01+03:00`) and `15730586` `disabled` (no second PUT).
- Evidence: `reports/governance/ruleset-10267-closeout-get-2026-09-10.json`.

### Migration notes (1.2.15)

- OPT-20260910 loaders: do not copy PAT into `GITHUB_TOKEN` (#10298). GitHub MCP
  daily transport XOR `:8820` vs stdio (#10299).
- Live GET `2026-09-10` (this change): `13643213` still `enforcement: active`
  with required context `pr-gate-complete`; `15730586` still `disabled`. No PUT.
- `GH-SECRET-002.known_issue: 10310` while validity checks stay `disabled` (UI).
- `GH-ENV-002.known_issue: 10311` while unused environment `copilot` is present
  (DELETE only after explicit owner phrase).

### Migration notes (1.2.16)

- #10311: DELETE unused environment `copilot` after owner closeout request
  (`2026-09-10`). Live GET: only `ghcr-publish`, `observability-render-host`,
  `pypi`, `testpypi`. `GH-ENV-002.known_issue: null`.
- #10310: validity checks remain `disabled`. GitHub Secret Protection /
  Team|Enterprise is required; PATCH stays a no-op on this user-owned public
  repo. Do not git-claim `enabled`. `GH-SECRET-002.known_issue: 10310`.

### Migration notes (1.2.17)

- #10371 / #10373: `copilot` is an agent-runtime environment, not unused.
  `unused_environments` is only `staging`. New control `GH-ENV-003`
  (`agent_runtime_environment_protected`): env exists, required reviewers,
  custom branch policy `copilot/**`, zero environment secrets, disjoint from
  `protected_environments`. `#10311` DELETE superseded. Live GET `2026-09-11`.
- Operator runbook: [`github-copilot-coding-agent.md`](../../05-operations/runbooks/github-copilot-coding-agent.md).

### Migration notes (1.2.18)

- #13180 / #13181: `picomatch` `GHSA-fc5q-39xc-vjpf` remediated without an
  OSV-gate allowlist (AGENTS.md forbids growing exemptions). Local backport
  `4.0.8-bioetl.17` from upstream `4.0.7` + micromatch/picomatch#194 plus BioETL
  fail-closed ASCII-word + nest-bound + outer-quantifier guard (closes nested/alternation/bracket ReDoS incl. `+(@(+(a)))` / `+(a|[a]a)` / `+((a|aa))`) lands
  in `.github/tooling/picomatch-backport` (tarball-only) and is forced through
  npm `overrides` for jscpd + Grafana plugins. Scorecard #1294 stays
  undismissed; no `osv-scanner.toml`. Fail-closed archive binding:
  `tests/architecture/test_picomatch_backport.py`.
