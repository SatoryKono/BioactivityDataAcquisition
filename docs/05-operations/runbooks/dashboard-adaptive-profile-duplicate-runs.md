______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-09'

______________________________________________________________________

# Dashboard Adaptive Profile Duplicate Run Registry

## Trigger

- Use this runbook when the `push` and `pull_request` lanes of
  `.github/workflows/dashboard-adaptive-profile.yml` run for the same head
  commit and the question is whether one of them repeats work already done by
  the other one.
- Use it to reproduce the registry published for issue #14049, to re-measure
  the duplicate runner time, and to verify what the deduplication rule would
  decide for a push lane.
- The registry is diagnostic. It never changes trigger conditions and never
  skips a job.

## Impact

- Priority: P2.
- Every push that also has an open pull request runs the same four jobs twice.
  The measured duplicate runner time is the largest single avoidable cost of
  this workflow.
- Suppressing a lane that is not proven equivalent removes a check that nobody
  else runs. Every doubt must keep the push lane.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010), local filesystem
  storage, MemoryLock.
- Required access: a repository checkout, a GitHub token with read access to
  Actions runs, and the `gh` CLI for the run links.
- The collector is offline: it reads the Actions API and writes evidence under
  `reports/quality/`. It does not talk to the workflow runtime.

## Scope

- In scope: `.github/workflows/dashboard-adaptive-profile.yml` only.
- Out of scope: the **Skills Consistency** workflow. It is excluded from this
  measurement on purpose. Its pull request lane checks the fetch on x64 and
  ARM while its push lane skips those jobs, so the two lanes are not
  interchangeable and must not be deduplicated.
- Out of scope: `pr-gate-complete`, `bioetl/no-partial-tree`, their owners,
  the `main` branch rules, and every other workflow.

## Method

The collector is `scripts/engineering/ci/duplicate_run_coverage.py`. It walks
the runs of the workflow in a window and, for every run, reads:

- the executed job set with every step count, start and completion time;
- the commit a job really checked out, parsed from the checkout step log of
  the job, not from the run metadata;
- the tree of that commit;
- the workflow version that ran at that checkout, its path filters, its
  permissions and its job dependency graph.

Two runs are paired when they share the head commit. A pair is **equivalent**
when the two lanes consumed the same content:

- `identical_tree`: both lanes checked out the same tree, or
- `equivalent_inputs`: the trees differ, but every differing file is outside
  the path filters the workflow consumes.

Otherwise the pair is `distinct_inputs` and the push lane is not a candidate.
A pair whose conclusions differ is never counted as a proven duplicate: a
cancelled or skipped lane produced no result to compare.

The registry also records what the proposed rule would decide for every pair.
The rule compares the two checked-out trees of the pair, exactly like the
equivalence proof above, and keeps the push lane whenever any consumed file
differs.

## Inventory of the measured workflow

| Property | Value |
| --- | --- |
| Base commit of the measurement window | `68fb2883c95fa4560691b50f5b760d112def5f1d` |
| Triggers | `push`, `pull_request`, `workflow_dispatch` |
| Path filters | 25 patterns, identical for `push` and `pull_request` |
| Jobs | `Adaptive table source and bundle`, `Adaptive profile + scenes parity`, `Dashboard geometry (canonical)`, `Dashboard geometry (adaptive)` |
| Matrix | `Dashboard geometry` runs `canonical` and `adaptive` |
| Permissions | `contents: read` |
| Concurrency | `github.workflow`-`github.ref` with `cancel-in-progress: true` |
| Workflow versions observed in the window | 5 (14, 16, 24, 24 and 25 path filters) |

## Results

### Measured window

| Metric | Value |
| --- | --- |
| Window | 2026-11-09T00:00:00Z .. 2026-12-10T00:00:00Z |
| Runs observed | 651 |
| Push runs / pull request runs | 321 / 330 |
| Candidate pairs (same head commit) | 156 |
| Pairs with an identical tree | 140 |
| Pairs equivalent on effective inputs | 16 |
| Pairs with different effective inputs | 0 |
| Pairs with the same job set | 156 |
| Pairs with the same workflow version | 156 |
| Pairs with the same conclusion | 149 |
| Pairs with a different conclusion | 7 |
| Divergences caused by a cancelled pull request lane | 7 |
| Push lanes without an open pull request | 165 |
| Push lanes without an open pull request, off `main` | 130 |

