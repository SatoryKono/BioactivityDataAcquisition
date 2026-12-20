______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- Release engineering
- Security lane
Priority: P2
Runtime profile: GitHub Copilot coding agent (cloud); local git + read-only `gh`.
Last verified: '2026-12-20'

______________________________________________________________________

# GitHub Copilot coding agent (operator)

## Trigger

- Start or review a cloud Copilot coding-agent task in
  `SatoryKono/BioactivityDataAcquisition`.
- Escalate `GH-ENV-003` drift (environment `copilot` missing, unprotected, wrong
  branch policy, or environment secrets present).
- Confirm a `copilot/**` pull request before squash-merge.

## Impact

An unprotected `copilot` environment or agent access to publish credentials can
turn a coding-agent session into a write-capable deploy surface. Policy treats
`copilot` as **agent-runtime**, not as `ghcr-publish` / `pypi` / `testpypi` /
`observability-render-host`.

## Preconditions

- Environment `copilot` exists and is protected (`GH-ENV-003`): required
  reviewer `@SatoryKono`, custom branch policy `copilot/**` only, zero
  environment secrets. `#10311` DELETE is superseded; do not delete this env
  to “fix” drift.
- `staging` remains absent (`GH-ENV-002`).
- Instructions: [`.github/copilot-instructions.md`](../../../.github/copilot-instructions.md).
  Do not copy `.codex/skills/**` or `.devin/skills/**` into `.github/prompts`.
- Use the GitHub Agents UI for manual profile selection. The 2026-09-12
  profile read is historical. Verify the active profile, permissions, and
  provider in the UI; do not infer them from a file or from the Codex Connector.
  The 2026-12-20 cloud-agent configuration read below does not select a profile.

## Procedure

### Start a coding-agent task

1. Open a scoped GitHub issue (docs-only or a single bounded code change).
1. Check that no other writer is working on the issue; keep one writing pilot
   session at a time. Select `bioetl-diagnose` (read-only, report, no PR) or
   `bioetl-implement` (all criteria of one approved issue, one branch, one PR).
   Profiles are manually selected from `.github/agents/` after the setup PR
   is merged. Do not use undocumented REST to select the profile.
1. Require branch prefix `copilot/<kebab>` (hygiene already allows `copilot/`).
1. Point the agent at `.github/copilot-instructions.md`. Do not paste secrets
   or root `.env` values into the prompt, MCP config, or environment `copilot`.

### MCP / firewall / internet

Live read 2026-12-20, `GET /repos/SatoryKono/BioactivityDataAcquisition/copilot/cloud-agent/configuration`
with `X-GitHub-Api-Version: 2026-03-10`:

- `mcp_configuration` is null. Keep the repository MCP configuration empty. Custom
  instructions stay in `.github/copilot-instructions.md`; do not duplicate the
  full profile in the Copilot settings pane.
- `custom_allowlist` is empty. `is_firewall_enabled` and
  `is_firewall_recommended_allowlist_enabled` are true. Do not add custom egress.
  The recommended allowlist is GitHub's dependency-download list, not a publish
  path.
- Enabled review tools: `codeql`, `copilot_code_review`, `secret_scanning`, and
  `dependency_vulnerability_checks`.
- `require_actions_workflow_approval` is true.
- Do not grant `packages: write` or attach `pypi` / `ghcr-publish` /
  `testpypi` / `observability-render-host` to agent jobs. No tokens or data from
  root `.env` in the `copilot` environment or in Agents settings.

This call does not open Settings → Secrets and variables → Agents, so it does
not prove which text that pane shows.

### Review a Copilot PR

1. Head ref matches `copilot/**`.
1. No tracked workflow gained `environment: copilot`.
1. No `.env` edits, no publish-environment secrets, no tech-debt budget
   increases, no GitHub CodeQL default setup, no Discussions enablement.
1. Before approving a requested CI run, review the diff. Require both
   `pr-gate-complete` and `bioetl/no-partial-tree` from GitHub Actions App 15368
   on the current PR head and an up-to-date branch. The agent MUST NOT approve,
   merge, or close its own work. Squash-merge through the normal operator path,
   then synchronize open PRs without force.
1. GitHub review body / inline comments via `gh pr review` stay in Russian.

### GH-ENV-003 drift

