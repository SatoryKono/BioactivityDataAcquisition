______________________________________________________________________

Version: 1.2.3
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-10'

______________________________________________________________________

# Dashboard Adaptive Profile Duplicate Run Registry

## Trigger

- Use this runbook when the push and the pull request lanes of
  .github/workflows/dashboard-adaptive-profile.yml run for the same head
  commit and the question is whether one of them repeats work already done by
  the other one.
- Use it to reproduce the registry published for issue #14049, to re-measure
  the duplicate runner time, and to verify what the deduplication rule decides
  for a push lane.
- The registry stays diagnostic: it never changes trigger conditions. The
  Go rule that landed after the registry adds a push-only guard job. In the
  default report mode the guard publishes a decision and never skips a job.
  Suppression needs the repository variable
  DASHBOARD_ADAPTIVE_DEDUP_MODE=enforce.

## Impact

- Priority: P2.
- Every push that also has an open pull request runs the same four jobs twice.
  The measured duplicate runner time is the largest single avoidable cost of
  this workflow.
- Suppressing a lane that is not proven equivalent removes a check that nobody
  else runs. Every doubt keeps the push lane.
- With the Go rule in report mode the push lane still runs; the owner turns on
  enforce only after accepting the residual checkout-log evidence limit
  documented under Post-incident.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010), local filesystem
  storage, MemoryLock.
- Required access: a repository checkout, a GitHub token with read access to
  Actions runs, and the gh CLI for the run links.
- The collector reads the Actions API and writes evidence under
  reports/quality/. It does not talk to the workflow runtime.
- Every path the collector writes to must stay inside the repository or the
  system temporary directory. Any other path is rejected before the first
  write.

## Scope

- In scope: .github/workflows/dashboard-adaptive-profile.yml only.
- Out of scope: the **Skills Consistency** workflow. It is excluded from this
  measurement on purpose. Its pull request lane checks the fetch on x64 and
  ARM while its push lane skips those jobs, so the two lanes are not
  interchangeable and must not be deduplicated.
- Out of scope: pr-gate-complete, bioetl/no-partial-tree, their owners,
  the main branch rules, and every other workflow.

## Method

The collector is scripts/engineering/ci/duplicate_run_coverage.py. It walks
the runs of the workflow in a window and, for every run, reads:

- the executed job set with every step count, start and completion time;
- the commit a job really checked out, parsed from the checkout step log of
  the job, not from the run metadata;
- the tree of that commit;
- the workflow version that ran at that checkout, its path filters, its
  permissions and its job dependency graph.

Two runs are paired when they share the head commit. The registry separates
three levels of evidence.

1. **Candidates.** Every push lane that shares a head commit with a pull
   request lane. The candidate metrics cover all of them and are an upper
   bound, not a saving.
2. **Proven equivalence.** The candidate pairs whose lanes consumed the same
   content: identical_tree when both lanes checked out the same tree, and
   equivalent_inputs when the trees differ but every differing file sits
   outside the path filters the workflow consumes. A rename counts as a
   consumed change through its previous path as well.
3. **Confirmed saving.** The pairs where the rule would suppress the push
   lane and both lanes finished with the same successful result. Only this
   level is money that was actually paid twice.

Every comparison fails closed. A pair is never called a duplicate when the
evidence is incomplete:

- a failed or unreadable compare request leaves the pair unverified, it does
  not prove that nothing differs;
- a truncated file list (300 files or more) leaves the pair unverified;
- a missing checkout or a missing tree leaves the pair unverified;
- an empty path filter list leaves the pair unverified, because a workflow
  without filters consumes every file and a duplicate cannot be proven;
- a pull request lane that was observed cancelled, failed to start or could
  not be read leaves the pair unverified.

The rule the registry supports is deliberately stricter than the equivalence
proof. The path filters of the workflow are not the whole set of consumed
inputs: a job that runs npm ci also consumes a package lock file that the
filters do not list. A rule that only compares the trigger paths would
therefore call a pair equivalent while the jobs read different bytes. The rule
suppresses a push lane only when both lanes checked out **the same tree**,
when the pull request lane would really run for that change set, and when no
observed pull request lane for that head commit failed to produce a result.
Pairs whose trees differ stay in the registry as candidates, but the rule
keeps their push lane.

The runner minutes and the critical path are counted once per push lane, no
matter how many pull request lanes it is paired with. The critical path is
the wall-clock delay the redundant push lane adds to the completion of the
pair: the moment the push lane finishes after the pull request lane it
duplicates. A push lane that finishes earlier adds nothing.