The issue recorded 154 shared head commits, 147 pairs with the same conclusion
and 161 push-only commits when it was opened. The window was collected again
for this registry after the issue was opened, so the later runs of the same
window add three more shared commits and four more push-only commits. The
seven divergences of the historical slice are reproduced exactly.

The pair named in the issue, push `48327618095` and pull request
`48327632499`, is part of the registry: the push lane checked out
`4acf2e9ce8`, the pull request lane checked out the test merge commit
`8ac3b15dc7`, both lanes ran the same four jobs and both finished with
`success`.

### Saving, measured separately

| Measure | Value |
| --- | --- |
| Runner minutes of the duplicate push lanes | 494.0 |
| Runner minutes of the duplicate push lanes with the same conclusion | 468.1 |
| Wall minutes of the duplicate push lanes | 182.4 |
| Wall minutes of the duplicate push lanes with the same conclusion | 174.1 |
| Extra critical path minutes caused by the duplicate push lanes | 12.8 |
| Duplicate jobs in the window | 485 |
| Total runner minutes of all push lanes | 899.4 |
| Runner minutes of the push lanes that no pull request covers | 405.4 |
| Pairs the rule would suppress | 156 |
| Pairs the rule would keep | 0 |
| Runner minutes the rule would release | 494.0 |


### Verified pairs

The table lists a spread of the candidate pairs of the window. The complete registry of every pair is published in `reports/quality/dashboard-adaptive-profile-duplicate-runs.json`.