```text
python -m scripts.engineering.repo github-settings-review --json-out reports/quality/github-settings-review.json --markdown-out reports/quality/github-settings-review.md
gh api repos/SatoryKono/BioactivityDataAcquisition/environments/copilot
gh api repos/SatoryKono/BioactivityDataAcquisition/environments/copilot/deployment-branch-policies
gh api repos/SatoryKono/BioactivityDataAcquisition/environments/copilot/secrets
gh api -H "X-GitHub-Api-Version: 2026-03-10" repos/SatoryKono/BioactivityDataAcquisition/copilot/cloud-agent/configuration
```

Expected: `protection_rules` includes `required_reviewers` and
`branch_policy`; branch policy name `copilot/**`; `total_count` of secrets is
`0`; `staging` absent; `mcp_configuration` is null and `custom_allowlist` is
empty. The 2026-12-20 read matched this: reviewer `SatoryKono`, policy
`copilot/**`, zero secrets, `staging` absent. Do **not** click Code scanning
default setup or Discussions.

If the env is missing, recreate it as protected agent-runtime (reviewer +
`copilot/**`, no secrets). Do not leave it unprotected.

## Pilot baseline and acceptance

Settings snapshot, 2026-12-10; recheck live values before rolling out. Keep ruleset
13643213 protected and Actions policy 20291 scoped only to
`.github/workflows/no-partial-tree-commits.yml` with `pull_request_target`,
`push`, and `workflow_dispatch`. Only the PR event publishes the full-tree
status on the candidate SHA; diagnostic dispatch is not a replacement.
Separate awaiting approval, queued, cancelled, failed, and blocked-by-policy
before considering a retry. Never treat an earlier SHA's check as current.

| Environment | Ref policy | Use |
| --- | --- | --- |
| `copilot` | `copilot/**` | Agent runtime only; no secrets or publish |
| `ghcr-publish` | `main` | Maintained container publication |
| `observability-render-host` | `main` | Maintained Grafana render, not agent access |
| `testpypi` | `main`, `v*` | Reserved for separately approved test publication |
| `pypi` | `v*` | Reserved for separately approved release |

At the snapshot each environment had a reviewer gate, admin bypass enabled,
and prevent-self-review disabled. Do not alter these or OIDC for this pilot.
Confirm the owning workflow and the approval path separately before changes.
No repository webhook, Codespaces prebuild, or Pages publication is needed.
Keep them off unless a separate approved use case is defined. The public
repository does not use native Copilot Automations.

Manually run in order: report-only diagnosis of a known PR; one free
documentation issue; one free, bounded code issue. In both writing runs record
issue, profile, base/head SHA, PR, checks, CI minutes, approval wait and manual
corrections. Confirm no duplicate writers, no out-of-scope changes, and green
required checks on the final SHA. Do not relax commit lint or recreate a PR to
mask a failed run. Stop and record NOT_PROVEN on unmet acceptance. To roll back,
stop the session and revert profiles through a normal PR, leaving protections
intact.

## Verification

- `GH-ENV-002` pass (`staging` absent) and `GH-ENV-003` pass on a review from
  this checkout.
- Prefix-pilot PRs use `copilot/<kebab>` (hygiene allowlist). Do not put
  `environment: copilot` on tracked workflows.
- `pytest tests/architecture/test_github_governance_review.py tests/architecture/test_branch_hygiene_workflow.py -q --no-cov`.
- Quarterly review runbook:
  [github-settings-quarterly-review.md](github-settings-quarterly-review.md).

## Escalation

- Unprotected `copilot` or any environment secret on it → Security lane the
  same day; remove secrets; restore reviewer + `copilot/**`.
- Agent PR touching publish workflows or `.env` → stop merge, tighten T1/T6
  UI, do not raise debt budgets.
- Repo Copilot product REST 404 → use UI or documented agent-tasks POST;
  do not invent undocumented payloads.

## Rollback

Revert policy/tooling on a `fix/*` branch. Do not DELETE environment `copilot`
unless a new dated issue explicitly supersedes `#10371` and owner approves
DELETE by exact phrase.

## Post-incident

Link the live GET, the settings-review artifact (optional commit), and the
Copilot PR URL on #10371 / #10376.

## Compliance

- Environment `copilot` is agent-runtime (`GH-ENV-003`), not a publish surface.
- MUST NOT add environment secrets, attach `pypi` / `ghcr-publish` /
  `testpypi` / `observability-render-host`, or edit `.env`.
- MUST NOT increase tech-debt budgets, enable GitHub CodeQL default setup, or
  enable Discussions.
- `#10311` DELETE is superseded; do not delete `copilot` to clear drift.
- Review automation in `github_settings_review.py` MUST remain read-only.