## Inventory of the measured workflow

| Property | Value |
| --- | --- |
| Base commit of the measurement window | 68fb2883c95fa4560691b50f5b760d112def5f1d |
| Triggers | push, pull_request, workflow_dispatch |
| Path filters | 25 patterns, identical for push and pull_request |
| Jobs | Adaptive table source and bundle, Adaptive profile + scenes parity, Dashboard geometry (canonical), Dashboard geometry (adaptive) |
| Matrix | Dashboard geometry runs canonical and adaptive |
| Permissions | contents: read |
| Concurrency | github.workflow-github.ref with cancel-in-progress: true |
| Workflow versions observed in the window | 5 (14, 16, 24, 24 and 25 path filters) |

## Results

### Measured window

| Metric | Value |
| --- | --- |
| Window | 2026-11-09T00:00:00Z .. 2026-12-09T21:44:48Z |
| First collection moment | 2026-12-09T19:29:35Z |
| Last collection moment | 2026-12-10T06:30:26Z |
| Runs observed | 654 |
| Push runs / pull request runs | 324 / 330 |
| Candidate pairs (same head commit) | 156 |
| Candidate push lanes | 156 |
| Pairs with an identical tree | 140 |
| Pairs equivalent on effective inputs | 16 |
| Pairs with different effective inputs | 0 |
| Pairs that could not be verified | 0 |
| Pairs with the same job set | 156 |
| Pairs with the same workflow version | 156 |
| Pairs with the same conclusion | 149 |
| Pairs with a different conclusion | 7 |
| Divergences caused by a cancelled pull request lane | 7 |
| Push lanes without an open pull request | 168 |
| Push lanes without an open pull request, off main | 133 |

The window is closed at the last collection moment. The runs that appeared
between the first and the last collection were collected as well, so the
slice covers the whole window and not only the runs that existed when the
first collection finished.

The issue recorded 154 shared head commits, 147 pairs with the same conclusion
and 161 push-only commits when it was opened. The window was collected again
for this registry after the issue was opened, so the later runs of the same
window add more shared commits and more push-only commits. The seven
divergences of the historical slice are reproduced exactly.

The pair named in the issue, push 48327618095 and pull request
48327632499, is part of the registry: the push lane checked out
4acf2e9ce8, the pull request lane checked out the test merge commit
8ac3b15dc7, both lanes ran the same four jobs and both finished with
success.

### Saving, measured separately

| Measure | Value |
| --- | --- |
| Runner minutes of every candidate push lane | 494.0 |
| Runner minutes of the candidate push lanes with a proven equivalence | 494.0 |
| Runner minutes the rule would release | 422.1 |
| Runner minutes the rule would release with two successful lanes | 328.4 |
| Wall minutes of the candidate push lanes | 182.4 |
| Extra critical path minutes caused by the redundant push lanes | 31.3 |
| Jobs in the candidate push lanes | 485 |
| Total runner minutes of all push lanes | 912.5 |
| Runner minutes of the push lanes that no pull request covers | 418.5 |
| Pairs the rule would suppress | 136 |
| Pairs the rule would keep | 20 |
| Confirmed saving pairs (two successful lanes) | 107 |

The first row is an upper bound: it counts every candidate push lane, also
the ones whose pull request lane was cancelled and produced no result. The
second row drops the pairs that could not be verified. The third and the
fourth rows are what the rule really releases: the rule also requires that
the pull request lane would really run for the change set and produced a
result, so the four pairs with a cancelled pull request lane are excluded
from the savings even though their trees match. The fourth row additionally requires that both lanes
finished successfully, so it is the part of the cost that was paid twice
for the same inputs.

The critical path is measured by completion moments, not by the difference of
durations: a push lane that finished before its pull request lane adds
nothing to the completion of the pair.

### Verified pairs

The table lists a spread of the candidate pairs of the window. The complete
registry of every pair is published in
reports/quality/dashboard-adaptive-profile-duplicate-runs.json.

