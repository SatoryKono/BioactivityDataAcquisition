# Memory Subsystem

This package is the canonical implementation home for the BioETL project memory
subsystem.

Architecture, ownership, security boundaries, and evidence gaps are documented
in
[`MEMORY_ARCHITECTURE.md`](../../docs/00-project/ai/memory/MEMORY_ARCHITECTURE.md).

The subsystem is intentionally **source-first**:

- canonical project truth stays in `src/bioetl/`, `docs/`, `configs/`,
  `tests/`, `.github/`, and `grafana/`;
- `src/memory/` stores memory-specific policy, catalog data, schemas,
  retrieval/layout logic, and derived memory artifacts;
- memory artifacts must never outrank code, configs, accepted ADRs, or active
  operational documentation.

## Architecture contracts

Repository-owned contracts include the surface registry
(`catalog/memory_registry.yaml`), common record and repository identity
(`records.py`, `scope.py`), persistence modes (`persistence.py`), atomic
storage (`storage.py`), security checks (`security.py`), immutable evidence and
decisions (`evidence.py`), bounded handoff (`handoff.py`), and consent-gated
user memory (`user_memory.py`).

External vendor conversation state is governed by
`catalog/vendor_memory_registry.yaml`. Documented policy is kept separate from
account-backed runtime verification; unexecuted deletion and isolation tests
remain explicitly `BLOCKED_EXTERNAL`, never silently promoted to verified.

## Implemented surfaces

The subsystem provides:

- policy files under `policy/`
- structured catalogs under `catalog/`
- artifact schemas under `schemas/`
- a validation entrypoint under `memory.tooling.validate`

Implemented retrieval and lifecycle surfaces include:

- deterministic graph ownership under `graph/`
- deterministic RAG manifests under `rag/`
- timeline/event memory under `timeline/`
- curated long-term memory under `curated/`
- episodic/session memory under `episodic/`
- operational refresh/prune tooling under `tooling/`

The versioned surface registry describes ownership and contracts. Source files
and passing tests do not attest automatic client loading, a current index, or a
live MCP endpoint. Runtime acceptance belongs in dated, source-bound receipts;
unqualified registry entries remain `NOT_PROVEN`.

Combined `memory.query all` and `pre-task` preserve each available retrieval
layer. An unavailable RAG or timeline layer produces partial results marked
`degraded`; the CLI exits with code 1. Single-layer queries retain their strict
missing-artifact errors. After default-path resolution, single-layer dispatch
skips readiness probes for the unrequested layer. Strict read-only flags prevent
recovery writes.

## Validation

Run:

```bash
python -m memory.tooling.validate
python -m memory.tooling.validate --include-working-tree-junk
```

The validator checks:

- required scaffold files exist
- YAML and JSON resources parse successfully
- schema files expose basic JSON Schema contracts
- source priority references valid source-registry entries
- storage policy covers every retained artifact class and keeps memory paths under
  `src/memory/`
- optional working-tree hygiene mode flags Python cache files under `src/memory/`
- the memory registry and its ownership/canonicality invariants

## Persistent-memory modes

`BIOETL_AI_MEMORY_MODE` accepts `off`, `read-only`, or `read-write`. `off`
denies persistent reads and writes; `read-only` permits retrieval but denies
writes; `read-write` enables both. Unknown values fail closed. External MCP and
vendor services require separate verification. In `off` mode, pre-task returns
a bounded disabled result before resolving, reading, refreshing, or writing
persistent surfaces.

Evidence events are append-only and content-addressed. Decisions cite exact
evidence digests and change through supersession. Subagent handoffs are
byte-bounded and allowlisted; do not pass full conversations or unrelated user
context.

## Graph entrypoints

The canonical deterministic Neo4j graph implementation now lives under
`src/memory/graph/`.

New canonical entrypoints:

```bash
python -m memory.graph sync --help
python -m memory.graph query --help
python -m memory.graph.sync --help
python -m memory.graph.query --help
```

Legacy compatibility entrypoints remain available while downstream scripts and
tests migrate:

```bash
python -m scripts.memory sync --help
python -m scripts.memory query --help
```

These legacy `scripts.memory.*` modules now resolve to the canonical
`memory.graph.*` implementations.

## RAG manifest MVP

The current RAG MVP builds deterministic manifests for:

- active project and operations docs
- requirements and working rollout plans
- accepted ADRs
- derived navigation context from `.devin/wiki.json`
- runtime code under `src/bioetl/`
- memory subsystem implementation, policies, schemas, and playbooks under
  `src/memory/`
- test evidence under `tests/`
- project configs under `configs/`
- operational engineering assets under `.github/workflows/`, `grafana/`, and
  `scripts/engineering/`

Generate and validate the canonical full corpus with:

```bash
python -m memory.rag.indexing --build-scope full --print-summary
python -m memory.rag.validation \
  --manifest-dir src/memory/derived/rag/manifests \
  --require-build-scope full
```

The canonical pair is rebuild-only under
`src/memory/derived/rag/manifests/`; generated JSON/JSONL files are not
committed. Publication is transactional across `corpus_catalog.json` and
`chunks.jsonl`, and validation rejects missing sources, chunk/content drift,
incomplete full-corpus coverage, or source-identity mismatch. A
`--build-scope workflow` build may use `--query` and `--max-sources`, but must
write to a temporary or external directory and cannot replace either canonical
in-repo manifest lane.

## Timeline MVP

The initial timeline MVP projects deterministic event memory from canonical
repository sources:

```bash
python -m memory.timeline.ingest_runs
python -m memory.timeline.ingest_ci
python -m memory.timeline.ingest_incidents
```

This yields JSONL events for:

- control-plane run manifests and ledgers
- GitHub workflow definitions
- active incident/failure runbooks

## Tooling

Refresh deterministic artifacts:

```bash
python -m memory.tooling.refresh_all
```

Optional graph export during refresh:

```bash
python -m memory.tooling.refresh_all --include-graph-export
```

Generate the expanded relation snapshot from committed Python modules in
`src/bioetl`, `src/memory`, and `tests`, plus the base, entity, and composite
pipeline configurations. Run from the checkout root:

```bash
python -m memory.graph.build_expanded --root .
python -m memory.graph.build_expanded --root . --check
```

The snapshot records the source commit and tree. To stage it, choose an
untracked JSON output under the checkout, pass the same `--output <path>` to
both commands, and use that path as the importer's `--expanded-graph-path`.
Choose a new path or an existing snapshot produced by this generator.

Import its file, module, and entity relations:

```bash
python -m memory.tooling.refresh_all \
  --skip-rag \
  --skip-timeline \
  --include-graph-relations \
  --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
```

This generates rebuild-only artifacts under `graph/projections/` and
`graph/indexes/`, including `file_references.jsonl`, `file_relations.json`,
`module_references.jsonl`, `module_relations.json`, `entity_relations.jsonl`,
and `entity_relations.json`. The entity relation index captures semantic links
such as pipeline definitions, pipeline docs/tests, and ADR constraints. The raw
expanded graph snapshot is treated as derived input; it does not replace source
code, docs, configs, ADRs, or tests.

Dry-run prune for episodic memory:

```bash
python -m memory.tooling.prune
python -m memory.tooling.prune --max-active 100 --json
```

Apply pruning:

```bash
python -m memory.tooling.prune --apply
```

Pruning and episodic-density counts include generated session/summary notes,
but always exclude the versioned templates under `episodic/templates/`.

Run a curated review loop report:

```bash
python -m memory.tooling.review_curated
python -m memory.tooling.review_curated --json
python -m memory.tooling.check_freshness --json
```

CircleCI `memory-freshness` validates catalog integrity, curated review age,
graph projection age/source identity, and the MCP seed as part of `pr-gate`.
CircleCI is also the intended schedule owner, but current schedule operation is
NOT_PROVEN pending #13421; scheduled failure notifications are deferred. The
GitHub `memory-freshness.yml` workflow is manual dispatch only. Graph projections
are rebuild-only: absence is valid, but a materialized
`graph/projections/manifest.json` must be at most 30 days old and match the
SHA-256 of `ontology.yaml` plus `mappings.yaml`.

File-backed MCP memory is isolated by resolved worktree, sanitized branch, and
commit. Clients in the same scope intentionally share one graph. The
repository-owned stdio server uses optimistic atomic writes, so independent
server processes can mutate that graph concurrently without corrupting or
silently dropping a completed update. Different scopes use different files;
restart reloads the same scope. The integration contract is exercised by
`tests/integration/memory/test_mcp_server_isolation.py`.

```bash
python -m memory.tooling.workflow review-curated
python -m memory.tooling.workflow review-curated --json
```

Run the canonical daily agent/engineering workflow:

```bash
python -m memory.tooling.workflow pre-task --task-id task-123 --title "Investigate chembl memory" --profile audit
python -m memory.tooling.workflow post-task --task-id task-123 --title "Investigate chembl memory" --summary "Validated and refreshed memory surfaces."
python -m memory.tooling.workflow smoke --json
```

Detailed daily playbook:

- [DAILY_WORKFLOW.md](DAILY_WORKFLOW.md)

## Unified query facade

Local memory retrieval can be routed through one entry point:

```bash
python -m memory.query catalog sources
python -m memory.query rag --query chembl_activity --source-type code --profile implementation
python -m memory.query rag --query runner --file-context src/bioetl/application/core/runner.py --file-relation-index /tmp/memory/graph/indexes/file_relations.json
python -m memory.query timeline --event-family run --query manifest --profile operations
python -m memory.query all chembl_activity --profile architecture
python -m memory.query all runner --file-context src/bioetl/application/core/runner.py --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query refs src/bioetl/application/core/runner.py --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query impact src/bioetl/application/core/runner.py --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query neighborhood src/bioetl/application/core/runner.py --depth 2 --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query module-refs bioetl.application.core.runner --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query module-impact bioetl.application.core.runner --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query module-neighborhood bioetl.application.core.runner --depth 2 --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query entity-refs chembl_activity --relation defined_by --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query entity-impact configs/entities/chembl/activity.yaml --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query entity-neighborhood chembl_activity --depth 2 --auto-refresh --expanded-graph-path src/memory/graph/projections/bioetl_knowledge_graph_expanded.json
python -m memory.query graph owner-pipeline chembl_activity
```

Use `--file-context` when the task starts from a specific file. RAG ranking then
boosts chunks from that file and from files connected through the generated
`references_file` relation index.

Use `module-refs`, `module-impact`, and `module-neighborhood` when the task
starts from a Python import/module boundary rather than a concrete file path.

Use `entity-refs`, `entity-impact`, and `entity-neighborhood` when the task
starts from a semantic graph entity such as a pipeline, config, ADR, doc, or
test target.

Generated RAG and timeline artifacts are rebuild-only. If they are absent,
or if the timeline directory has no generated `*.jsonl` projections, either
refresh them explicitly or use the query facade's temporary refresh mode:

```bash
python -m memory.tooling.refresh_all
python -m memory.query all chembl_activity --profile architecture --auto-refresh
```

When `pretest_guardrails.sh` receives `--report-json`, its compact
`memory_rag_validation` evidence records full-scope source/chunk counts, the
exact Git and source-surface identity, working-tree state, and zero-stale
outcome. The rebuild-only catalog and chunks remain in temporary storage and
are not embedded in the pretest report.

The `.devin/wiki.json` surface is indexed only as auxiliary navigation context.
It must not override runtime code, configs, accepted ADRs, or published active
docs, and each retrieved wiki claim should be confirmed against canonical
repository sources before reuse.

Task-aware retrieval profiles:

- `general`: balanced default retrieval across memory surfaces.
- `architecture`: prefer ADR, architecture docs, and structural evidence.
- `implementation`: prefer runtime code, configs, and test-adjacent implementation surfaces.
- `operations`: prefer runbooks, workflows, dashboards, scripts, incident context, and run/CI operational evidence.
- `audit`: prefer tests, workflows, ADRs, configs, and broad review evidence.

## Storage policy

Artifact storage policy is declared in `policy/storage.yaml`.

Current default stance:

- `policy/`, `catalog/`, `schemas/`, and `curated/` are versioned
- scope-bound generated notes under `episodic/tasks/`, plus legacy notes under
  `episodic/sessions/` and `episodic/summaries/`, are
  ephemeral and prunable; `episodic/templates/` is versioned and non-prunable
- generated RAG and timeline artifacts are rebuild-only; full RAG builds write
  to `derived/rag/manifests/`, while the legacy `rag/manifests/` lane remains a
  read-only migration fallback and generated JSON/JSONL files are never tracked
- bounded workflow-scope RAG manifests are temporary query artifacts and must
  not be published into either canonical in-repo RAG lane
- readers accept a RAG pair only after catalog/chunk structure, source content,
  eligible full-corpus coverage, and source identity validate together
- `graph/exports/`, `graph/projections/`, and `graph/indexes/` are rebuild-only

## Notes workflow

Create a note from a built-in template:

```bash
python -m memory.tooling.create_note --kind episodic-session --title "Current task" --task-id task-123
python -m memory.tooling.create_note --kind curated-lesson --title "Durable lesson"
```

Promote an episodic note into curated memory:

```bash
python -m memory.tooling.promote_note --source src/memory/episodic/summaries/example.md --target-kind lesson --summary "Durable lesson worth reusing."
python -m memory.tooling.promote_note --source src/memory/episodic/summaries/example.md --target-kind lesson --summary "Durable lesson worth reusing." --move
python -m memory.tooling.archive_note --source src/memory/curated/lessons/example.md --reason "Superseded by newer guidance."
```

## Daily Agent Workflow

Canonical daily sequence for agents and engineers:

1. run `python -m memory.tooling.workflow pre-task ...`
1. inspect `catalog -> graph -> rag -> source`
1. update canonical source files
1. run `python -m memory.tooling.workflow post-task ...`
1. promote only durable lessons, incidents, decisions, or domain knowledge
1. run `python -m memory.tooling.workflow review-curated` on a regular cadence to review due/stale curated notes

`pre-task` auto-refreshes rebuild-only RAG and timeline artifacts if manifests
are missing, so the workflow remains usable even when `src/memory/` does not
store generated manifests in git.
