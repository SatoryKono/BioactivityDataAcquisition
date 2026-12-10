______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Priority: P2
Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: 2026-12-10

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
- Record maintainer approval of the proposed limits before running the benchmark.
  Keep the approval reference with the measurements. Exceedance means No-Go.

| Check | Proposed limit |
| --- | --- |
| Disabled vs baseline | p50 +5%; p95 +10%; sampled peak RSS +10 MB; no RDKit import |
| Enabled cold | p50 <=10 ms; p95 <=25 ms; >=100 structures/s |
| Enabled full-corpus warm | p50 <=5 ms; >=200 structures/s |
| Enabled any scenario | sampled peak RSS delta <=150 MB; limit_exceeded <=5% |

## Procedure

Run the following in the chemistry environment with the recorded approval
reference from issue #13955.

```bash
python -m tests.benchmarks.stereochemistry_measurement   --approval-reference '<approval-reference>'   --output reports/stereochemistry/performance.json
```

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

Current decision is **No-Go** pending documented approval, measurements and CI.
Use evidence from the exact candidate. The final decision must identify
the candidate SHA, environment, corpus digest, actual checks and any failures or
unexecuted platform legs.

## Compliance

Keep the source SHA, ordered corpus digest, toolchain version and rollback
results with the release decision. Confirm the performance limits through a
maintainer record before launching the benchmark. The matrix exercises
temporary Delta copies only.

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