| push run | PR run | head SHA | branch | push checkout | PR checkout | tree verdict | rule | push | PR | push runner min | PR runner min |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 46413584676 | 46413613795 | ee96a4a49683 | cursor_back/t05-adaptive-profile-ci-gate-6066 | ee96a4a49683 | a483df83fd04 | identical_tree | duplicate | success | success | 1.17 | 1.07 |
| 46423892836 | 46423901459 | 53822dad4f2d | cursor_back/t05-adaptive-profile-ci-gate-6066 | 53822dad4f2d | b565f974e114 | identical_tree | duplicate | success | success | 0.9 | 0.8 |
| 46436554801 | 46436566826 | 97397709b3b4 | cursor_back/t04-source-ui-states-33cb | 97397709b3b4 | 44b08b52d932 | identical_tree | duplicate | failure | failure | 0.53 | 0.67 |
| 46473870054 | 46473880978 | 8f765c2744b9 | cursor_back/t04-source-ui-states-33cb | 8f765c2744b9 | 5a60436f39cb | identical_tree | duplicate | success | success | 0.75 | 0.95 |
| 46504998295 | 46505039221 | 7c96fd69bace | cursor_back/t10-panel-heights-9423-9408-0f8d | 7c96fd69bace | bbe4c6999190 | identical_tree | duplicate | success | success | 0.82 | 0.75 |
| 46710717234 | 46710735167 | 451959989719 | cursor_back/gd27-render-overflow-e965 | 451959989719 | f4a93f630f58 | equivalent_inputs | unique | success | cancelled | 0.82 | 1.02 |
| 46739799581 | 46739815604 | bbd69b130ab8 | cursor_back/gd28-incident-scroll-tile-e965 | bbd69b130ab8 | ad83c36f46f6 | identical_tree | duplicate | success | success | 1.12 | 0.87 |
| 47331669365 | 47331677790 | c1f36d3b4bde | fix/grafana-audit-f01-f16 | c1f36d3b4bde | 2f002d8240d4 | identical_tree | duplicate | success | success | 3.32 | 2.67 |
| 47349530732 | 47349547003 | 63c1e54686e0 | fix/grafana-audit-f01-f16 | 63c1e54686e0 | 40ff9f1bd394 | identical_tree | duplicate | success | success | 3.13 | 3.05 |
| 47367721082 | 47367730717 | 339abe9a8b94 | fix/grafana-audit-f01-f16 | 339abe9a8b94 | 58dbe2fa6589 | identical_tree | duplicate | failure | failure | 3.12 | 2.6 |
| 47668072258 | 47668075896 | ffe786b53874 | fix/grafana-audit-13822 | ffe786b53874 | ac0e3f6fcd37 | equivalent_inputs | unique | failure | cancelled | 4.02 | 2.12 |
| 47675346961 | 47675350057 | b9097591ed87 | fix/grafana-audit-13822 | b9097591ed87 | c3b7d2dec584 | identical_tree | unique | success | cancelled | 4.15 | 4.08 |
| 47678567992 | 47678576246 | 852546dc1095 | fix/grafana-audit-13822 | 852546dc1095 | 1a9d816c5b9a | identical_tree | duplicate | success | success | 3.77 | 3.98 |
| 47863928864 | 47863947950 | bb9bf6c14cb9 | grafana/gf-01-gf-02-gf-03-confirm-error-rate-and-overview | bb9bf6c14cb9 | e05be7bf9df8 | equivalent_inputs | unique | success | success | 4.55 | 3.97 |
| 47904859550 | 47904882400 | 8750fef6ac85 | grafana/gf-01-gf-02-gf-03-confirm-error-rate-and-overview | 8750fef6ac85 | 2a48294912a5 | identical_tree | duplicate | success | success | 5.13 | 3.83 |
| 48000248123 | 48000277910 | 8c5e1418963c | fix/grafana-ux-13914 | 8c5e1418963c | 04fa2f5e6c32 | identical_tree | duplicate | success | success | 4.38 | 4.22 |
| 48015219993 | 48015226622 | 2d39772a29bc | fix/grafana-ux-13916 | 2d39772a29bc | 4947c511446a | identical_tree | duplicate | success | success | 4.12 | 3.82 |
| 48024597607 | 48024646945 | 852629469b97 | fix/grafana-ux-13918 | 852629469b97 | cbdd0748684b | identical_tree | unique | success | cancelled | 4.2 | 2.97 |
| 48035498315 | 48035507928 | 60e0ef5d69ce | fix/grafana-ux-13919 | 60e0ef5d69ce | be40b1fbdfb5 | equivalent_inputs | unique | cancelled | cancelled | 4.03 | 3.93 |
| 48046659008 | 48046688942 | 705415c7534d | fix/grafana-ux-13921 | 705415c7534d | 1a92615d9f06 | identical_tree | duplicate | failure | failure | 3.97 | 4.1 |
| 48048763956 | 48048772201 | da619672d5d6 | fix/grafana-ux-13921 | da619672d5d6 | 4368a86dbc5b | equivalent_inputs | unique | success | cancelled | 4.55 | 0.83 |
| 48049081243 | 48049087799 | 58bf0e5b358d | fix/grafana-ux-13921 | 58bf0e5b358d | f1d1d8858676 | identical_tree | unique | failure | cancelled | 4.0 | 5.6 |
| 48050315737 | 48050325578 | 7dc780a14f96 | fix/grafana-ux-13921 | 7dc780a14f96 | dc2bbc88f4e6 | identical_tree | duplicate | success | success | 4.0 | 4.02 |
| 48071687449 | 48071699227 | c890de05f601 | fix/grafana-ux-13922 | c890de05f601 | 326767cb220a | identical_tree | duplicate | success | success | 4.23 | 3.93 |
| 48084211459 | 48084230348 | c001db5de506 | fix/grafana-ux-13924 | c001db5de506 | 2ac34b6c38bd | identical_tree | duplicate | failure | failure | 4.38 | 4.05 |
| 48086356176 | 48086363158 | 0c5fc94badd4 | fix/grafana-ux-13924 | 0c5fc94badd4 | a3f84d067c34 | equivalent_inputs | unique | success | cancelled | 4.13 | 2.95 |
| 48092956054 | 48092971343 | b51ed896c9bc | fix/grafana-ux-13924 | b51ed896c9bc | 0fc08277555c | identical_tree | duplicate | success | success | 4.32 | 4.45 |
| 48131893036 | 48131936196 | 5d22815e2492 | fix/grafana-run-overview-13974 | 5d22815e2492 | 136962fe5256 | identical_tree | duplicate | failure | failure | 4.35 | 4.17 |
| 48247971779 | 48247979747 | 7b29595661af | fix/13975-selector-catalog-availability | 7b29595661af | 9728a1b728aa | identical_tree | duplicate | success | success | 4.0 | 3.83 |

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

