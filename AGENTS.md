# BioETL AI Runtime Entry Point

This file is the root operating contract for AI runtime surfaces in this
repository.

## Canonical Precedence

Within repository instructions, use this priority for AI runtime behavior
and workflow conflicts (higher-level platform and explicit user instructions
still apply):

1. repository-wide root contract: `AGENTS.md`, with the aligned Junie entry
   contract `.junie/guidelines.md`; their permanent guardrails cannot be
   weakened by a runtime, profile, skill, memory sheet, or helper document
1. active runtime source for the current agent or skill — equal peers:
   - `.codex/agents/CODEX-RUNTIME.md`
   - `.junie/agents/JUNIE-RUNTIME.md`
   - `.devin/agents/DEVIN-RUNTIME.md` for Devin sessions
1. runtime profiles and skills in the matching runtime tree
   (`.codex/agents/py-*.md`, `.codex/skills/**`, `.junie/agents/py-*.md`,
   `.junie/skills/**`, `.devin/agents/*/AGENT.md`, `.devin/skills/**`)
1. `docs/00-project/NORMATIVE_SOURCES.md` (normative stack index)
1. `docs/00-project/RULES.md`
1. `docs/01-requirements/REQUIREMENTS.md`
1. accepted ADRs in `docs/02-architecture/decisions/`
1. docs mirrors and helper AI docs in `docs/00-project/ai/**` for navigation
   and guidance only

Docs mirrors MUST NOT redefine runtime behavior on their own.

A policy linked by this root contract owns only the delegated procedure; it
does not gain independent authority to change guardrails or precedence.
`POST_CHANGE_VALIDATION.md` owns the post-change procedure. Runtime
`Proof-or-Stop Closeout` requirements remain mandatory when applicable.
If sources conflict, cite both, apply this order, and record the bounded
resolution; an unresolved safety conflict is not permission to weaken a rule.

## Instruction Scope

| Layer | Scope and owner | Loading condition |
| --- | --- | --- |
| Root guardrails | This contract: secrets, authorized operations, debt, full Git tree, mirrors, validation | Always; also preserve the active user worktree-location restriction |
| Runtime adapter | Matching runtime map and native configuration | Active runtime only; configuration presence is not proof of loading |
| Profile | Matching role authority, inputs, outputs, handoff | Only when performing that role; never expands user authority |
| Skill | Task procedure and supported tool fallback | Selected by task/affected files; context tiers below still apply |
| Delegated policy | Post-change validation and source-owned contracts | Only the trigger delegated here or by the active runtime |
| Reference/mirror | Navigation, examples, token names and onboarding | Read as needed; cannot introduce behavior or an alternative priority |

Do not create a native rules directory or setting without version-specific
support evidence. Mandatory runtime mirrors are governed copies, not redundant
reference material to remove. Detailed procedures may move to a skill only
while their root trigger and resolvable entrypoint remain intact.

## Runtime Bootstrap

Before task actions, read the matching active runtime map named in Canonical
Precedence. Read only the current runtime, then select profiles and skills by
task. This is required instruction-driven reading, not a claim that a client
natively injects the Markdown map. A profile reference is not proof of native
agent registration; a skill catalog is not proof its body entered a prompt.

The selected map is the bootstrap for the context-tier table below. If client
identity or loading cannot be established, report NOT_PROVEN and retain the
root guardrails. Do not substitute a foreign runtime or enable an unqualified
adapter. See `docs/05-operations/runbooks/ai-rules-loading.md` for separate
presence, configuration, discovery, prompt-rendering and execution evidence.

## Required AI Context

Guardrails in this file (env, tech-debt budgets, root scratch, post-change,
response language) always apply. Load the rest by **task class**, not by
dumping RULES/ADR on every edit.

| Task class | Read | Memory |
| --- | --- | --- |
| generated-artifact rebind, date stamp, remote-main | `docs/05-operations/runbooks/generated-artifact-drift-workflow.md` + the touched reporter | `BIOETL_AI_MEMORY_MODE=off`; skip RAG / full `pre-task` |
| V1 docs/prompt | this file's guardrails + `docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md` docs slice | read-only optional |
| V2 focused code | + matching role/skill for SCOPE | `pre-task` |
| V3/V4 | full package: `docs/00-project/NORMATIVE_SOURCES.md`, `docs/00-project/ai/agents/guides/MEMORY_USAGE.md`, `docs/00-project/ai/memory/agent-memory.md`, role `memory-py-*.md`, `src/memory/DAILY_WORKFLOW.md` | `pre-task` required |