| push run | PR run | head SHA | branch | push checkout | PR checkout | tree verdict | rule | push | PR | push runner min | PR runner min |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 46413584676 | 46413613795 | `ee96a4a49683` | cursor_back/t05-adaptive-profile-ci-gate-6066 | `ee96a4a49683` | `a483df83fd04` | identical_tree | duplicate | success | success | 1.17 | 1.07 |
| 46423892836 | 46423901459 | `53822dad4f2d` | cursor_back/t05-adaptive-profile-ci-gate-6066 | `53822dad4f2d` | `b565f974e114` | identical_tree | duplicate | success | success | 0.9 | 0.8 |
| 46436554801 | 46436566826 | `97397709b3b4` | cursor_back/t04-source-ui-states-33cb | `97397709b3b4` | `44b08b52d932` | identical_tree | duplicate | failure | failure | 0.53 | 0.67 |
| 46473870054 | 46473880978 | `8f765c2744b9` | cursor_back/t04-source-ui-states-33cb | `8f765c2744b9` | `5a60436f39cb` | identical_tree | duplicate | success | success | 0.75 | 0.95 |
| 46504998295 | 46505039221 | `7c96fd69bace` | cursor_back/t10-panel-heights-9423-9408-0f8d | `7c96fd69bace` | `bbe4c6999190` | identical_tree | duplicate | success | success | 0.82 | 0.75 |
| 46710717234 | 46710735167 | `451959989719` | cursor_back/gd27-render-overflow-e965 | `451959989719` | `f4a93f630f58` | equivalent_inputs | duplicate | success | cancelled | 0.82 | 1.02 |
| 46739799581 | 46739815604 | `bbd69b130ab8` | cursor_back/gd28-incident-scroll-tile-e965 | `bbd69b130ab8` | `ad83c36f46f6` | identical_tree | duplicate | success | success | 1.12 | 0.87 |
| 47331669365 | 47331677790 | `c1f36d3b4bde` | fix/grafana-audit-f01-f16 | `c1f36d3b4bde` | `2f002d8240d4` | identical_tree | duplicate | success | success | 3.32 | 2.67 |
| 47349530732 | 47349547003 | `63c1e54686e0` | fix/grafana-audit-f01-f16 | `63c1e54686e0` | `40ff9f1bd394` | identical_tree | duplicate | success | success | 3.13 | 3.05 |
| 47367721082 | 47367730717 | `339abe9a8b94` | fix/grafana-audit-f01-f16 | `339abe9a8b94` | `58dbe2fa6589` | identical_tree | duplicate | failure | failure | 3.12 | 2.6 |
| 47668072258 | 47668075896 | `ffe786b53874` | fix/grafana-audit-13822 | `ffe786b53874` | `ac0e3f6fcd37` | equivalent_inputs | duplicate | failure | cancelled | 4.02 | 2.12 |
| 47675346961 | 47675350057 | `b9097591ed87` | fix/grafana-audit-13822 | `b9097591ed87` | `c3b7d2dec584` | identical_tree | duplicate | success | cancelled | 4.15 | 4.08 |
| 47678567992 | 47678576246 | `852546dc1095` | fix/grafana-audit-13822 | `852546dc1095` | `1a9d816c5b9a` | identical_tree | duplicate | success | success | 3.77 | 3.98 |
| 47863928864 | 47863947950 | `bb9bf6c14cb9` | grafana/gf-01-gf-02-gf-03-confirm-error-rate-and-overview | `bb9bf6c14cb9` | `e05be7bf9df8` | equivalent_inputs | duplicate | success | success | 4.55 | 3.97 |
| 47904859550 | 47904882400 | `8750fef6ac85` | grafana/gf-01-gf-02-gf-03-confirm-error-rate-and-overview | `8750fef6ac85` | `2a48294912a5` | identical_tree | duplicate | success | success | 5.13 | 3.83 |
| 48000248123 | 48000277910 | `8c5e1418963c` | fix/grafana-ux-13914 | `8c5e1418963c` | `04fa2f5e6c32` | identical_tree | duplicate | success | success | 4.38 | 4.22 |
| 48015219993 | 48015226622 | `2d39772a29bc` | fix/grafana-ux-13916 | `2d39772a29bc` | `4947c511446a` | identical_tree | duplicate | success | success | 4.12 | 3.82 |
| 48024597607 | 48024646945 | `852629469b97` | fix/grafana-ux-13918 | `852629469b97` | `cbdd0748684b` | identical_tree | duplicate | success | cancelled | 4.2 | 2.97 |
| 48035498315 | 48035507928 | `60e0ef5d69ce` | fix/grafana-ux-13919 | `60e0ef5d69ce` | `be40b1fbdfb5` | equivalent_inputs | duplicate | cancelled | cancelled | 4.03 | 3.93 |
| 48046659008 | 48046688942 | `705415c7534d` | fix/grafana-ux-13921 | `705415c7534d` | `1a92615d9f06` | identical_tree | duplicate | failure | failure | 3.97 | 4.1 |
| 48048763956 | 48048772201 | `da619672d5d6` | fix/grafana-ux-13921 | `da619672d5d6` | `4368a86dbc5b` | equivalent_inputs | duplicate | success | cancelled | 4.55 | 0.83 |
| 48049081243 | 48049087799 | `58bf0e5b358d` | fix/grafana-ux-13921 | `58bf0e5b358d` | `f1d1d8858676` | identical_tree | duplicate | failure | cancelled | 4.0 | 5.6 |
| 48050315737 | 48050325578 | `7dc780a14f96` | fix/grafana-ux-13921 | `7dc780a14f96` | `dc2bbc88f4e6` | identical_tree | duplicate | success | success | 4.0 | 4.02 |
| 48071687449 | 48071699227 | `c890de05f601` | fix/grafana-ux-13922 | `c890de05f601` | `326767cb220a` | identical_tree | duplicate | success | success | 4.23 | 3.93 |
| 48084211459 | 48084230348 | `c001db5de506` | fix/grafana-ux-13924 | `c001db5de506` | `2ac34b6c38bd` | identical_tree | duplicate | failure | failure | 4.38 | 4.05 |
| 48086356176 | 48086363158 | `0c5fc94badd4` | fix/grafana-ux-13924 | `0c5fc94badd4` | `a3f84d067c34` | equivalent_inputs | duplicate | success | cancelled | 4.13 | 2.95 |
| 48092956054 | 48092971343 | `b51ed896c9bc` | fix/grafana-ux-13924 | `b51ed896c9bc` | `0fc08277555c` | identical_tree | duplicate | success | success | 4.32 | 4.45 |
| 48131893036 | 48131936196 | `5d22815e2492` | fix/grafana-run-overview-13974 | `5d22815e2492` | `136962fe5256` | identical_tree | duplicate | failure | failure | 4.35 | 4.17 |
| 48247971779 | 48247979747 | `7b29595661af` | fix/13975-selector-catalog-availability | `7b29595661af` | `9728a1b728aa` | identical_tree | duplicate | success | success | 4.0 | 3.83 |