Every divergence of the slice is a pull request lane that was cancelled by the
workflow concurrency group cancel-in-progress: true while its push lane
finished. The two lanes consumed the same content, but the cancelled lane
produced no result. The registry retains the tree verdict and excludes the
four identical-tree pairs with a cancelled pull request lane from the
estimated savings. The rule keeps a push lane whenever an observed pull
request lane for the same head commit was cancelled.

## Control cases

| Control case | Observed | Handling |
| --- | --- | --- |
| Push into main | 35 push-only runs on main in the window | A push into main has no pull request with the same head commit, so the rule keeps the lane |
| Push without a pull request | 168 push-only runs | The rule keeps every lane that no open pull request covers |
| Pull request from a fork | No fork pull request ran this workflow in the window | A fork pull request is not comparable: the push lane ran another repository and another workflow tree, so the rule keeps the lane |
| Mismatched base or test merge commit | 16 pairs where the pull request lane checked out a merge commit with a different tree | The rule compares the two checked-out trees, so a merge commit with a different tree keeps the push lane |
| Pull request lane that produced no result | 4 pairs with the same tree whose pull request lane was cancelled | The rule keeps the push lane, because the cancelled lane produced no result |
| Repeat after a cancellation or a failure | No run with run_attempt above 1 in the window | The rule never cancels anything; cancel-in-progress remains the only cancellation source |
| Pull request lane that would not run | A branch that changes only documentation keeps the pull request filter quiet | The rule compares the change set of the pull request with the path filters and keeps the push lane when the pull request lane would not start |
| Failed compare request | No failure in the collected window | A failed comparison leaves the pair unverified, the rule keeps the push lane |
| Empty path filter list | Every collected workflow version declares path filters | A workflow without filters consumes every file, the rule keeps the push lane |
| Truncated file list | No pair reached the 300 file limit | A truncated comparison leaves the pair unverified, the rule keeps the push lane |
| Renamed consumed file | No rename of a consumed file in the window | The previous path of a rename counts as a consumed change |
| Skills Consistency divergence | The pull request lane checks x64 and ARM, the push lane skips them | Out of scope: the lanes are not interchangeable |

## Decision

**Go**, applied. Scope limits below stay in force.

- The reason is the measured evidence: every candidate pair of the window is
  equivalent on the effective inputs, and the duplicate runner time is large
  compared with the cost of the guard that decides it.
- The scope limit is one workflow and one push lane. No trigger, no branch
  rule, no other workflow and no required check changes.
