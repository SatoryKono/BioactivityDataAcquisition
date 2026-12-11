______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Priority: P2
Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: 2026-12-11

______________________________________________________________________

# STEREO-06 acceptance and release gate

## Trigger

Use for issue #13955 acceptance of opt-in compound stereochemistry. This is not
permission to migrate or enable production. Default pipeline behavior is unchanged.

## Impact

Incorrect activation can change physical Delta layouts, counts and ADR-014
content hashes. Priority P2; preserve prior snapshots and configuration.

## Preconditions

- STEREO-03 (#13952), STEREO-04 (#13953) and STEREO-05 (#13954) must be accepted
  on the exact release candidate. A closed issue with an unmerged implementation
  is not evidence that production contains that dependency.
- Both providers and Silver/Gold physical writers must pass copy-only migration,
  repeated writes, old/new reader and snapshot restoration contracts.
- Base-no-RDKit, chemistry Linux and chemistry Windows legs are required.
  Every applicable coverage scope retains the >=85% floor. Canonical mypy,
  Ruff and import-linter are not replaced with permissive stand-ins.
- Record maintainer approval of the limits before running the benchmark.
  Keep the approval reference with the measurements. Exceedance means No-Go.
- The latency and throughput limits below are the maintainer decision of
  2026-12-11 in issue #13955, restated from the measured release candidate on
  the pinned corpus with the default POLYCYCLIC embedding policy. A limit is
  never raised inside a run. The disabled-mode budget, the memory budget and
  the limit_exceeded share keep their earlier approved values.

| Check | Approved limit |
| --- | --- |
| Disabled vs baseline | p50 +5%; p95 +10% above the 1 ms timer-noise floor, otherwise p50/p95 +0.05 ms absolute; sampled peak RSS +10 MB; no RDKit import |
| Enabled cold | p50 <=45 ms; p95 <=300 ms; >=7 structures/s |
| Enabled full-corpus warm | p50 <=50 ms; >=6 structures/s |
| Enabled any scenario | sampled peak RSS delta <=150 MB; limit_exceeded <=5% |
| Enabled status composition | documented refusals <=15% of records; successful computations >=85% |

### Disabled-mode timing

The disabled path performs no work, so its latency sits at the timer
resolution: the measured baseline p95 is 0.0006 ms and one timer tick already
exceeds a relative tolerance. Below the 1 ms noise floor the disabled budget
is therefore absolute: the candidate must stay within +0.0500 ms of the
baseline. With the measured baseline p95 of 0.0006 ms the effective threshold
is 0.0506 ms, so a regression inside that allowance passes the gate. The
relative budget (p50 +5%, p95 +10%) applies above the noise floor. A
regression that crosses the applicable threshold still fails the gate.

### Status composition

A Go requires real stereochemistry outcomes. The pinned corpus keeps refusals
on purpose: 34 disconnected inputs and the adapter's own refusal reasons
(multicomponent input, enumeration inconclusive, legacy dependent stereo,
embedding inconclusive, unsupported stereochemistry). Documented refusals are
therefore allowed inside the bounded share above, and the gate still fails
when the successful-computation share collapses, when an undocumented status
appears, when the toolkit is unavailable, or when the limit_exceeded share
exceeds its budget. A corpus record is never filtered after measurement.

The measurement keeps the refusal reason of every record, so a broken
computation cannot hide inside the bounded refusal share:

- `toolkit_calculation_error` is a failed computation, not a documented corpus
  refusal. It is rejected on its own, outside the refusal share.
- A refusal reason outside the documented set is rejected as an undocumented
  refusal, even when the share limit is not exceeded.

## Procedure

Run the following in the chemistry environment with the recorded approval
reference from issue #13955.

```bash
python -m tests.benchmarks.stereochemistry_measurement   --approval-reference '<approval-reference>'   --output reports/stereochemistry/performance.json
```

The approval reference identifies the recorded decision. For the release
candidate of issue #13955 it is the maintainer decision published as a comment
in issue #13955 with its exact UTC timestamp. The decision restates the latency
and throughput limits from the measurements and keeps the disabled-mode,
memory, limit_exceeded and refusal-share criteria. The decision is published
before the benchmark run, so the run is measured against limits that were
already approved.

Worker stdout holds JSON. Stderr reports start, bounded progress and
completion. Exceedance writes a No-Go report and exits with status 1.
A worker error leaves the performance gate incomplete.


The [corpus provenance](../../../tests/benchmarks/fixtures/README.md) and
[fixed dataset](../../../tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json)
are version-controlled. This 980 ChEMBL / 20 PubChem convenience sample is not a
representative population. No post-measurement filtering is permitted.

Baseline is the same frozen runtime, disabled in a fresh process, not comparison
to an unverified main checkout. The platform check preserves the existing directory
sync behavior. Every benchmark scenario
runs separately with one policy and RDKit 2026.9.3. Full-corpus warm includes all
1000 structures and exposes LRU-256 eviction; resident-200 is diagnostic only.
RSS is a 5 ms sampled peak, not an exact high-water measurement. A single local
microbenchmark is not a statistical performance guarantee.

Workflow: `.github/workflows/stereochemistry-matrix.yml`. It runs canonical
quality tools, native/property tests and physical Delta contracts. Optional
workflow_dispatch runs the performance gate when given both the benchmark flag and
the approval reference. The workflow uploads the measurements even when a limit fails.

## Verification

The decision is recorded in the acceptance record section below and in issue
#13955. Use evidence from the exact candidate. The decision must identify the
candidate SHA, environment, corpus digest, actual checks and any failures or
unexecuted platform legs.

## Acceptance record

Issue #13955. The record below is written only after the release candidate
passes the three mandatory platform legs and the benchmark is repeated on that
exact candidate with the limits approved before the run. Until both are true
the decision stays pending.

An earlier measurement exists for commit
`5b3f494ab535c9248f779883b9ca6c00ce898559`. It is not an acceptance record:
the limits of this run were approved after that measurement, and the mandatory
platform legs of the pull request ran on a different revision
(`789239f10ed56ec9bf29263e2981e5a7c6148cfe`).

| Item | Value |
| --- | --- |
| Decision | pending — the three mandatory platform legs and the benchmark run on the exact release candidate are not yet recorded |
| Measured SHA | pending |
| Environment | pending |
| Corpus | `tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json`, ordered record SHA-256 `9fb0ef91171f13a7d0f5b5d2b6dbd9301c1baf9831ac22a04840a6cfbbe0e433`, 1000 rows (980 ChEMBL / 20 PubChem) |
| Approval reference | maintainer decision published as a comment in issue #13955 with its exact UTC timestamp |
| Failed checks | pending |

Executed checks of this change: the stereochemistry test selection PASS; Ruff
over src, tests and scripts PASS; import-linter PASS; the measurement keeps the
refusal reason of every record and rejects a toolkit calculation error outside
the bounded refusal share.

## Compliance

Keep the source SHA, ordered corpus digest, toolchain version and rollback
results with the release decision. Confirm the performance limits through a
maintainer record before launching the benchmark; the record for issue #13955
is the maintainer decision comment with its exact UTC timestamp, published
before the benchmark run and referenced by the approval reference of the
measurements. The matrix exercises temporary Delta
copies only.

## Rollback

1. Keep production disabled unless every release gate is satisfied.
2. Rehearse on copies: disable calculation; verify legacy fields and hash policy
   remain unchanged. Schema shape alone is not rollback evidence.
3. Restore the prior versioned snapshot while retaining the nullable additive
   layout; compare all legacy values and null semantics with real Delta readers.
4. Re-run both providers through Silver and Gold, including repeated writes.
5. Do not delete columns, backfill or change production metadata here.

## Post-incident

Preserve reports and failed checks, record dependency revisions and reopen
release approval after policy/toolkit/schema changes. A failed performance gate
must not become an opt-in production Go without a new decision.
