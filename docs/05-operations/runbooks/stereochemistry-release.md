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
is therefore absolute (+0.05 ms), and the relative budget applies above it. A
real regression of the disabled path still fails the gate.

### Status composition

A Go requires real stereochemistry outcomes. The pinned corpus keeps refusals
on purpose: 34 disconnected inputs and the adapter's own refusal reasons
(multicomponent input, enumeration inconclusive, legacy dependent stereo,
embedding inconclusive, unsupported stereochemistry). Documented refusals are
therefore allowed inside the bounded share above, and the gate still fails
when the successful-computation share collapses, when an undocumented status
appears, when the toolkit is unavailable, or when the limit_exceeded share
exceeds its budget. A corpus record is never filtered after measurement.

## Procedure

Run the following in the chemistry environment with the recorded approval
reference from issue #13955.

```bash
python -m tests.benchmarks.stereochemistry_measurement   --approval-reference '<approval-reference>'   --output reports/stereochemistry/performance.json
```

The approval reference identifies the recorded decision. For the release
candidate of issue #13955 it is the maintainer decision of 2026-12-11 that
restates the latency and throughput limits from the measurements and keeps the
disabled-mode, memory, limit_exceeded and refusal-share criteria.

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

Issue #13955, candidate `5b3f494ab535c9248f779883b9ca6c00ce898559`.

| Item | Value |
| --- | --- |
| Decision | **Go** for the opt-in release gate; production stays disabled |
| Measured SHA | `5b3f494ab535c9248f779883b9ca6c00ce898559` |
| Environment | Windows-10-10.0.19045-SP0, Python 3.13.7, RDKit 2026.9.3, 20 logical CPUs |
| Corpus | `tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json`, ordered record SHA-256 `9fb0ef91171f13a7d0f5b5d2b6dbd9301c1baf9831ac22a04840a6cfbbe0e433`, 1000 rows (980 ChEMBL / 20 PubChem) |
| Approval reference | issue #13955 maintainer decision of 2026-12-11 |
| Failed checks | none |

| Scenario | p50 (ms) | p95 (ms) | Throughput | Peak RSS delta | limit_exceeded |
| --- | --- | --- | --- | --- | --- |
| baseline_disabled | 0.001 | 0.001 | 620308.9/s | +0.1 MB | 0.0% |
| candidate_disabled | 0.001 | 0.001 | 963298.3/s | +0.1 MB | 0.0% |
| enabled_cold | 32.704 | 205.178 | 9.8/s | +30.1 MB | 0.1% |
| enabled_warm_1000 | 29.746 | 181.872 | 10.5/s | +5.6 MB | 0.1% |
| enabled_resident_warm_200 (diagnostic) | 0.787 | 1.363 | 10.2/s | +0.0 MB | 0.0% |

Disabled mode imported no RDKit. Successful computations cover 908 of 1000
records (474 computed, 434 achiral); documented refusals are 9.1%, inside the
15% ceiling; one record reached the limit_exceeded budget.

Executed checks: 189 stereochemistry tests PASS; scoped coverage gate PASS
(94.67% aggregate, every module at or above 85%); Ruff over src, tests and
scripts PASS; import-linter PASS; physical Delta migration, repeated writes,
old and new readers, snapshot restoration and rollback rehearsal on temporary
copies PASS for the ChEMBL molecule and the PubChem compound pipeline.

Unexecuted legs: the ubuntu-latest base-no-rdkit and chemistry-linux legs and
the windows-latest chemistry leg of the stereochemistry matrix run in the pull
request CI on the same candidate. A single local microbenchmark is not a
statistical performance guarantee, and the resident-200 scenario is diagnostic
only.

## Compliance

Keep the source SHA, ordered corpus digest, toolchain version and rollback
results with the release decision. Confirm the performance limits through a
maintainer record before launching the benchmark; the record for issue #13955
is the maintainer decision of 2026-12-11 that restates the latency and
throughput limits from the measurements. The matrix exercises temporary Delta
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
