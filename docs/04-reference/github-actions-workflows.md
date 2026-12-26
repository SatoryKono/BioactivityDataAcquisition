______________________________________________________________________

Version: 1.0.8
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-11-17'

______________________________________________________________________

# GitHub Actions Workflow Inventory

## Current migration status

The pull-request coordinator runs in GitHub Actions (`.github/workflows/pr-required.yml`). On the 2026-10-16 read-only GET, rulesets `13643213` and `15730586` are `enforcement: disabled`, so a successful `pr-gate-complete` does not by itself block merge. The tables below retain the historical inventory and API-state snapshot; `active` in a historical row does not mean that workflow currently runs.
<!-- policy-anchor:deployment-provider --> `deployment.provider=github_actions`. <!-- policy-anchor:ruleset-enforcement-mode --> Ruleset `13643213` is `enforcement: active` (GET 2026-11-06); rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0). <!-- policy-anchor:stored-ruleset-contexts --> The active rule requires `pr-gate-complete` (GET 2026-11-06); the rule binds this context to GitHub Actions App 15368 (integration_id=15368). <!-- policy-anchor:target-gha-context --> `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02. <!-- policy-anchor:enforcement-verified-date --> `2026-10-09` is not proof of active merge protection. <!-- policy-anchor:merge-block --> A successful `pr-gate-complete` does not by itself block merge; the active server rule requires it. An offline catalog match does not confirm live server rulesets. Positive/negative merge acceptance was not run in this audit.
CodeQL is excluded from required checks (#11929). Its workflow definition remains
until retirement (#11930); optional analysis is a separate decision. Trivy and
Scorecard SARIF upload functions must survive migration even though the old upload
transport uses `github/codeql-action/upload-sarif`.

CodeQL runs through `workflow_call` from Monday Nightly and `workflow_dispatch`
on the selected ref. Direct push and schedule triggers were removed in #12127;
manual dispatch was added in #12974. Nightly also checks daily that the latest
CodeQL analysis on `main` is no more than seven days old.

## Purpose

This page is the canonical published inventory of the **63** live GitHub Actions
workflow files tracked under `.github/workflows/` on the default branch.
The count is derived from those tracked `*.yml` files; it is not a separately
maintained target and it is **not** equal to the GitHub Actions API
`total_count`. Do not claim that 50 equals every workflow object GitHub returns.

Live GET `2026-09-17`: API `total_count` is **79**.

| Bucket | Count | Meaning |
| --- | --- | --- |
| Tracked `.github/workflows/*.yml` | 63 | Canonical inventory on `main`; this page |
| GitHub-hosted `dynamic/**` | 10 | Dependabot, CodeQL default, agent reviewers; not PR gates |
| GitHub-only orphan temp/codex IDs | 16 | Files left `main`; `disabled_manually` after #10265 |
| GitHub-only residual deleted files | 3 | Former tracked workflows; `disabled_manually`; not gates |
| API `total_count` | 79 | 50 + 10 + 16 + 3 (snapshot before `no-partial-tree-commits.yml`) |

GitHub live `state` in the tables below is the Actions UI/API value
(`active` or `disabled_manually`) after the #10263 map. Every tracked canonical
file has a Decision of `active` or `keep-disabled`. Retired files are not part
of this inventory.

Use it when you need to answer:

- which workflow file owns a given CI, nightly, release, or governance lane;
- whether a workflow is PR-facing, scheduled, or reusable-only;
- whether the GitHub UI lane is live (`active`) or intentionally
  `keep-disabled`.

## Source Of Truth

- Workflow files: `.github/workflows/*.yml`
- Governance policy: `docs/00-project/governance/05-github-policy.md`
- Syntax and policy guards: `tests/architecture/test_workflow_yaml_syntax.py`
  plus the workflow-specific architecture tests under `tests/architecture/`
- Inventory parity guard:
  `tests/architecture/test_check_doc_links_guardrails.py::test_github_actions_workflow_inventory_matches_live_repo`
- Disabled-map guard: `tests/architecture/test_gha_disabled_map_10263.py`
- Focused local parity command:
  `python -m scripts.docs check-links --workflow-inventory`

## Classification

GitHub live state snapshot: GET `2026-09-09`, then `docs.yml` and
`compiled-artifacts-block.yml` re-enabled the same day as PR-gate reusable
owners (#10263). Do not re-enable other disabled canonical lanes without a
new spend/safety decision. The two memory workflows were observed `active`
by API on 2026-11-27, but have only `workflow_dispatch` triggers. CircleCI is
retired; a current schedule owner and automatic execution are not established
(#13421).

### PR / push verification workflows

| File | Workflow name | Triggers | GitHub live state | Decision | Primary purpose |
| --- | --- | --- | --- | --- | --- |
| `branch-hygiene.yml` | `Branch Hygiene` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Validates PR branch names and generates the periodic branch-cleanup inventory |
| `chembl-baseline-smoke.yml` | `ChemblBaseline Smoke` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | ChEMBL baseline smoke and reconciliation checks |
| `commit-lint.yml` | `Commit Lint` | `workflow_call` | `active` | `active` | Conventional-commit policy gate |
| `compiled-artifacts-block.yml` | `Block Compiled Python Artifacts` | `workflow_call` | `active` | `active` | Blocks checked-in `.pyc` and similar compiled artifacts; re-enabled #10263 as `pr-required.yml` owner |
| `consolidation-gates.yml` | `consolidation-gates` | `workflow_dispatch` | `active` | `active` | Merge-campaign quality/architecture gate |
| `contract-governance-fast-check.yml` | `Contract Governance Fast Check` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Fast contract-registry and schema governance checks |
| `dashboard-adaptive-profile.yml` | `Dashboard adaptive profile` | `push`, `pull_request`, `workflow_dispatch` | `active` | `active` | Path-filtered adaptive profile provenance and scenes-parity ledger gate (F-01); generates gitignored reports copy and checks tracked ledger without rewrite |
| `dashboard-first-window-noscroll.yml` | `Dashboard first-window no-scroll` | `workflow_dispatch` | `active` | `active` | First-window no-scroll gate for all seven shipped dashboard UIDs (DASH-FIT-004) |
| `docs.yml` | `Docs & Diagrams` | `workflow_call` | `active` | `active` | Docs governance, MkDocs validation, Mermaid validation, diagram drift; re-enabled #10263 as `pr-required.yml` owner |
| `duplication-complexity.yml` | `Duplication and Complexity Checks` | `workflow_call` | `active` | `active` | Duplication, constructor-args, and complexity gates |
| `e2e-matrix-health.yml` | `E2E Matrix Health` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Blocking and nightly E2E matrix smoke lanes |
| `import-linter.yml` | `Lint and Architecture Gates` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Ruff/import-linter/architecture fast gates |
| `main-ghcr-publish.yml` | `Main GHCR Publish` | `workflow_run` | `active` | `active` | After a successful Main Integrity push on main, publish the scanned image for current HEAD through `ghcr-publish` when no other publish run is waiting or pending |
| `main-integrity.yml` | `Main Integrity` | `push`, `workflow_dispatch` | `active` | `active` | Post-merge smoke, root hygiene, and Docker validation through `docker-complete` |
| `no-partial-tree-commits.yml` | `No partial-tree commits` | `pull_request_target`, `push`, `workflow_dispatch` | `active` | `active` | Trusted-base checker inspects candidate history without executing candidate code; required-status deployment must be verified separately (#13037) |
| `opencode-pr-review.yml` | `opencode-pr-review` | `workflow_dispatch` | `active` | `active` | Dispatch-only stub (#11012); remote OpenCode installer removed until a digest pin exists |
| `opencode-triage.yml` | `opencode-triage` | `workflow_dispatch` | `active` | `active` | Dispatch-only stub (#11012); remote OpenCode installer removed until a digest pin exists |
| `pr-required.yml` | `PR Gate Complete` | `pull_request`, `workflow_dispatch` | `active` | `active` | Always-materialized fail-closed coordinator; job `pr-gate-complete` is required by ruleset 13643213 (`enforcement: active`, GET 2026-11-06) |
| `port-contracts.yml` | `Port Contract Tests` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Port-protocol and hypothesis contract tests |
| `provider-contract-drift.yml` | `Provider Contract Drift` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Provider contract replay/drift gate |
| `router-v7-bridge.yml` | `Router 7 bridge candidate` | `workflow_dispatch` | `active` | `active` | Path-filtered migration candidate tests, browser build, and dependency audit; host acceptance remains separate |
| `rf002-toolkit-pilot.yml` | `RF-002 toolkit consumer` | `pull_request` | `active` | `active` | Builds the pinned toolkit wheel and tests BioETL facades on Ubuntu and Windows when consumer paths change |
| `root-hygiene.yml` | `Root Hygiene` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Root-surface cleanliness and governance checks |
| `schema-governance.yml` | `Schema Governance` | `workflow_call` | `active` | `active` | Generated artifacts, schema parity, schema drift |
| `codeql.yml` | `CodeQL` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Advanced Python CodeQL SAST; default setup off. Monday Nightly still calls it; dispatch scans the selected ref without waiting for Monday |
| `dependency-review.yml` | `Dependency review` | `workflow_dispatch` | `active` | `active` | Dispatch-only; missing base/head refs prevent a successful manual run. PR-time HIGH/CRITICAL dependency review in `runtime` scope runs in `pr-required.yml` / `fast-governance` |
| `security.yml` | `Security Scans` | `workflow_call` | `active` | `active` | Secrets, pip-audit, Bandit, Gitleaks, OSV-Scanner |
| `zizmor.yml` | `zizmor` | `workflow_call`, `workflow_dispatch` | `active` | `active` | High-confidence GitHub Actions YAML audit |
| `semantic-governance.yml` | `Semantic Pipeline Governance` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Semantic pipeline contract/policy governance |
| `skills-consistency.yml` | `Skills Consistency` | `push`, `pull_request`, `workflow_dispatch` | `active` | `active` | Path-filtered local skill mirrors plus Codex–Junie runtime parity |
| `architecture-timing-pilot.yml` | `Architecture timing pilot` | `workflow_dispatch` | `active` | `active` | After registration (not yet checked live). Evidence only: compare Architecture schedules on one exact main SHA; not a PR gate |
| `stage0-cache-pair.yml` | `Stage 0 cache pair` | `push`, `workflow_dispatch` | `active` | `active` | Isolated mypy cache cold/warm measurement on Stage 0 evidence branches; measurement only, no production cache keys |
| `stage0-evidence-capture.yml` | `Stage 0 evidence capture` | `push` | `active` | `active` | Captures historical GitHub Actions and CircleCI evidence on workflow-file changes to Stage 0 evidence branches |
| `stage0-phase-profile.yml` | `Stage 0 phase profile` | `push`, `workflow_dispatch` | `active` | `active` | Measurement-only phase profiling on Stage 0 evidence branches |
| `stereochemistry-matrix.yml` | `Stereochemistry Matrix` | `pull_request`, `workflow_dispatch` | `active` | `active` | Base and chemistry platform acceptance, physical Delta rollback, and an approval-gated performance benchmark |
| `tests.yml` | `Tests` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Main test matrix, DQ gates, coverage, telemetry, control-plane E2E. Manual runs check generated artifacts by default. |
| `type-checking-cold.yml` | `Type Checking (Strict Cold Control)` | `schedule`, `workflow_dispatch` | `active` | `active` | Strict mypy cold control without cache |
| `type-checking.yml` | `Type Checking (Strict)` | `workflow_call`, `push`, `workflow_dispatch` | `active` | `active` | Strict mypy lane; push to `main` saves the incremental cache |
| `validate-vendored-mermaid-assets.yml` | `Validate vendored Mermaid assets` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Vendored Mermaid asset presence check |
| `coderabbit.yml` | `CodeRabbit` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | CodeRabbit CLI automated code review |

| `runtime-acceptance-12553.yml` | `Runtime acceptance 12553 exact head` | `push`, `workflow_dispatch` | `active` | `active` | Exact-head owning-suite evidence for #12553; output outside checkout, artifact SHA in name; retire after acceptance |

### Scheduled / periodic workflows

| File | Workflow name | Triggers | GitHub live state | Decision | Primary purpose |
| --- | --- | --- | --- | --- | --- |
| `architecture-docs-nightly.yml` | `Architecture Docs Nightly` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Regenerates architecture dependency-doc artifacts |
| `architecture.yml` | `Architecture Metrics` | `workflow_dispatch` | `active` | `active` | Heavy architecture metrics and periodic boundary baselines |
| `contract-tests.yml` | `Monthly Contract Tests` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Live API lane stays local; schedule removed (#11190) |
| `diagram-nightly.yml` | `Diagram Nightly Regression` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Nightly canary and phase2 stay off; PR lint is docs.yml (#11196) |
| `docs-kpi-weekly.yml` | `Docs KPI Weekly` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Manual workflow_dispatch docs KPI: runtime-mirror and freshness drift, then check-kpi. No schedule |
| `github-settings-quarterly-review.yml` | `Quarterly GitHub Settings Review` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Read-only quarterly GitHub settings review delegated by `nightly.yml` |
| `memory-freshness.yml` | `Memory freshness` | `workflow_dispatch` | `active` | `active` | Manual repository memory freshness and contract checks; automatic PR coverage is not established |
| `memory-retention.yml` | `Memory Retention Policy` | `workflow_dispatch` | `active` | `active` | Manual non-destructive episodic-memory retention policy check |
| `mutation-testing.yml` | `Mutation Testing` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Sole Sunday mutation owner (#10263 exception); push and pull_request stay off |
| `nightly.yml` | `Nightly` | `schedule`, `workflow_dispatch` | `active` | `active` | Daily 03:00 UTC, including tests, E2E, duplication, import-linter, and generated artifacts. Security and zizmor stay daily. CodeQL and branch hygiene stay Monday. Mutation stays Sunday. Scorecard runs separately on Mondays at 03:17 UTC. Select `scorecard_only` on the default branch for an independent rescan. The default manual run keeps the full daily checks |
| `nightly-replay-parity.yml` | `nightly-replay-parity` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Replay/determinism parity validation |
| `performance-nightly.yml` | `Performance Nightly` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Performance-regression gate |
| `pr-hygiene.yml` | `PR Hygiene` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Stale report-noise draft PR cleanup under repository hygiene policy |
| `quality-debt-weekly.yml` | `Quality Debt Weekly` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Weekly quality-debt scorecard/report lane |
| `scorecard.yml` | `OpenSSF Scorecard` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Weekly non-blocking OpenSSF Scorecard baseline |
| `stale.yml` | `Stale` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Issue/PR staleness automation |
| `vacuum.yml` | `Weekly VACUUM` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Schedule removed; local vacuum only (#11189) |

### Release, packaging, and repository automation

| File | Workflow name | Triggers | GitHub live state | Decision | Primary purpose |
| --- | --- | --- | --- | --- | --- |
| `dashboard-render-host.yml` | `Dashboard render release evidence (host-only)` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Dashboard rendering and release evidence generation on self-hosted runner |
| `docker.yml` | `Docker Build & Compose Validation` | `workflow_call`, `workflow_dispatch` | `active` | `active` | Validation only. Checkout is `github.sha`. `main-integrity.yml` calls this workflow and stops at `docker-complete`. Pull requests use `docker-lane` |
| `docker-publish.yml` | `Docker GHCR Publish` | `workflow_call` | `active` | `active` | No-checkout GHCR promotion of the already scanned image. `main-ghcr-publish.yml` calls it with `source-sha` and `artifact-run-id`. The gate skips the environment request for a stale SHA or while another publish run is waiting or pending |
| `labeler.yml` | `Labeler` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | Applies repository labels to PRs |
| `release.yml` | `Release` | `workflow_dispatch` | `disabled_manually` | `keep-disabled` | GitHub API GET 2026-12-08 confirms the keep-disabled policy from #11182. The workflow has no automatic release trigger and no production publication path. |

### Reusable / compatibility-only helpers

| File | Workflow name | Triggers | GitHub live state | Decision | Current status |
| --- | --- | --- | --- | --- | --- |

## Keep-disabled reasons (#10263)

These lanes stay `disabled_manually` until a later measured decision. Do not
enable heavy nightlies without Actions spend evidence. Do not reopen #9975 or
#9979.

| File | Why keep-disabled |
| --- | --- |
| `architecture-docs-nightly.yml` | Optional nightly doc regen; overlap with `docs.yml` and `architecture.yml`; no spend measurement |
| `chembl-baseline-smoke.yml` | Optional smoke; not a `pr-required.yml` owner |
| `coderabbit.yml` | Third-party CLI review; extra Actions spend |
| `contract-governance-fast-check.yml` | Overlaps `schema-governance.yml`; not a `pr-required.yml` owner |
| `contract-tests.yml` | KEEP-DISABLED live-API lane. `workflow_dispatch` only; schedule removed (#11190). Do not add a cron |
| `dashboard-render-host.yml` | Self-hosted dispatch-only; enable only when the observability host is required |
| `diagram-nightly.yml` | Nightly canary and full-corpus phase2. Actions billing will not return. PR diagram lint stays in `docs.yml` (#11196) |
| `docs-kpi-weekly.yml` | Optional manual KPI (`workflow_dispatch` only). Do not add a cron or change KPI thresholds to justify enable |
| `labeler.yml` | `pull_request_target`; re-enable only after live GitHub labels match `.github/labeler.yml` and `docs/00-project/governance/github-label-taxonomy.md` |
| `nightly-replay-parity.yml` | Heavy nightly replay; extra spend |
| `performance-nightly.yml` | Heavy nightly benchmarks; extra spend |
| `port-contracts.yml` | Supporting contracts lane; not invoked by `pr-required.yml` |
| `pr-hygiene.yml` | Depends on the `stale` label from `stale.yml`; keep both disabled together |
| `provider-contract-drift.yml` | Optional drift lane; not a `pr-required.yml` owner |
| `quality-debt-weekly.yml` | Optional weekly scorecard; do not raise debt budgets to justify enable |
| `release.yml` | Keep-disabled policy from #11182. GitHub API GET 2026-12-08 confirms `disabled_manually`. A new owner decision is required before enabling or dispatching it. |
| `semantic-governance.yml` | Overlaps schema/docs governance; not a `pr-required.yml` owner |
| `stale.yml` | YAML 14/7 PR stale/close contradicts `.github/PULL_REQUEST_HYGIENE.md` (21 days, draft + report-noise only). Do not enable until days/exemptions match that policy. Do not weaken stale to close non-draft engineering PRs. |
| `vacuum.yml` | Optional Delta VACUUM. Schedule removed; run locally (#11189) |
| `validate-vendored-mermaid-assets.yml` | Covered by `docs.yml` Mermaid jobs when that owner is active |

## Quick Routing

Route only to **active** GitHub lanes. Keep-disabled files above do not run.

| Need | Start with |
| --- | --- |
| Main PR required-check coordinator | `pr-required.yml` |
| Test matrix owner | `tests.yml` |
| Weekly mutation (Sunday 00:00 UTC) | `mutation-testing.yml` |
| Docs, MkDocs, Mermaid, diagram drift | `docs.yml` |
| Adaptive profile + scenes-parity provenance (F-01) | `dashboard-adaptive-profile.yml` |
| Dashboard first-window no-scroll (DASH-FIT-004) | `dashboard-first-window-noscroll.yml` |
| Schema and generated-artifact drift | `schema-governance.yml` |
| Security scans | `security.yml` |
| Dependency review | `pr-required.yml` / `fast-governance` for PRs; `dependency-review.yml` is dispatch-only but lacks required base/head refs |
| CodeQL Python SAST | `codeql.yml` |
| OpenSSF Scorecard | `scorecard.yml` |
| zizmor Actions audit | `zizmor.yml` |
| PR branch naming and cleanup inventory | `branch-hygiene.yml` |
| Compiled artifact block | `compiled-artifacts-block.yml` |

## Boundary Notes

- This inventory is descriptive; branch protection and required-check policy
  still live in the GitHub governance docs and repository settings.
- The two deprecated reusable setup workflows are retired by maintainer
  decision. Use the `setup-python-uv` and `setup-mermaid` composite actions
  in `.github/actions/`. Prior versions remain in Git history.
- YAML `on.schedule` on a `keep-disabled` workflow is a cadence claim only; it
  does **not** run while GitHub `state` is `disabled_manually`.
- `mutation-testing.yml` is the #10263 exception: GitHub `state` is `active`,
  and `nightly.yml` calls it on Sundays. CircleCI is retired, not a manual
  backup; no equivalent replacement backup is established here.
- If a workflow file is added, removed, renamed, or materially repurposed,
  update this page together with any workflow-specific governance docs. The
  focused parity command above must report neither missing nor extra workflow
  files.

## Self-hosted runner isolation (`dashboard-render-host.yml`)

Host-only Grafana render evidence runs on a dedicated self-hosted runner
label set: `[self-hosted, bioetl-observability]`. The workflow remains
`keep-disabled` (#10263) until an operator explicitly needs host render
evidence.

| Control | Requirement |
| --- | --- |
| Trigger | **`workflow_dispatch` only** — never add `pull_request` / `pull_request_target` |
| Permissions | Workflow `contents: read` only |
| Secrets | `GRAFANA_USERNAME` / `GRAFANA_PASSWORD` injected only into the host job env |
| Code | Checkout of the **selected ref** at dispatch time (trusted operators) |
| Host | Runner must be isolated from general CI (dedicated host/VM, no shared untrusted PR jobs) |
| Dispatch ACL | Restrict who may run workflow_dispatch via GitHub org/repo roles |
| Residual risk | Host compromise can expose Grafana credentials; prefer short-lived tokens when available |

Do **not** expand this workflow to untrusted PR code paths. Operator checklist:
`docs/05-operations/runbooks/observability-checklist.md` (ownership
`@bioetl-observability`).

## GitHub-only orphan/disabled IDs

These workflow objects exist only on GitHub. They are not tracked under
`.github/workflows/` and are not canonical PR gates. After the files left
`main`, the objects stayed `active` and could still run from old SHAs. On
`2026-09-09` they were set to `disabled_manually`. Do not DELETE them from
this inventory, and do not re-enable them as required checks.

| Path | ID | State |
| --- | --- | --- |
| `.github/workflows/codex-baseline-diagnostic.yml` | 348464441 | `disabled_manually` |
| `.github/workflows/codex-ci-diagnostic.yml` | 348449565 | `disabled_manually` |
| `.github/workflows/codex-inventory-diagnostic.yml` | 348472435 | `disabled_manually` |
| `.github/workflows/codex-temp-coverage-inventory-diff.yml` | 349060658 | `disabled_manually` |
| `.github/workflows/codex-test-governance-refresh.yml` | 348870616 | `disabled_manually` |
| `.github/workflows/temp-trivy-artifact-diagnosis.yml` | 349397659 | `disabled_manually` |
| `.github/workflows/temporary-governance-artifact-9977.yml` | 349312647 | `disabled_manually` |
| `.github/workflows/temporary-governance-log-9977.yml` | 349328204 | `disabled_manually` |
| `.github/workflows/temporary-pr-10037-telemetry-refresh.yml` | 349405434 | `disabled_manually` |
| `.github/workflows/tmp-canonical-governance.yml` | 346434904 | `disabled_manually` |
| `.github/workflows/tmp-canonical-refresh.yml` | 346403953 | `disabled_manually` |
| `.github/workflows/tmp-canonical-test-governance.yml` | 346429358 | `disabled_manually` |
| `.github/workflows/tmp-final-pr9889-remote-baseline.yml` | 346596417 | `disabled_manually` |
| `.github/workflows/tmp-pr-9880-ci-repair.yml` | 346467453 | `disabled_manually` |
| `.github/workflows/tmp-pr-9889-final-governance.yml` | 346590707 | `disabled_manually` |
| `.github/workflows/tmp-remote-main-baseline-hashes.yml` | 349108333 | `disabled_manually` |

## GitHub-only residual deleted files

These objects still exist on GitHub after the YAML left `.github/workflows/`.
They are `disabled_manually` and MUST NOT be treated as canonical PR gates.

| Path | ID | State |
| --- | --- | --- |
| `.github/workflows/contract-snapshot-diff.yml` | 235363915 | `disabled_manually` |
| `.github/workflows/diagrams.yml` | 239669677 | `disabled_manually` |
| `.github/workflows/schema-drift-check.yml` | 235364479 | `disabled_manually` |

## GitHub-hosted dynamic workflows

Hosted `dynamic/**` objects count toward API `total_count`. They are not tracked
YAML and are not repository required-check owners.

| Path | ID | State |
| --- | --- | --- |
| `dynamic/agents/anthropic-code-agent` | 243971367 | `active` |
| `dynamic/agents/copilot-pull-request-reviewer` | 312611708 | `active` |
| `dynamic/agents/openai-code-agent` | 262875535 | `active` |
| `dynamic/anthropic-code-agent/claude` | 235054673 | `active` |
| `dynamic/copilot-pull-request-reviewer/copilot-pull-request-reviewer` | 215108871 | `active` |
| `dynamic/copilot-swe-agent/copilot` | 215109867 | `active` |
| `dynamic/dependabot/dependabot-updates` | 234158378 | `active` |
| `dynamic/dependabot/update-graph` | 344512696 | `active` |
| `dynamic/github-code-scanning/codeql` | 235193651 | `active` |
| `dynamic/openai-code-agent/codex` | 235140883 | `active` |

## Related References

- [GitHub Local Workflow](../03-guides/github-local-workflow.md)
- [Project Navigator](../00-project/00-map.md)
- [Workflow Catalog](workflow-catalog.md)
- [CI workflow map](../05-operations/ci-workflow-map.md)

## Nightly Actions health

The nightly `actions-health` job checks the previous 24 hours of Actions runs for
failed jobs with no steps and reports their run IDs in the job summary. Heavy
nightly jobs wait for the check to succeed. This signature is not specific to
billing, and a billing lock can also prevent the health job from starting;
monitor missing nightly runs independently. See the [Actions billing recovery
runbook](../05-operations/runbooks/actions-quota.md).

The check still fails on every other zero-step job. It skips a job only when
every non-empty check-run annotation is an environment-protection refusal
(`is not allowed to deploy` or `didn't satisfy other protection rules`), or
when the run path ends with `main-ghcr-publish.yml`, the job name is
`docker-push` or ends with `/ docker-push`, `runner_name` is missing or empty,
and those annotations contain no message. A billing annotation
(`account locked due to a billing issue`) remains a failure even beside an
environment-protection message. A job without a check-run id is not skipped.
An annotation API error fails the health job closed.

The default scan overlaps the reporting window by 24 hours and searches one
additional day for older runs, so adjacent scans can report the same failure.
Runs created more than 72 hours before a scan are outside its search window.
