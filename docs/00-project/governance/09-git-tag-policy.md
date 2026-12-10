______________________________________________________________________

Version: 1.0.1
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-12-10'

______________________________________________________________________

# Git Tag Policy (release vs archive)

*Accepted for #14051. Companion evidence:
[`reports/governance/issue-14051/`](../../../reports/governance/issue-14051/SUMMARY.md).*

This policy separates **release tags** from **archival / evidence links** without
losing reproducibility. It does **not** authorize enabling GitHub Releases,
publishing a first release, mutating `main`, enabling ruleset
`release-tags-v-protection` (26429996), or deleting existing tags.

## 1. Tag classes

| Class | Name pattern | Object type | Purpose | Retention |
| --- | --- | --- | --- | --- |
| `release` | `vMAJOR.MINOR.PATCH` (optional pre-release/build suffix per SemVer) | Annotated only | Immutable product release pin | Indefinite while the version is supported; never rewrite |
| `evidence` | `evidence/<topic>-…` | Lightweight or annotated | CI / report / acceptance evidence pin | Retain while any workflow, test, doc, package, issue, or external integration references it; otherwise retain until an explicit cleanup gate passes |
| `qualify` | `qualify/<campaign>-…` | Lightweight or annotated | Qualification / acceptance campaign pin | Same as `evidence` |
| `audit` | `audit/<tool>-YYYYMMDD` | Lightweight or annotated | Audit closeout marker | Retain; playbooks may create new dated tags |
| `archive` | `archive/<former-ref>-…` | Lightweight or annotated | Branch-hygiene / consolidation recovery link | Retain by default; cleanup only per §6 |
| `recovery` | `backup-*`, `restore-*` | Lightweight or annotated | Named recovery point | Retain; treat as durable |
| `milestone` | Historical markers (e.g. `naming_fix_*`, `silver_writer_refactor_*`) | Lightweight or annotated | Historical refactor milestones | Retain when consumers are unknown |
| `other` | Anything else | — | Unclassified | Retain; classify before any cleanup proposal |

Age alone, or the absence of a GitHub Release, **MUST NOT** justify deletion.

## 2. Release tags (`v*`)

### Creation

1. Release Manager freezes version, changelog, and candidate SHA per
   [release-checklist.md](../../05-operations/release-checklist.md).
1. Create an **annotated** tag on the approved SHA:
   `git tag -a "vX.Y.Z" <sha> -m "BioETL vX.Y.Z"`.
