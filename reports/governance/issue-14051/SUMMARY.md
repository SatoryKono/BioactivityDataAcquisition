# Issue #14051 — Tag policy inventory and restore proof

**Captured:** 2026-12-09 (UTC)  
**Source commit at capture:** see `tag-registry.json` → `source_commit`  
**Production tags mutated:** no  
**GitHub Releases created:** no  
**Ruleset 26429996 changed:** no  
**`release.yml` state:** unchanged (`disabled_manually`, #11182)

## Verdict

| Gate | Result |
| --- | --- |
| Fresh tag registry (366 tags) | PASS |
| Object backup with SHA-256 | PASS (bundle `0a53108465dc…`; packs listed in `tags-object-backup.packs.sha256`) |
| Isolated restore (light + annotated + full set) | PASS — 366/366 names, tag-object SHA, peeled SHA |
| Policy accepted in docs | PASS — `docs/00-project/governance/09-git-tag-policy.md` |
| Existing tags / Release / `main` unchanged | PASS |
| Archive cleanup / ruleset activation | Deferred (separate changes only) |

## Snapshot totals

| Metric | Count |
| --- | --- |
| Tags | 366 |
| Annotated (`tag` objects) | 32 |
| Lightweight | 334 |
| `archive/*` | 277 |
| `evidence/*` | 48 |
| `qualify/*` | 15 |
| Milestone / recovery / audit / other | 26 |
| `v*` release tags | 0 |
| GitHub Releases | 0 |
| Known consumers (exact/prefix) | 29 |
| Not ancestor of `origin/main` | 309 |
| Cleanup candidates (not authorized) | 277 archive links |

## Artifacts

| File | Role |
| --- | --- |
| `tag-registry.csv` / `tag-registry.json` | Full registry: name, ref type, tag-object SHA, peeled SHA, origin, consumers, class decision |
| `class-decisions.md` | Per-class retain / future-cleanup rules |
| `tags-backup.bundle.sha256` | SHA-256 of the Git tags object bundle |
| `tags-object-backup.packs.sha256` | SHA-256 of packs from the local bare clone used as object store |
| `restore-test-journal.json` | Isolated restore journal (`result: PASS`) |
| `backup/README.md` | Where the binary bundle lives and how to re-verify |

## Object backup note

The tags bundle is ~1.8 GiB (`git bundle create … --tags`). It was built and
verified under `/tmp/issue-14051-tag-backup/tags-backup.bundle` (ephemeral).
Copy into the Cursor artifacts mount failed with `fsync … Invalid argument`.
`/tmp` does **not** satisfy the cleanup gate: operators MUST copy the bundle
to durable off-tree storage, re-check SHA-256 there, then treat that path as
the backup. A SHA list alone is not a backup. See `backup/README.md`.

## Restore proof (samples)

- Lightweight: `archive/branch-consolidation-20261003/remote/11q` →
  `443ee919221d2b978ff6142f955a61aece97dcac`
- Annotated: `archive/master20260820-1/39afa7c364de` tag object
  `b2db33e296d74b8a6f81e9bb736a1f2688990860` peels to
  `39afa7c364de925e9e4ae04be73c425424cd9628`

Full comparison: `restore-test-journal.json`.

## Policy pointer

Canonical policy: [`docs/00-project/governance/09-git-tag-policy.md`](../../../docs/00-project/governance/09-git-tag-policy.md).