The Required AI Context table above is the single task-class matrix; profiles,
wrappers, and orchestration MUST NOT independently require a larger bootstrap.
Reuse an already-read source while its content and task scope remain current;
re-read when the source changes, scope expands, or evidence conflicts.

Select memory mode within user authority. `post-task`, session notes, promotion,
and persistent refresh require authorized `read-write` mode. When selected
pre-task must preserve a strict ban on file changes, use `read-only` with
`--skip-refresh-if-missing --skip-session-note` and set
`PYTHONDONTWRITEBYTECODE=1` before starting Python, directly or through a wrapper.
The two flags forbid temporary rebuilds. Missing retrieval artifacts stay DEGRADED and claims are verified
against source. Hash-only work uses `off`; if the user forbids retrieval itself, record that constraint and the
required pre-task as disabled, rather than claiming successful retrieval.
V2 and V3/V4 still require their matrix-selected pre-task and applicable checks;
a missing artifact or denied write capability does not lower the task tier.

Hash-only work does **not** require reading `docs/00-project/RULES.md` or the
ADR tree. V3/V4 keep that package. Select RULES/ADR slices through
`docs/00-project/NORMATIVE_SOURCES.md` when the task actually touches those
surfaces.

Coupled CI-family refresh (does **not** call `_ratchet_family_budgets`):
`python -m scripts.engineering.qa refresh-ci-drift-families`. Do not use
`python -m scripts.engineering.qa.refresh_governance_artifacts` for
telemetry/test-gov/flaky/evidence/remote-main/dataflow rebind.

## Environment Configuration

All AI agents and skills MUST use tokens and parameters from the repository root
`.env` file. The `.env` file is machine-local and secret-bearing:

- **MCP integrations:** Use MCP server tokens from `.env` (e.g., `DEEPWIKI_API_KEY`,
  `DEEPWIKI_ORGANISATION_ID`, `CONTEXT7_API_KEY`, `NEEDLE_API_KEY`, etc.)
- **GitHub operations:** Use GitHub tokens from `.env` (e.g., `GITHUB_TOKEN`,
  `GITHUB_PERSONAL_ACCESS_TOKEN`, `GITHUB_CDX_PERSONAL_ACCESS_TOKEN`)
- **LLM providers:** Use API keys from `.env` (e.g., `OPENAI_API_KEY`, `GROK_API_TOKEN`)
- **Search providers:** Use search API keys from `.env` (e.g., `BRAVE_API_KEY`)
- **Code quality tools:** Use tool tokens from `.env` (e.g., `QODO_API_KEY`, `SONARQUBE_TOKEN`)
- **Docker registry:** Use Docker Hub credentials from `.env` (e.g., `DOCKER_API_KEY`,
  `DOCKER_USERNAME`, `HUB_PAT_TOKEN`)

**Env file guardrail:** Agents and contributors MUST NOT create, edit, rename, move,
overwrite, or delete any `.env` file without explicit per-task user approval. Reading
`.env` files is permitted. If a task requires changes to `.env`, the agent MUST stop
and request explicit user permission first.

For the current consolidated environment configuration, see the consolidation
history in `docs/env/` (note: `docs/env/consolidated.env` was moved to `.env`).

## Response Language

- By default, answer the user in Russian when the user writes in Russian.
- The GitHub review body and all inline review comments produced through
  `gh pr review` or an equivalent GitHub API **MUST** be written in Russian,
  regardless of the surrounding conversation language.
- Keep code, commands, file paths, identifiers, API field names, and other
  technical literals in their valid original form.
- Outside GitHub review text, switch away from Russian only when the user
  explicitly requests another language.

## Post-Change Validation

For any write-capable task, follow
`docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md`.

Minimum expectation:

1. Re-scan impacted code/config/doc/runtime surfaces before finalizing.
1. Use repo search plus memory/evidence anchors to find related tests, docs,
   contracts, configs, and workflows.
1. Edit runtime source first, then sync docs mirrors when behavior or
   contributor guidance changed.
1. **Runtime mirror parity:** after changes under `.codex/agents/**`,
   `.codex/skills/**`, `.junie/agents/**`, or `.junie/skills/**`, run
   `bash scripts/ai/junie/check_junie_mirror.sh --check` and report the
   result. On native Windows equivalently:
   `.\.venv-win\Scripts\python.exe scripts/ai/junie/check_junie_mirror.py --check`.
   Divergences MUST be resolved before submit.
1. After changes under `src/bioetl/**/*.py`, refresh
   `reports/quality/module-coverage-inventory.json` field `source_tree_sha256`
   via `python -m scripts.engineering.qa report-module-coverage --allow-missing-coverage-xml`
   and run the architecture hash guard when feasible. On native Windows
   equivalently:
   `.\.venv-win\Scripts\python.exe -m scripts.engineering.qa report-module-coverage --allow-missing-coverage-xml`.
1. After markdown/docs changes that add, remove, or retarget local links, or
   that change `Owner:` / `Status:` / `Class:` headers, refresh
   `docs/reports/generated/documentation-cleanup-inventory.{json,md}` via
   `python -m scripts.docs generate-cleanup-inventory --update` and commit
   those artifacts with the docs change. On native Windows equivalently:
   `.\.venv-win\Scripts\python.exe -m scripts.docs generate-cleanup-inventory --update`.
   `--check` reads the working tree; skipping `--update` fails
   `test_documentation_cleanup_inventory_check_passes` and stops
   `architecture-fast`.
1. Report checks run, skipped checks, and mirror-sync status explicitly.

## Guardrails

- **Root scratch ban (RH5/RH6):** do not create root-level `_tmp_*.py`, `/_cr_*.py`,
  `/_publish_*.py`, ad-hoc `test_*.py`, or Windows device-name files such as
  `nul` / `NUL`. Prefer `scripts/**` or `reports/**`. Tracked root must stay
  ≡ `.github/root-allowlist.txt` (39 files). Local clutter: registry +
  `scripts/engineering/repo/cleanup_root_local_clutter.py`. See
  `docs/00-project/governance/root-local-clutter-cleanup.md`.
- BioETL remains local-only by default; do not introduce Docker, Redis, or
  external orchestration requirements unless the task explicitly requires them.
- `.codex/**` is the canonical Codex runtime source.
- `.junie/**` is the canonical JetBrains Junie runtime source and an equal peer
  to `.codex/**`. Tracked runtime subtrees MUST remain covered by the
  Codex–Junie parity contract; machine-local Junie history/state/cache remains
  untracked.
- `.devin/agents/**` and `.devin/skills/**` are the canonical tracked Devin
  runtime sources. Devin-specific behavior starts there and remains subordinate
  to the repository-wide governance stack; it MUST NOT be silently replaced by
  a Codex-only profile.
- Gemini is not a project runtime. Do not add root `GEMINI.md` or a tracked
  `.gemini/agents/**` or `.gemini/skills/**` tree. The only tracked file under
  `.gemini/` is `.gemini/config.yaml` (Gemini Code Assist on GitHub). It does
  not configure the OpenCode Meta Model surface (`opencode.json`,
  `.opencode/**`). Every other `.gemini/` file stays machine-local and is not
  a BioETL source of truth.
- `.claude/**` is not an active runtime source for Codex/Junie behavior in
  this change program and is treated as unavailable until a local checkout
  proves otherwise.
- `docs/00-project/ai/memory/mcp-memory.json` and
  `docs/00-project/ai/memory/gemini-memory.json` are machine-readable memory
  artifacts, not human source of truth.