- The rule only removes a push lane when an open pull request carries the same
  head commit, the pull request lane would really run for that change set,
  both lanes checked out the same tree, at least one observed pull request
  run for that head finished with success, checked out that same tree, and
  succeeded for every suppressed heavy job (adaptive-plugin-build,
  adaptive-profile-gate, and both dashboard-geometry matrix profiles), and no
  observed pull request lane for that head commit is cancelled, in progress or
  otherwise incomplete. A current merge-ref that only now matches the push
  tree is not enough. A PR run that finished with failure or neutral also
  keeps the push lane — including when another observed run for the same head
  already succeeded — so a later or partial PR failure cannot suppress the
  push checks. Every other push lane runs exactly as before.
- The rule ships in report mode first: the guard job decides and publishes the
  decision, and no job is skipped. Suppression is enabled later through a
  repository variable, and reverting it is a single edit or a single revert
  pull request.
- Measured saving the rule can release once enforce is on: 422.1 runner
  minutes across 136 pairs (328.4 minutes when both lanes succeeded), with
  31.3 extra critical-path minutes removed. Unique coverage stays for the
  cases the rule keeps: push-only lanes, fork PRs, cancelled or in-progress
  PR lanes, failed or neutral PR lanes, PR runs that did not succeed every
  suppressed heavy job, different trees, unreadable observed checkout trees
  and non-triggering PR change sets.

## The minimal rule

The rule lives in .github/workflows/dashboard-adaptive-profile.yml:

- a duplicate-run-guard job that runs only on push events and decides through
  scripts/engineering/ci/duplicate_run_coverage.py --decide-head-sha;
- a skip output that the three heavy jobs read
  (adaptive-plugin-build, adaptive-profile-gate, dashboard-geometry);
- a mode switch that keeps the workflow in report mode by default;
- actions: read, contents: read and pull-requests: read on the guard only.

## Procedure

1. Check the committed artifacts against the committed snapshot.
2. Collect the registry for the measured window into temporary paths.
3. Extend the committed snapshot and refresh the comparisons in the temporary directory.
4. Promote the reviewed artifacts into reports/quality/.
5. Preview the decision for one push lane in report mode.
6. The rule is already in the workflow. Leave report mode until the owner
   sets DASHBOARD_ADAPTIVE_DEDUP_MODE=enforce.

Step 1 reads the committed snapshot without calling GitHub. It checks the
registry and its Markdown mirror against the committed artifacts.

    python scripts/engineering/ci/duplicate_run_coverage.py \
      --snapshot reports/quality/dashboard-adaptive-profile-run-snapshot.json \
      --json-out reports/quality/dashboard-adaptive-profile-duplicate-runs.json \
      --md-out reports/quality/dashboard-adaptive-profile-duplicate-runs.md \
      --check

For Steps 2 and 3, set COLLECTION_MOMENT to the desired UTC end of the
collection window. Both commands read the GitHub Actions API. Review the
staged files before copying them into reports/quality/.

    COLLECTION_MOMENT="2026-12-10T00:00:00Z"
    scratch_dir="$(mktemp -d)"

    python scripts/engineering/ci/duplicate_run_coverage.py \
      --created-from 2026-11-09T00:00:00Z \
      --created-to "$COLLECTION_MOMENT" \
      --snapshot-out "$scratch_dir/dashboard-adaptive-profile-run-snapshot.json" \
      --json-out "$scratch_dir/dashboard-adaptive-profile-duplicate-runs.json" \
      --md-out "$scratch_dir/dashboard-adaptive-profile-duplicate-runs.md"

    python scripts/engineering/ci/duplicate_run_coverage.py \
      --snapshot reports/quality/dashboard-adaptive-profile-run-snapshot.json \
      --snapshot-out "$scratch_dir/dashboard-adaptive-profile-run-snapshot-extended.json" \
      --extend-snapshot \
      --created-from 2026-11-09T00:00:00Z \
      --created-to "$COLLECTION_MOMENT" \
      --json-out "$scratch_dir/dashboard-adaptive-profile-duplicate-runs-extended.json" \
      --md-out "$scratch_dir/dashboard-adaptive-profile-duplicate-runs-extended.md"

Step 5 reads current GitHub evidence and prints a report-mode decision. Set
HEAD_SHA to the push commit to inspect. The default below uses the current
checkout.

    HEAD_SHA="$(git rev-parse HEAD)"
    python scripts/engineering/ci/duplicate_run_coverage.py \
      --decide-head-sha "$HEAD_SHA" --decide-mode report

## Verification

