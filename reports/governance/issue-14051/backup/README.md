# Tag object backup — #14051

## What counts as a backup

A Git object store that can recreate `refs/tags/*` with matching tag-object
SHA, peeled commit SHA, and original names. A CSV/JSON of SHAs is **not** a
backup. A path under `/tmp` is verification-only until copied to durable
storage.

## Produced artifacts (2026-12-09)

| Artifact | Location | SHA-256 file |
| --- | --- | --- |
| Tags bundle (`git bundle create … --tags`, ~1.8 GiB) | Verification host (ephemeral): `/tmp/issue-14051-tag-backup/tags-backup.bundle` | [`../tags-backup.bundle.sha256`](../tags-backup.bundle.sha256) |
| Bare clone packs | `/tmp/issue-14051-tag-backup/tags-object-backup.git/objects/pack/` | [`../tags-object-backup.packs.sha256`](../tags-object-backup.packs.sha256) |

The multi-gigabyte binary is **not** committed to `main` (size + `/reports/*`
hygiene). Cursor artifacts storage rejected the large copy (`fsync: Invalid
argument`).

### Durable placement (required before cleanup)

Before any archive cleanup PR, the repository operator MUST:

1. Copy `tags-backup.bundle` to durable off-tree storage (operator-owned
   backup volume or equivalent; not `/tmp`, not the PR worktree).
1. Record the durable path and owner in the cleanup issue.
1. Re-check integrity from the directory that contains the bundle file
   (the `.sha256` sidecar names only `tags-backup.bundle`):

```bash
cd /path/to/durable/dir   # directory holding tags-backup.bundle
sha256sum -c tags-backup.bundle.sha256
git bundle verify tags-backup.bundle
```

Until that copy exists and the checksum passes there, §6 of
`09-git-tag-policy.md` is **not** satisfied.

## Re-run isolated restore

```bash
git init --bare /tmp/tag-restore-lab.git
git --git-dir=/tmp/tag-restore-lab.git fetch /path/to/durable/tags-backup.bundle 'refs/tags/*:refs/tags/*'
# Compare for-each-ref objecttype/objectname/*objectname against production
```

Expected: 366 tags total (32 annotated, 334 lightweight), including 277
`archive/*` names; 309 of 366 peeled commits are not ancestors of
`origin/main` (overlapping but distinct from the archive count). Zero
mismatches — see [`../restore-test-journal.json`](../restore-test-journal.json).