- **УВЕЛИЧИВАТЬ бюджеты тех. долга ЗАПРЕЩЕНО** — технический долг может только уменьшаться или оставаться неизменным, увеличение бюджетов запрещено.
- **Full-tree commits only (#11709):** never commit from a partial checkout, sparse
  index, or reports-only worktree into shared history — every commit must carry
  the full top-level tree. Report-only snapshots go to PR artifacts or orphan
  branches never merged into `main`. Gate:
  `python scripts/engineering/repo/check_no_partial_tree.py --base origin/main --tip HEAD`.

## Local Git Tree Placement

All local BioETL checkouts, linked/detached worktrees, temporary, review and
recovery trees MUST stay physically inside `D:\github`. New worktrees go only
to `D:\github\BioactivityDataAcquisition-worktrees\<task>`. Resolve existing
ancestors, symlinks and junctions before creation or relocation; never redirect
the approved root. This also applies to older checkouts.

Create through `python D:/github/BioactivityDataAcquisition/.git/hooks/bioetl-create-worktree.py <task>`.
Direct `git worktree add`, including `--no-checkout`, is forbidden. Do not use
an automatic worktree mode whose path cannot be directed into the approved root.
The tracked implementation is `scripts/engineering/repo/create_worktree.py`;
bootstrap and migration instructions are in
[Governed local worktrees](.github/CONTRIBUTING.md#governed-local-worktrees).
Template checkout still requires per-task `.env.example` approval; this rule
does not relax the env guardrail or the full-tree commit gate.

## Dashboard Skill Routing

- Monitoring/Grafana is **optional** (ADR-010). Do **not** start
  `docker-compose.monitoring.yml` unless the user explicitly requests
  dashboard/render work. Default Docker surface is **main only** (health on
  `:8000`). Loki, Tempo, and Quarantine Explorer UI were removed.
- For BioETL Grafana screenshot refresh, render preflight, panel-audit,
  render-blocker diagnosis, dashboard JSON, query, variable, navigation, or
  operator-facing UX work, agents **SHOULD** use the matching runtime skill:
  `.codex/skills/observability-dashboard/` or the equal-peer
  `.junie/skills/observability-dashboard/`.
- For Prometheus alert or recording-rule edits, tests, or query diagnosis,
  agents **SHOULD** use `.codex/skills/observability-prometheus/` or
  `.junie/skills/observability-prometheus/`.
- Route operator-requested pipeline and workflow campaigns through
  `python -m scripts.ops run-report-campaign`. The default publishes and
  verifies the reports in Run Explorer. If preflight fails, stop and report
  the blocker. Use `--mode isolated` only after explicit user approval and
  an affirmative response at the interactive terminal prompt. Use the
  documented entry points for individual CLI commands and specialized QA
  procedures. Follow the [campaign runbook](docs/05-operations/runbooks/observability-checklist.md#publish-isolated-campaign-runs-to-run-explorer).

## OpenCode GitHub Repo Agent (Phase 1, subordinate surface)

- `opencode.json`, `.opencode/agent/**`, `.opencode/command/**` — OpenCode
  discovery surface, wired to the Meta Model API (`model_api/muse-spark-1.3-contributor`,
  key from `MUSE_API_KEY` (GitHub secret in CI, `.env` locally — значение
  никогда не копируется в репозиторий).
- `.github/workflows/opencode-pr-review.yml`, `opencode-triage.yml` — `workflow_dispatch`
  stubs only (#11012). They do not call `anomalyco/opencode/github`: that pin still
  downloads `releases/latest` and runs `curl | bash`. Write paths (`/oc`, `agent-fix`)
  stay disabled. Restore a review or triage step only with a digest-pinned installer.
- This surface is subordinate to the canonical precedence above; it MUST NOT
  redefine runtime behavior. BioETL guardrails (`.env` untouched, no Docker/Redis,
  tech-debt budgets only down, root hygiene) apply to every OpenCode agent.
- Key files agents should read: `README.md`, `CONTRIBUTING.md`,
  `docs/00-project/RULES.md`, `docs/01-requirements/REQUIREMENTS.md`, accepted
  ADRs in `docs/02-architecture/decisions/`.
- Provenance: `meta-model-cookbook/03_use_cases/11_github_repo_agent`
  (agent prompts verbatim, `AGENTS.md` SECURITY model merged here, not replaced).

## Amp Orb Agent (Phase 1, subordinate surface)

- `.agents/setup`, `.agents/resume` — Amp orb lifecycle hooks
  (https://ampcode.com/docs/orbs/customizing). `.amp/settings.json` — Amp
  workspace config (`amp.mcpServers`, `amp.skills.path`). Amp reads the root
  `AGENTS.md` natively; it has no runtime tree in this repository and MUST NOT
  gain one without a separate owner decision.
- Orbs are remote cloud sandboxes, not local checkouts: the `D:\github`
  worktree-placement rule does not apply to an orb checkout. The full-tree
  commit gate (`check_no_partial_tree.py`) and every other root guardrail
  apply in full. The orb environment is detectable via `AMP_ORB=1`.
- Secrets in orbs come from Amp project environment variables; `.env` MUST
  NOT be created or modified in an orb. This surface does not relax the env
  guardrail above.
- MCP in orbs is limited to the `amp.mcpServers` set in `.amp/settings.json`
  (memory, fetch, github — with the repository wrapper's exclude-tools list
  and lockdown mode). Fetch uses the separate Linux public-fetch-v1 launcher
  with hash-locked dependencies, public DNS and connected-peer checks,
  bounded redirects, no proxies or credentials, and fixed size/deadline limits.
  The registered Windows Fetch owner keeps its independent launcher.
  Memory in orbs runs with
  `BIOETL_AI_MEMORY_MODE=read-write` (owner decision, 2026-11-19); other
  surfaces keep their own memory-mode policy. Skills resolve from `.codex/skills/**` via
  `amp.skills.path`; do not copy skills into an Amp-specific tree.
- Ship on the Amp project is Custom Ship: run `make test-fast`, push a
  feature branch, open a PR with `gh pr create`, never merge. The default
  Ship behavior (push to the base branch) is forbidden for this repository.
- This surface is subordinate to the canonical precedence above; it MUST NOT
  redefine runtime behavior. BioETL guardrails (`.env` untouched, no
  Docker/Redis, tech-debt budgets only down, root hygiene) apply to every
  Amp agent.
- Tracking: issue #13216; runbook `docs/05-operations/runbooks/amp-orbs.md`.

## Related Files

- `docs/00-project/NORMATIVE_SOURCES.md`
- `docs/00-project/ai/agents/policy/AI_RUNTIME_MIRROR_OWNERSHIP.md`
- `docs/00-project/ai/agents/guides/MEMORY_USAGE.md`
- `docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md`
- `docs/00-project/ai/agents/policy/MCP_LOCAL_RUNTIME_CONFIG.md`
- `.github/copilot-instructions.md` (in-IDE + hosted Copilot coding agent)
- `docs/05-operations/runbooks/github-copilot-coding-agent.md`

## Env File Guardrail

- Любой `.env` файл (`.env`, `.env.*`) считается secret-bearing или machine-local surface.
- Agents and contributors **MUST NOT** create, edit, rename, move, overwrite, or delete any `.env` file without explicit per-task user approval.
- Reading `.env` files is permitted.
- Если задача требует изменения `.env`, исполнитель должен остановиться и сначала запросить явное разрешение пользователя.

## Required Task Clarification

Before implementing any new request, the agent handling the user conversation
MUST apply the repository's `grilling` skill. This applies to code, docs,
configuration, data, and external actions. Read-only investigation may begin
while clarification or confirmation is pending.

Read the skill from the active runtime's project tree
(`.codex/skills/grilling/SKILL.md`, `.junie/skills/grilling/SKILL.md`, or
`.devin/skills/grilling/SKILL.md`). If the runtime has no project skill tree,
read the Codex file as the shared procedure. Use the project file directly
when the client cannot invoke it natively or lists a same-named personal
skill. Treat an explicit `$grill-me` request as an alias for `$grilling`.

The agent MUST obtain confirmation of the shared understanding before
implementation. Explicit authorization covering the stated scope and
acceptance criteria counts as confirmation. Read-only requests may proceed
within their stated scope. A delegated agent uses the confirmed brief. An
already approved task keeps its confirmation, and a scope change reopens
only the decisions it affects. If confirmation is needed and no authorized
person can provide it, pause the implementation. An explicit user instruction
to proceed without questions applies within its scope and preserves all other
approval and access requirements.
