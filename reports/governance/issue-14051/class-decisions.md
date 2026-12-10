# Class decisions — #14051

Decisions apply to the 2026-12-09 registry. None authorize deletion in this
change.

| Class | Count | Decision | Cleanup now? | Notes |
| --- | --- | --- | --- | --- |
| `release` (`v*`) | 0 | namespace reserved | n/a | First release out of scope; ruleset 26429996 stays `disabled` |
| `evidence` | 48 | retain | no | 27 `evidence/issue-12474-*` + 1 grafana host pin have CI consumers (28); plus `audit/coderabbit-20260806` → **29** known consumers total; remaining evidence tags retain (unknown ≠ delete) |
| `qualify` | 15 | retain | no | Qualification pins; no deletion without consumer migration |
| `audit` | 1 | retain | no | `audit/coderabbit-20260806` referenced by playbooks |
| `archive` | 277 | retain_pending_cleanup_gate | no | Marked `cleanup_candidate` only; requires object backup (done) **and** a separate authorized cleanup issue |
| `recovery` | 2 | retain | no | `backup-main-20260404`, `restore-phaseA-20260303-083029` |
| `milestone` | 23 | retain_unknown_consumers | no | Historical refactor markers |

## Known consumers (non-exhaustive scan)

| Pattern / tag | Consumer surface |
| --- | --- |
| `evidence/issue-12474-*` | `.github/workflows/import-linter.yml`, architecture tests, quality evidence doc |
| `evidence/grafana-host-source-dd01e262e7-20261119` | `.github/workflows/tests.yml` |
| `audit/coderabbit-*` | CodeRabbit playbook / scripts / Devin skill |

External package registries and third-party mirrors were not observed to pin
these tags; absence of evidence is recorded as `unknown`, not as permission to
delete.

## Separate follow-ups (not this PR)

1. Activate ruleset `release-tags-v-protection` (26429996) with rights check + rollback.
2. Archive cleanup wave after durable off-tree placement of the verified bundle.
3. First `v*` release / GitHub Release / `release.yml` enablement — owner decisions only.