### The seven divergences of the historical slice

| push run | PR run | branch | push | PR | lane difference | tree verdict |
| --- | --- | --- | --- | --- | --- | --- |
| 46710717234 | 46710735167 | cursor_back/gd27-render-overflow-e965 | success | cancelled | 15 differing files, 0 consumed | equivalent_inputs |
| 47668072258 | 47668075896 | fix/grafana-audit-13822 | failure | cancelled | 11 differing files, 0 consumed | equivalent_inputs |
| 47675346961 | 47675350057 | fix/grafana-audit-13822 | success | cancelled | 0 differing files, 0 consumed | identical_tree |
| 48024597607 | 48024646945 | fix/grafana-ux-13918 | success | cancelled | 0 differing files, 0 consumed | identical_tree |
| 48048763956 | 48048772201 | fix/grafana-ux-13921 | success | cancelled | 3 differing files, 0 consumed | equivalent_inputs |
| 48049081243 | 48049087799 | fix/grafana-ux-13921 | failure | cancelled | 0 differing files, 0 consumed | identical_tree |
| 48086356176 | 48086363158 | fix/grafana-ux-13924 | success | cancelled | 5 differing files, 0 consumed | equivalent_inputs |


Every divergence of the slice is a pull request lane that was cancelled by the workflow concurrency group `cancel-in-progress: true` while its push lane finished. The two lanes consumed the same content, but the cancelled lane produced no result, so those pairs are reported separately and are not counted as proven duplicates.

## Control cases

| Control case | Observed | Handling |
| --- | --- | --- |
| Push into `main` | 35 push-only runs on `main` in the window | A push into `main` has no pull request with the same head commit, so the rule keeps the lane |
| Push without a pull request | 165 push-only runs | The rule keeps every lane that no open pull request covers |
| Pull request from a fork | No fork pull request ran this workflow in the window | The decision records the head repository of the pull request; a fork lane is only equivalent when the trees match |
| Mismatched base or test merge commit | 16 pairs where the pull request lane checked out a merge commit with a different tree | The rule compares the two checked-out trees, so a merge commit that differs inside a consumed path keeps the push lane |
| Repeat after a cancellation or a failure | No run with `run_attempt` above 1 in the window | The rule never cancels anything; `cancel-in-progress` remains the only cancellation source |
| Skills Consistency divergence | The pull request lane checks x64 and ARM, the push lane skips them | Out of scope: the lanes are not interchangeable |

## Decision

**Go**, with the scope limits below.

- The reason is the measured evidence: every candidate pair of the window is
  equivalent on the effective inputs, and the duplicate runner time is large
  compared with the cost of the guard that decides it.
- The scope limit is one workflow and one push lane. No trigger, no branch
  rule, no other workflow and no required check changes.
- The rule only removes a push lane when an open pull request carries the same
  head commit and no consumed file differs between the two lanes. Every other
  push lane runs exactly as before.
- The rule ships in report mode first: the guard job decides and publishes the
  decision, and no job is skipped. Suppression is enabled later through a
  repository variable, and reverting it is a single edit or a single revert
  pull request.

## The minimal rule

The rule lands in a separate pull request and touches only
`.github/workflows/dashboard-adaptive-profile.yml`:

- a `duplicate-run-guard` job that runs only on `push` events and decides
  through `scripts/engineering/ci/duplicate_run_coverage.py --decide-head-sha`;
- a `skip` output that the three heavy jobs read;
- a mode switch that keeps the workflow in report mode by default.

## Procedure

