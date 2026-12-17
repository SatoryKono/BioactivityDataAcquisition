______________________________________________________________________

Version: 1.0.1
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- Security lane
- Release engineering
Priority: P2
Runtime profile: Local-Only governance review; GitHub API read-only access.
Last verified: '2026-09-11'

______________________________________________________________________

# Quarterly read-only GitHub settings review

## Trigger

- GitHub Actions `nightly.yml` schedules the review on the first day of
  January, April, July, and October via `github-settings-quarterly-review.yml`.
  The reusable workflow also supports manual dispatch. The review stays
  read-only; a workflow definition does not prove successful scheduled runs.
- Run manually after migrations affecting rulesets, protected branches, merge
  methods, Actions policy, environments, security settings, CODEOWNERS, labels,
  Issue Forms, or Wiki ownership.
- Run before closing a governance issue whose acceptance criteria depend on
  live repository settings.

## Impact

Configuration drift can leave required checks unenforced, publishing
environments unprotected, security automation unavailable, or contributor
intake inconsistent. The review records drift without changing repository
state.

## Preconditions

- Use the checkout of the branch whose policy is being reviewed.
- Discover repository identity and the default branch dynamically.
- Provide a read-capable GH_TOKEN or GITHUB_TOKEN. Local execution may use one
  of the GitHub tokens in the repository-root .env; never print it.
- Read docs/00-project/governance/05-github-policy.md,
  docs/00-project/governance/github-label-taxonomy.md, and
  configs/quality/github_governance_policy.json.

## Procedure

1. Manually dispatch GitHub Actions `github-settings-quarterly-review.yml` or execute locally:

       python -m scripts.engineering.repo github-settings-review --json-out reports/quality/github-settings-review.json --markdown-out reports/quality/github-settings-review.md

1. Confirm the report records the discovered repository/default branch and
   automation_mutated_github: false.
1. <!-- policy-anchor:deployment-provider --> Compare the read-only GET with catalog `deployment.provider=github_actions`. Do not treat `.circleci/config.yml` as current merge protection.
   <!-- policy-anchor:ruleset-enforcement-mode --> Ruleset `13643213` is `enforcement: active` (GET 2026-11-06); rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0).
   <!-- policy-anchor:stored-ruleset-contexts --> The active rule requires `pr-gate-complete` and `bioetl/no-partial-tree` (GET 2026-12-01). Both contexts use GitHub Actions App 15368 (integration_id=15368) and strict up-to-date enforcement.
   <!-- policy-anchor:target-gha-context --> Catalog target `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02.
   <!-- policy-anchor:enforcement-verified-date --> Catalog `enforcement_verified_date` `2026-10-09` is not proof of active merge protection.
   <!-- policy-anchor:merge-block --> A successful `pr-gate-complete` does not by itself block merge; the active server rule requires it. An offline catalog match does not confirm live server rulesets. Positive/negative merge acceptance was not run in this audit.
   Do not change settings from this runbook. The 2026-10-05 receipt remains historical evidence only.
1. Verify that `GH-RULESET-001` uses the effective rules for the discovered
   default branch. `GH-RULESET-002` compares the effective required-status
   rule from ruleset `13643213` with both expected contexts, the integration
   IDs and strict mode. If the effective rules endpoint is unavailable,
   record the reason and repeat the GET with read access as described below.
   Separately verify both outcomes on the current head SHA of a representative
   PR. The settings report records the configured rules. The PR records the
   observed check run and commit status.
1. Review every control: rulesets, merge settings, Actions SHA policy,
   protected environments, agent-runtime environment `copilot` (`GH-ENV-003`),
   unused `staging` (`GH-ENV-002`), Dependabot, CodeQL, secret scanning, workflow
   health, CODEOWNERS, Wiki, Issue Forms, and automation labels.
   Copilot coding-agent operator steps:
   [github-copilot-coding-agent.md](github-copilot-coding-agent.md).
1. `GH-MERGE-001` requires squash only at both repository level and in the
   effective pull request rule of the governed ruleset. Missing method
   metadata is not proof of compliance.
1. Compare the full ruleset's `bypass_actors` with the approved policy
   separately. The two effective branch checks do not verify bypass actors.
1. `accepted_exception` is not a pass. For `GH-SECRET-002` it records
   disabled validity checks on the named public repository until the fixed
   review date in policy. The Security lane must recheck eligibility then
   (#10310). Missing observations remain `unavailable`. Drift or unavailable
   controls take precedence over exceptions; `--fail-on-drift` still rejects
   every non-conformant report, including an exception alone.
1. For an existing mapped issue, link the evidence there. For new drift, the
   accountable human creates a governance issue containing control ID,
   evidence, owner, risk, decision, due date, and artifact URL.
1. Do not make settings changes from this workflow. Settings, secrets,
   branches, labels, environments, and issues are outside its write surface.
1. Attach the JSON and Markdown artifacts to the review record. The scheduled
   workflow retains them for 30 days.

The initial baseline is
reports/quality/github-settings-review-2026-08-30.json and its Markdown
companion.

## Verification

- The workflow token permissions contain read scopes only.
- The tool accepts only gh repo view and GET-form gh api commands and rejects
  method, field, input, and issue-creation arguments.
- Every live label appears once as canonical, deprecated, or retained.
- Every non-pass control has evidence, owner, risk, decision, and due date.
- Existing drift links to an existing issue where configured; automation never
  opens the issue.
- The workflow artifact contains both JSON and Markdown output.

## Escalation

- If an endpoint is unavailable to GITHUB_TOKEN, record unavailable and have
  the owner rerun locally with a read-capable token from root .env.
- If live state conflicts with GitHub Policy, treat live state as evidence and
  the policy/configuration as expected state; open or update the mapped issue.
- Escalate high-risk drift to the Security lane or Release engineering on the
  same review day.
- Never broaden token permissions silently merely to make a control pass.

## Rollback

The review itself is read-only and has no GitHub-state rollback. If a report
was generated from the wrong checkout or repository, discard that artifact,
rerun with the correct source, and retain the failed run link for traceability.
Revert policy/tooling changes through the normal pull-request workflow.

## Post-incident

- Record the workflow run, report artifact, issues created or updated, and
  final decisions.
- Rerun after remediation and link the confirming report.
- Update the policy, configuration, tests, and this runbook together when a
  control or ownership decision changes.

## Compliance

- Review automation MUST remain read-only.
- No drift may be hidden by weakening a rule, increasing a debt budget, or
  removing a control.
- Label deletion remains forbidden until the configured migration window and
  exit criteria are satisfied.
