# Tag object backup — #14051

## What counts as a backup

A Git object store that can recreate `refs/tags/*` with matching tag-object
SHA, peeled commit SHA, and original names. A CSV/JSON of SHAs is **not** a
backup.

## Produced artifacts (2026-12-09)

| Artifact | Location | SHA-256 file |
| --- | --- | --- |
| Tags bundle (`git bundle create … --tags`, ~1.8 GiB) | Operator machine: `/tmp/issue-14051-tag-backup/tags-backup.bundle` at verification time | [`../tags-backup.bundle.sha256`](../tags-backup.bundle.sha256) |
| Bare clone packs | `/tmp/issue-14051-tag-backup/tags-object-backup.git/objects/pack/` | [`../tags-object-backup.packs.sha256`](../tags-object-backup.packs.sha256) |

The multi-gigabyte binary is **not** committed to `main` (size + `/reports/*`
hygiene). Cursor artifacts storage rejected the large copy (`fsync: Invalid
argument`). Before any archive cleanup PR, copy the bundle to durable storage
and re-check:

```bash
sha256sum -c tags-backup.bundle.sha256
git bundle verify tags-backup.bundle
```

## Re-run isolated restore

```bash
git init --bare /tmp/tag-restore-lab.git
git --git-dir=/tmp/tag-restore-lab.git fetch tags-backup.bundle 'refs/tags/*:refs/tags/*'
# Compare for-each-ref objecttype/objectname/*objectname against production
```

Expected: 366 tags, 32 annotated, 334 lightweight, zero mismatches
(see [`../restore-test-journal.json`](../restore-test-journal.json)).
