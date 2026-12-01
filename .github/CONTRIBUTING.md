# Contributing to BioETL

## Quick Start

```bash
# 1. Clone and install
# Clone the canonical repository or your fork, then verify origin:
cd D:/github
git clone <repo-url>
cd BioactivityDataAcquisition
git remote -v
uv sync --extra dev --extra tests --extra tests_full --extra tracing
# Windows/.venv-win fallback (see scripts/engineering/dev/setup_env_windows.ps1):
# .venv-win/Scripts/python.exe -m pip install -e ".[dev,tests,tests_full,tracing]"

# 2. Run checks before any changes
make lint && make test

# 3. After changes
make lint && make test && git commit
```

## Essential Reading

Before contributing, read these documents:

| Document                                                           | Purpose                           |
| ------------------------------------------------------------------ | --------------------------------- |
| [docs/00-project/NORMATIVE_SOURCES.md](../docs/00-project/NORMATIVE_SOURCES.md) | Normative stack index (start here) |
| [docs/00-project/RULES.md](../docs/00-project/RULES.md)            | Project constitution (MUST read)  |
| [docs/01-requirements/REQUIREMENTS.md](../docs/01-requirements/REQUIREMENTS.md) | Testable requirements (MUST read) |
| [AGENTS.md](../AGENTS.md)                                          | Development workflow and patterns |
| [docs/00-project/00-map.md](../docs/00-project/00-map.md)          | Documentation navigator           |
| [GitHub Policy](../docs/00-project/governance/05-github-policy.md) | CI/CD, branch protection, reviews |
| [GitHub Label Taxonomy](../docs/00-project/governance/github-label-taxonomy.md) | Labels, issue intake, Wiki ownership |

## Workflow

1. **Create branch** from `main`
1. **Prefer an isolated worktree** for non-trivial tasks
1. **Read** relevant sections of RULES.md
1. **Implement** following architecture constraints
1. **Test** (`make test` before AND after changes)
1. **Lint** (`make lint`)
1. **Commit** using Conventional Commits format

For the full local GitHub workflow, including worktrees, sync/rebase, PR creation, and cleanup, see:

- [docs/03-guides/github-local-workflow.md](../docs/03-guides/github-local-workflow.md)
- [GitHub branch naming and lifecycle policy](../docs/00-project/governance/05-github-policy.md#1-branch-strategy)

### Governed local worktrees

Local BioETL Git trees belong only inside `D:\github`, including older,
review and recovery checkouts. New worktrees are one task child of
`D:\github\BioactivityDataAcquisition-worktrees`. Do not use `.worktrees`,
`.codex/worktrees`, `%TEMP%`, cloud folders or another drive for these trees.
Hosted CI checkouts are remote workflow inputs, not workstation worktrees.

From a clean primary checkout, install the governed entrypoint once:

```powershell
python -B -m scripts.engineering.repo worktree --install-helper
python D:/github/BioactivityDataAcquisition/.git/hooks/bioetl-create-worktree.py issue-123 --validate-only
```

Use Windows Python (from WSL, invoke Windows Python); Git and Python are the only
helper dependencies. `--validate-only` checks physical paths without Git calls,
files, or a new tree. Slugs use letters, digits, `.`, `_`, `-`; device names,
traversal, existing destinations and redirected roots are rejected.

After **explicit per-task user approval for creating only the tracked root
`.env.example`**, creation may use:

```powershell
python D:/github/BioactivityDataAcquisition/.git/hooks/bioetl-create-worktree.py issue-123 --env-example-approved
```

The flag records prior consent; it does not grant it. Real `.env` is never
copied. Other tracked `.env*` files fail closed. The default branch is
`codex/<task>` from an immutable `origin/main` commit. Branch/start-point values
accept simple ASCII ref names or commit SHA values, not arbitrary Git options or
revision expressions. `--existing-branch` attaches
without moving its ref; a concurrent ref move is reported without resetting it.
`--no-checkout` creates metadata only and is not permission to commit a partial
tree or later write an env file. Keep the full-tree gate before every commit.
Creation retains the shared `operation_guards.py` ancestor permit in process and
revalidates it immediately before Git. FAIL, ERROR and SKIP all block creation;
this check cannot eliminate a hostile filesystem race after validation.

Installation refuses an existing different local helper and never overwrites it.
Preserve that helper, compare it with the tracked implementation, and review its
migration explicitly; do not reset a dirty primary checkout to install it.
The implementation belongs in the primary checkout for a durable installation.
Direct `git worktree add` is forbidden even for metadata-only creation. Inspect
failed destinations before recovery; the helper never deletes them or foreign
work. Removing a worktree containing `.env*` needs its own explicit approval.

### Governance Metrics Note

- `check-c901` is the blocking baseline for new complexity debt.
- Scorecard file-size values describe **exemption debt** from `configs/quality/architecture_metric_exemptions.yaml`.
- Raw large-file counts like `>10 KB` or `>350 LOC` are **hotspot inventory**, not automatically blocking debt.
- When you need the structural size snapshot, use the canonical command in [`scripts/engineering/README.md`](../scripts/engineering/README.md) and treat the result as analysis/evidence unless a policy explicitly says otherwise.
- **Compatibility prevention (TD-10):** do not add transition shims, twin modules,
  or package-root compatibility facades without inventory updates. Transition /
  sunset / expired compat metrics and twin pairs must stay at **0**. Debt budgets
  are shrink-only. See PR template section *Compatibility / tech-debt prevention*
  and
  [`docs/02-architecture/compatibility/infrastructure-config-package-root-sunset.md`](../docs/02-architecture/compatibility/infrastructure-config-package-root-sunset.md).

## Commit Format

```
<type>(<scope>): <description>
```

**Types:** `feat`, `fix`, `refactor`, `docs`, `test`, `chore`

**Examples:**

- `feat(chembl): add activity pipeline`
- `fix(pubchem): handle rate limit 429`
- `docs: update architecture diagram`

## Architecture Constraints

### Layer Dependencies (MUST follow)

| From ↓ / To →      | domain | application | composition | infrastructure | interfaces |
| ------------------ | ------ | ----------- | ----------- | -------------- | ---------- |
| **domain**         | ✅     | ❌          | ❌          | ❌             | ❌         |
| **application**    | ✅     | ✅          | ❌          | ❌             | ❌         |
| **composition**    | ✅     | ✅          | ✅          | ✅             | ❌         |
| **infrastructure** | ✅     | ❌          | ❌          | ✅             | ❌         |
| **interfaces**     | ✅     | ✅          | ✅          | ❌             | ✅         |

### Key Rules

- **Dependency Injection**: Dependencies via constructor, not created inside classes
- **Composition Root**: `src/bioetl/composition/bootstrap/` is the only place for wiring
- **Adapter HTTP**: Provider/runtime HTTP goes through `UnifiedHTTPClient`; do not bypass it with direct client usage in adapters
- **Blocking I/O**: Use `run_in_executor` for blocking operations
- **Logging**: Use `structlog` with `run_id`, never `print()`
- **Secrets**: Environment variables only (`BIOETL_{PROVIDER}_{KEY}`)

Direct `interfaces -> infrastructure` imports are forbidden. If an interface
needs concrete runtime behavior, route it through composition-owned entrypoints
instead of importing infrastructure modules directly.

## Testing Requirements

| Type         | Directory             | Requirements                                           |
| ------------ | --------------------- | ------------------------------------------------------ |
| Unit         | `tests/unit/`         | No mocking domain entities, mock ports only            |
| Integration  | `tests/integration/`  | VCR.py for HTTP, sanitize secrets from cassettes       |
| Architecture | `tests/architecture/` | Validates layer imports, contracts, naming, governance |

**Coverage target:** ≥85% line coverage

Canonical integration / E2E / VCR execution policy, including replay vs refresh
rules and local/CI command paths, is documented in
[docs/03-guides/testing.md](../docs/03-guides/testing.md) and tracked in
`configs/quality/integration_vcr_policy.yaml`.

## Branch Protection / PR Validation

Do not push or merge directly to `main`.

<!-- policy-anchor:deployment-provider --> `deployment.provider` is `github_actions`. <!-- policy-anchor:ruleset-enforcement-mode --> Ruleset `13643213` is `enforcement: active` (GET 2026-11-06); rulesets `15730586` and `24517966` were deleted on 2026-11-02 (settings-audit phase 0). <!-- policy-anchor:stored-ruleset-contexts --> The active rule requires `pr-gate-complete` (GET 2026-11-06); the rule binds this context to GitHub Actions App 15368 (integration_id=15368). <!-- policy-anchor:target-gha-context --> Target `pr-gate-complete` is the context stored on ruleset `13643213` since 2026-11-02. <!-- policy-anchor:enforcement-verified-date --> Catalog `enforcement_verified_date` `2026-10-09` is not proof of active merge protection. <!-- policy-anchor:merge-block --> A successful `pr-gate-complete` does not by itself block merge; the active server rule requires it. An offline catalog match does not confirm live server rulesets. Positive/negative merge acceptance was not run in this audit.

The 2026-11-30 GitHub readback of active ruleset `13643213` shows two
required contexts from GitHub Actions App `15368`, with strict up-to-date
checks. `pr-gate-complete` is the fail-closed check run from
`.github/workflows/pr-required.yml`. `bioetl/no-partial-tree` is a commit status
published on the PR head by `.github/workflows/no-partial-tree-commits.yml`.
Verify both against the current PR head SHA. The manual review checklist below
remains an additional contributor requirement.

Leaf jobs such as `checks-complete`, `coverage-verify`, `type-check`,
schema governance, `detect-secrets`, and `root-hygiene` are consumed by the
aggregator. They are not independent GitHub-required contexts. Docs-only PRs
still materialize `pr-gate-complete`; path-scoped owners emit SHA-bound N/A
instead of leaving extra required checks Pending.

`import-linter.yml` emits `checks-complete` when its workflow runs, including
when Nightly calls it.

### Import-linter local repro

Canonical local command:

```bash
uv run lint-imports --config .importlinter
```

If `tests/architecture/test_layer_dependencies.py::test_import_linter_contracts`
skips locally, treat that as a degraded local environment and install the full
test capability set before trusting the result. Required CI exports
`BIOETL_REQUIRE_TEST_CAPABILITIES=1`, so missing `lint-imports`,
missing import-linter dependencies, or import-linter encoding/runtime failures
must fail fast there instead of silently skipping.


### Dependency Preflight Triage

If many jobs fail quickly, inspect `dependency-preflight` first.
Download and review `reports/ci/dependency-preflight.log` from its artifact and summary before debugging downstream jobs.

### Final CI for related PRs

Order related PRs by dependency and pick the next one ready for final CI.
Update that PR from `main` just before its final checks. After a merge, use
the new `main` tip for the next ready PR. Compare syncs, cancelled runs, and
elapsed time to merge against the baseline for a comparable series.

### Triage required PR checks

- In the PR **Checks** tab, open `pr-gate-complete` for the current head SHA.
  Follow the failed lane in that run and start with its first failed step.
- If `bioetl/no-partial-tree` fails, follow its commit status details to the
  **No partial-tree commits** run. If the status is missing, locate the run for
  the PR and verify that it published a status on the current head SHA.
- When triaging `checks-complete` in a run of `import-linter.yml`, read `lint`,
  `c901-governance`, and `arch-tests` in that order.

For a successful run, the optional `pr-gate-evidence-<head-sha>-<attempt>`
artifact contains the decision matrix, aggregate results and `pr-gate-review.md`.
Use the review file or Actions summary to identify the run attempt, inspect the
architecture job result, and open the exact-head commit statuses. Confirm
`bioetl/no-partial-tree` separately. For an expired artifact, inspect the same
run's summary and job results. The manual merge checklist still applies.

## Pull Request Checklist

- [ ] `make lint` passes
- [ ] `make test` passes (before AND after changes)
- [ ] No hardcoded secrets or paths
- [ ] Documentation updated if behavior changed
- [ ] Follows Conventional Commits format

### Manual merge gate (additional review checklist, #11180)

Owner: PR author executes; merging reviewer verifies each box. No merge to
`main` without all boxes checked and evidence linked in the PR.

- [ ] Required gates for this scope identified via
  `configs/quality/github_required_checks.yaml`
- [ ] Decision matrix produced locally and attached as
  `reports/quality/pr-gate-decisions.json` (same classifier CI uses;
  the classifier requires `GITHUB_OUTPUT`, point it at a scratch file):
  `GITHUB_OUTPUT=reports/quality/pr-gate-github-output.txt uv run --frozen --no-build python -m scripts.engineering.ci pr-gate classify --catalog configs/quality/github_required_checks.yaml --event-name pull_request --base-sha <merge-base> --head-sha <pr-head> --artifact reports/quality/pr-gate-decisions.json`
- [ ] Every `required` lane from the matrix executed locally; logs linked
- [ ] A second person reviewed the matrix and the lane evidence
- [ ] No direct push to `main`; merge only via PR with the above attached

## Getting Help

- **Bugs**: Use the canonical bug_report.yml Issue Form and include reproduction steps.
- **Features and questions**: Use the canonical feature_request.yml Issue Form.
- **Retention-sensitive cleanup**: Use the specialized cleanup form and linked runbook.
- **Security vulnerabilities**: Use the private Security Advisory contact in the issue chooser; never file secrets or exploit details publicly.

Blank public issues are disabled. Use canonical labels from the
[GitHub label taxonomy](../docs/00-project/governance/github-label-taxonomy.md);
legacy aliases are migration-only and MUST NOT be added to new work.

## RFC 2119 Keywords

- **MUST**: Absolute requirement, violation is a release blocker
- **SHOULD**: Strong recommendation, deviation requires justification in PR
- **MAY**: Optional, developer discretion

## Troubleshooting

### Common Issues

**1. "Watermark not found" errors**

- Check local state under `data/output/checkpoints/` and `data/output/bronze/`.
- Ensure `Watermark` class usage is consistent (use `Watermark.from_*` factory methods).

**2. "Lock acquisition failed"**

- BioETL runs in Local-Only mode and uses in-process/local lock implementations, not Redis.
- Check logs for `Lock lost` / `lock_acquisition_failed` messages and remove stale local state only if the run was interrupted.

**3. "Missing dependencies"**

- Re-sync the environment: `uv sync --extra dev --extra tests --extra tracing`.
- Or use the local virtualenv fallback if `uv` is unavailable.
- Check `pyproject.toml` for new groups.

**4. "ERROR: Missing required plugins: pytest-asyncio>=0.23, pytest-cov>=4.0"**

- Установите тестовые зависимости перед запуском: `make install` или `pip install -e .[tests]`.
- При использовании uv запустите `uv sync --extra tests --extra dev`.
- Убедитесь, что активировано корректное окружение (`uv run` или `source .venv/bin/activate`).

### Observability & Metrics

- Metrics are available at `http://localhost:8000/metrics`.
- Dashboards are in `grafana/dashboards/`.
- Tracing is disabled by default. To enable: `export BIOETL_OBSERVABILITY__TRACING_ENABLED=true`.