1. Push only that tag ref: `git push origin refs/tags/vX.Y.Z`.
1. Do **not** create a GitHub Release or enable `.github/workflows/release.yml`
   under this policy. Release workflow remains `disabled_manually` (#11182)
   until a separate owner decision.

### Protection (ruleset 26429996)

Live GET 2026-12-09:

| Field | Value |
| --- | --- |
| id | `26429996` |
| name | `release-tags-v-protection` |
| target | `tag` |
| include | `refs/tags/v*` |
| rules | `deletion`, `non_fast_forward` |
| enforcement | `disabled` |
| bypass_actors | none |

**Activation is a separate change** (not part of #14051):

1. Preflight: confirm no existing `v*` tags need rewrite; confirm admin rights
   for ruleset update; record current GET payload.
1. PUT `enforcement: active` on ruleset `26429996` only.
1. Verify GET shows `active`, then prove **server-side** enforcement on this
   production repository (a local `git push --dry-run` does **not** send
   updates and cannot exercise the ruleset). Prefer GitHub Rulesets
   “evaluate” / ruleset insights for a simulated delete or non-fast-forward
   update of `refs/tags/v*` against ruleset `26429996`. A disposable probe in
   a fork or throwaway repo that only mirrors the rule is rehearsal evidence
   only: it does **not** prove production enforcement and MUST be recorded as
   incomplete until production-side evaluation (or an owner-approved
   disposable probe on this remote) succeeds. Do not create probe tags on the
   production remote without that throwaway plan and owner approval.
1. Rollback: PUT `enforcement: disabled` with the preflight payload; re-GET.

Do not combine ruleset activation with archive cleanup or Release enablement.

### Rewrite / delete ban

- Release tags **MUST NOT** be force-moved or deleted.
- Fix-forward with a new SemVer tag when a release artifact is wrong.
- Emergency rollback of a **product** release is a version/publish decision,
  not a tag rewrite. Tag rewrite requires an explicit security/incident ADR and
  is out of scope here.

## 3. Evidence, qualify, audit

- Prefer exact SHA pins in workflows (`refs/tags/evidence/…`) over floating
  branch names when a run must reproduce a prior evidence tip.
- Known consumers as of the #14051 registry include:
  - `.github/workflows/import-linter.yml` → `evidence/issue-12474-*`
  - `.github/workflows/tests.yml` → `evidence/grafana-host-source-dd01e262e7-20261119`
  - CodeRabbit playbooks → `audit/coderabbit-YYYYMMDD`
- If consumers are unknown, **retain** the tag.

## 4. Archive tags

`archive/*` links are recovery pointers from branch hygiene and consolidation.
They are not releases.

- Creating new `archive/*` tags remains allowed for governed branch cleanup
  tooling after the tip is reviewed.
- Deleting `archive/*` is forbidden until §6 is satisfied.
- 309 of 366 tags (slice 2026-12-09) peel to commits that are **not** ancestors
  of `origin/main`; archive tips often carry unique history. A CSV of SHAs is
  not a backup.

## 5. Object backup requirement

Before any archival cleanup proposal:

1. Produce a Git object store that can restore tag refs (for example
   `git bundle create … --tags` or a bare clone containing `refs/tags/*`).
1. Publish SHA-256 of the backup artifact.
1. In an **isolated** repository (never production), restore and verify for
   every restorable tag:
   - original name
   - tag object SHA (annotated) or lightweight object SHA
   - peeled commit SHA (`tag^{}` / commit)
1. Record the journal under `reports/governance/`.

#14051 verified restore: 366/366 match — see
[`restore-test-journal.json`](../../../reports/governance/issue-14051/restore-test-journal.json).

A path under `/tmp` (or any ephemeral agent disk) is **verification evidence
only**, not durable backup. Cursor artifact mounts on 2026-12-09 rejected large
binary close (`Invalid argument` on fsync); that is a storage-placement
constraint. The published checksum is the integrity gate **after** the bundle
is copied to durable off-tree storage owned by the repository operator.

## 6. Cleanup authorization gate

Archive cleanup **MAY** be proposed only when **all** hold:

1. Object backup was copied to **durable** off-tree storage (not `/tmp`),
   SHA-256 was re-checked there, and the restore journal is `PASS` for every
   candidate against that durable copy.
1. Immediately before each delete, re-read the live production tag object SHA
   (and peeled SHA) and require an exact match to the restore-journal entry;
   abort that tag (and preferably the whole wave) on mismatch. Keep the
   check→delete interval short and under exclusive operator control so the
   ref cannot move between them.
1. Consumer scan covers CI workflows, docs, packages, issues/PRs, and known
   external integrations; result is `no known consumers` **or** consumers were
   migrated.
1. Class decision is recorded (`cleanup_authorized`) with owner + issue id.
1. Cleanup runs as its **own** change set — not mixed with ruleset activation,
   Release enablement, or `main` edits.
1. Tags with `consumer_status=unknown` or failed restore **MUST** remain.

This issue (#14051) stops at policy + inventory + restore proof.
`cleanup_candidate` in the registry means “eligible for a future gate”, not
“delete now”.

## 7. Out of scope (explicit non-actions)

- Enabling or dispatching `.github/workflows/release.yml`
- Creating the first `v*` tag or GitHub Release
- Changing ruleset `26429996` enforcement
- Deleting or rewriting any existing tag on the production remote
- Pushing to `main`

## 8. Related documents

- [05-github-policy.md](05-github-policy.md) — GitHub interaction / rulesets
- [release-checklist.md](../../05-operations/release-checklist.md) — release
  checkpoints
- [branch-hygiene-wave.md](../../05-operations/runbooks/branch-hygiene-wave.md)
  — branch cleanup (bundles tips; does not define tag classes)
- [github-actions-workflows.md](../../04-reference/github-actions-workflows.md)
  — `release.yml` keep-disabled