- The committed registry and the committed Markdown mirror still match the
  committed snapshot:

      python scripts/engineering/ci/duplicate_run_coverage.py \
        --snapshot reports/quality/dashboard-adaptive-profile-run-snapshot.json \
        --json-out reports/quality/dashboard-adaptive-profile-duplicate-runs.json \
        --md-out reports/quality/dashboard-adaptive-profile-duplicate-runs.md \
        --check

  The command compares the regenerated artifacts with the committed ones and
  prints OK for the registry and for the mirror. It exits 1 as soon as one of
  them drifted.
- The equivalence proof of one pair is readable in
  reports/quality/dashboard-adaptive-profile-duplicate-runs.json: the
  verdict field is identical_tree, equivalent_inputs, distinct_inputs or
  unknown, and the rule_decision field of the same pair is duplicate only
  when the trees match, the recorded PR changes trigger the workflow and
  every observed PR run for the head has a usable result.
- A pair whose pull request base is unknown carries the state
  pr_diff_status other than compared and a null pr_changed_file_count. A
  zero count always means a comparison that really ran.
- The published markdown mirror is rendered from that registry, so the .md
  file cannot drift away from the .json file.
- The duplicate-run-guard job publishes its decision in the job summary of
  every push run. The three heavy jobs keep running unless the guard
  published skip=true. In report mode skip stays false, so a trial merge of
  the rule does not cancel or skip any heavy job.

## Rollback/Recovery

- Report mode is the default and needs no rollback: the guard publishes a
  decision and never skips a job.
- Suppression is enabled by the repository variable
  DASHBOARD_ADAPTIVE_DEDUP_MODE=enforce. Removing that variable restores
  report mode with one repository settings change.
- A code rollback of the rule is one revert of the rule pull request. The rule
  touches only .github/workflows/dashboard-adaptive-profile.yml.
- A failed guard never removes coverage: the heavy jobs are skipped only when
  the guard published skip=true, and a failed guard publishes no output. The
  red guard job is the only signal that the decision was not taken.

## Post-incident

- A red duplicate-run-guard job means the decision could not be taken. The
  push lane still ran, so no coverage was lost. Re-run the same push after the
  API problem is over.
- A skip=true decision that turns out to be wrong is reverted by removing the
  repository variable and by re-running the lane with workflow_dispatch.
- The decision requires at least one successful observed pull request run
  whose checkout tree equals the push tree and whose suppressed heavy jobs
  all succeeded. Every successful observed run for that head must have a
  readable checkout tree; if any of them is unreadable, `_observed_runs_cover_tree`
  keeps the push lane even when another run already matches. An in-progress,
  missing, failed, neutral or cancelled PR run also keeps the push lane, even
  when another observed run for the same head already succeeded. The decide
  path accepts only checkout-command evidence from job logs (not a bare fetch
  line). When a finished PR run later turns out to have checked a different
  merge tree than the current merge-ref, the guard keeps the push lane.
- Known residuals before `DASHBOARD_ADAPTIVE_DEDUP_MODE=enforce` (default
  remains `report`):
  - **Addressed on tip:** per-job coverage for every suppressed heavy job,
    including both `dashboard-geometry` matrix profiles
    (`REQUIRED_SKIP_JOB_NAMES`); success-only + mixed failure/neutral keep
    the push lane; fail-closed unreadable trees; `commit_tree` errors;
    strict checkout-command parsing (no fetch-only fallback on decide).
  - **Deferred residual:** even with `strict=True`, checkout identity still
    comes from job logs, not a dedicated Actions checkout attestation API.
    That residual is accepted only when the owner explicitly enables
    enforce; until then report mode must stay on.
- The registry under reports/quality/ is always regenerated from a fresh
  collection. It is never edited by hand.

## Compliance

- Owner: BioETL Team. Status: active. Version: 1.2.3. Last verified:
  2026-12-10.
- Runtime profile: Local-Only single-instance (ADR-010), local filesystem
  storage, MemoryLock. The change adds no Docker, Redis or external
  orchestration requirement.
- Permissions: the guard reads actions, contents and pull_requests. No
  workflow and no job gains a write permission.
- The collector is registered as a supporting script, so the active script
  budget does not grow.
- No .env file, secret or repository variable is created by the change. The
  mode switch is a repository variable that the owner sets explicitly.
- Governance invariants:
  - pr-gate-complete and bioetl/no-partial-tree are unchanged, together
    with their owners.
  - The main branch rules are unchanged.
  - The Skills Consistency workflow is unchanged.
  - push stays enabled for every branch; nothing is disabled globally.
  - No check is started in bulk by this change.
