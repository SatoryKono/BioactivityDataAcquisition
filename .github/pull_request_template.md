## Summary

<!-- What changed, why, and which issues does this close? -->

## Validation

<!-- Commands, results, and any checks skipped with reasons. -->

## Risk and rollback

<!-- Compatibility, affected layers, and how to revert. -->

## Before merge

- [ ] Link successful `pr-gate-complete` and `bioetl/no-partial-tree` on the current PR head SHA.
- [ ] Check the applicable requirements below and record evidence for architecture, debt, gate or refactor changes.

<details>
<summary>Code, tests and documentation checklist</summary>

## Test plan

- [ ] Unit tests pass (`pytest tests/unit/`)
- [ ] Architecture tests pass (`pytest tests/architecture/`)
- [ ] Type check passes (`mypy --strict src/bioetl/`)
- [ ] Manual verification (describe below if applicable)
- [ ] No new import boundary violations (ARCH-001) or hardcoded secrets (AP-005)
- [ ] Public functions have type annotations (TYPE-001); new code has tests (TEST-002)
- [ ] Docs: update `Last verified` where re-verified, regenerate affected surfaces
      (`generate-cleanup-inventory --update` plus family commands), and verify `--check`.

</details>

<details>
<summary>Required for architecture, debt, gate or refactor changes</summary>

## Architecture verification evidence

- Before metrics:
- After metrics:
- Gates / verification:
- Outcome: `improved` / `unchanged` / `worsened`
- Justification (required for `unchanged` or `worsened`):

## Compatibility / tech-debt prevention (TD-10)

Keep twin / transition / expired compatibility metrics at zero:

- [ ] No new transition shims, twin modules, or package-root compatibility facades
      without inventory updates and owner review
- [ ] No first-party `src` imports of `bioetl.infrastructure.config` package root
      (see `docs/02-architecture/compatibility/infrastructure-config-package-root-sunset.md`)
- [ ] No debt budget / threshold / exemption growth (shrink-only scorecard)
- [ ] Permanent public CLI/composition entrypoints stay inventory-listed (not “dead code”)

</details>

<!-- For widespread early failures inspect dependency-preflight first
     (reports/ci/dependency-preflight.log); otherwise inspect the first failing
     lane or No partial-tree commits for the current head. -->