1. Collect the registry for the measured window.
2. Verify that the committed registry still matches the committed snapshot.
3. Decide one push lane offline.
4. Apply the rule through its own pull request. The mode switch keeps the
   workflow in report mode until the owner enables suppression.

```bash
# collect the registry for the measured window
python scripts/engineering/ci/duplicate_run_coverage.py \
  --created-from 2026-11-09T00:00:00Z \
  --created-to 2026-12-10T00:00:00Z \
  --snapshot-out reports/quality/dashboard-adaptive-profile-run-snapshot.json \
  --json-out reports/quality/dashboard-adaptive-profile-duplicate-runs.json \
  --md-out reports/quality/dashboard-adaptive-profile-duplicate-runs.md

# verify that the committed registry still matches the committed snapshot
python scripts/engineering/ci/duplicate_run_coverage.py \
  --snapshot reports/quality/dashboard-adaptive-profile-run-snapshot.json \
  --json-out reports/quality/dashboard-adaptive-profile-duplicate-runs.json \
  --md-out reports/quality/dashboard-adaptive-profile-duplicate-runs.md \
  --check

# decide one push lane offline
python scripts/engineering/ci/duplicate_run_coverage.py \
  --decide-head-sha <head-sha> --decide-mode report
```

## Verification

- The committed registry still matches the committed snapshot:

  ```bash
  python scripts/engineering/ci/duplicate_run_coverage.py \
    --snapshot reports/quality/dashboard-adaptive-profile-run-snapshot.json \
    --json-out reports/quality/dashboard-adaptive-profile-duplicate-runs.json \
    --md-out reports/quality/dashboard-adaptive-profile-duplicate-runs.md \
    --check
  ```

  The command prints `[OK] ... is synchronized` and exits 0.
- The equivalence proof of one pair is readable in
  `reports/quality/dashboard-adaptive-profile-duplicate-runs.json`: the
  `verdict` field is `identical_tree` or `equivalent_inputs`, and the
  `rule_decision` field of the same pair is `duplicate`.
- The published markdown mirror is rendered from that registry, so the `.md`
  file cannot drift away from the `.json` file.
- The guard job of the rule pull request publishes its decision in the job
  summary of every `push` run. The three heavy jobs keep running unless the
  guard published `skip=true`.

## Rollback/Recovery

- Report mode is the default and needs no rollback: the guard publishes a
  decision and never skips a job.
- Suppression is enabled by the repository variable
  `DASHBOARD_ADAPTIVE_DEDUP_MODE=enforce`. Removing that variable restores
  report mode with one repository settings change.
- A code rollback of the rule is one revert of the rule pull request. The rule
  touches only `.github/workflows/dashboard-adaptive-profile.yml`.
- A failed guard never removes coverage: the heavy jobs are skipped only when
  the guard published `skip=true`, and a failed guard publishes no output. The
  red guard job is the only signal that the decision was not taken.

## Post-incident

- A red `duplicate-run-guard` job means the decision could not be taken. The
  push lane still ran, so no coverage was lost. Re-run the same push after the
  API problem is over.
- A `skip=true` decision that turns out to be wrong is reverted by removing the
  repository variable and by re-running the lane with `workflow_dispatch`.
- The registry under `reports/quality/` is always regenerated from a fresh
  collection. It is never edited by hand.

## Compliance

- Owner: BioETL Team. Status: active. Version: 1.0.0. Last verified:
  2026-12-09.
- Runtime profile: Local-Only single-instance (ADR-010), local filesystem
  storage, MemoryLock. The change adds no Docker, Redis or external
  orchestration requirement.
- Permissions: the rule reads `contents` and `pull_requests` only. No
  workflow and no job gains a write permission.
- The collector is registered as a supporting script, so the active script
  budget does not grow.
- No `.env` file, secret or repository variable is created by the change. The
  mode switch is a repository variable that the owner sets explicitly.
- Governance invariants:
  - `pr-gate-complete` and `bioetl/no-partial-tree` are unchanged, together
    with their owners.
  - The `main` branch rules are unchanged.
  - The Skills Consistency workflow is unchanged.
  - `push` stays enabled for every branch; nothing is disabled globally.
  - No check is started in bulk by this change.
