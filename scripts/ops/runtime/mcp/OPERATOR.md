# Shared MCP plane — operator playbook

Program: GitHub #6589 (Phase 3), #6563 (closed).  
Policy: `docs/00-project/ai/agents/policy/MCP_SHARED_RUNTIME.md`.

## Goal

Multiple AI clients (Codex, Devin, Grok, Cursor) → **one** long-lived
Streamable HTTP endpoint per logical MCP server → **≤1** process/container
per thrash image (no N× `docker run --rm -i` stdio).

## Daily multi-client (recommended)

```bash
cd <repo>

# 1) Shared plane (entries marked daily in shared-servers.json)
./scripts/ops/runtime/mcp/start-shared.sh
./scripts/ops/runtime/mcp/health-shared.sh
# optional full catalog including optional servers:
# ./scripts/ops/runtime/mcp/start-shared.sh --all
# ./scripts/ops/runtime/mcp/health-shared.sh all

# 2) Local projections → localhost HTTP
export PYTHONPATH=.
python3 scripts/ai/codex/setup_mcp.py \
  --profile shared --transport-mode shared --skip-codex-validation
# Optional: rewrite tracked workspace MCP JSON files onto shared HTTP URLs
# (does not start the plane; do not commit the rewritten local files).
python3 scripts/ops/runtime/mcp/_materialize_shared_http_configs.py
# Do NOT commit OS-flipped tracked portable .mcp.json from Linux apply.
git checkout -- .mcp.json 2>/dev/null || true

# 3) Devin machine-local HTTP projection (gitignored)
python3 scripts/ops/runtime/mcp/apply-shared-to-devin.py
# Equivalent repository launch path:
# make devin-mcp-start
# make devin

# 4) Grok (Windows path when applicable)
# .\scripts\ops\runtime\mcp\apply-shared-to-grok.ps1 -DisableDockerGateways

# 5) Full restart of AI clients (required — hot reload often keeps old stdio)
#    Codex, Devin, Grok, Cursor, VS Code
```

On Windows, run `start-shared.ps1` for the same daily selection, `start-shared.ps1
-All` for the full catalog, or use `-Servers` for a subset. Add `-DryRun` to list
the selected names without starting processes or writing a status report.
On Linux or WSL, `start-shared.sh --dry-run` lists the daily selection without
creating caches or starting processes. Combine it with `--all` or server names
to preview a different selection.

### Deja on hosts that restrict Docker to BioETL

Disable the native Deja client that can start its own Docker backend. The
daily Devin overlay disables Deja. A separately authorized read-only route
can attach to a verified existing owner. To accept the host change, open an
ordinary client and a child agent, then observe a continuous Docker event
window for container creation.

### Verify retirement of the monitoring MCP routes

Grafana and Prometheus queries use the existing services directly. Verify the
retirement across the effective routes of each affected client. The project
launchers must reject an explicit request for the retired names in dry-run
mode. Confirm that expected retained routes still resolve.

Before reloading the affected clients, record the Docker context and the
container IDs, image IDs, mounts and start times for the existing BioETL
services. Begin a bounded live Docker `create` event capture in that same
context. Continue through client reload and the next scheduled watchdog run
if one is configured. Filter the capture by the exact retired image references
`mcp/grafana` and `ghcr.io/pab1it0/prometheus-mcp-server`, including tag or
digest suffixes. Inspect remaining matches against the recorded container IDs
and images. Short-lived containers can be absent from a later `docker ps -a`
snapshot. Require zero newly created containers for those two images and the
same IDs for the existing BioETL, Grafana and Prometheus services. Run a
bounded HTTP query against each existing observability endpoint.

On Windows and WSL, verify the process identity and start time before acting
on a stale PID or listener. Stop only a confirmed old launcher or client.
The scoped cutover keeps other shared MCP processes running. Run cleanup only
on separately verified orphan IDs after the affected sources have stopped
creating containers. The cutover evidence applies to the monitored launch
routes in the selected Docker context.

## Fallback (single heavy client, stdio)

```bash
python3 scripts/ai/codex/setup_mcp.py \
  --profile stable --transport-mode stdio --skip-codex-validation
# Prefer one AI client only — stdio multiplies per session
```

## Optional servers

| Server | Port | Daily | Notes |
| --- | --- | --- | --- |
| deja | 8814 | **yes** | Requires the `deja` executable. |
| docker | 8817 | **no** | Gateway thrash leader. Single proxy: `./start-shared.sh docker`. Keep off daily unless needed; Devin daily still omits. |
| mermaid | 8818 | **no** | Start with `./start-shared.sh mermaid`. |

Catalog SSOT: `scripts/ops/runtime/mcp/shared-servers.json` (`daily: false` = optional).

## Ready gate (start-shared)

- A proxy health check requires HTTP 2xx from `GET http://127.0.0.1:<port>/ping`.
- Windows health reports `auth_rejected` for 401/403 and `http_timeout` for an HTTP timeout. The watchdog leaves auth-rejected endpoints for operator review. Native Docker and Mermaid listeners have TCP status only. Check the protocol and a read-only tool call in the client before accepting a route.
- Default settle ≈25s host / 45s docker-backed; retries **never** double-bind (kill tree + wait free, or accept already-ready).
- Idempotent re-run: already-ready servers report `already_up` and exit 0 when all selected are healthy.

### RF-001: Windows baseline and rollback inputs

On the checkout owner's Windows session, record the UTC timestamp, branch,
HEAD, local `origin/main`, and `git status --short`. Report any inaccessible
paths. Read the saved profile and transport from `.codex/mcp-profile.json`.
Copy `.codex/settings.json`, `.vscode/mcp.json`, `.cursor/mcp.json`, and
`.qodo/mcp.json` to an access-controlled location outside the tracked tree.
Verify each copy is readable and matches the original by SHA-256. Keep the
original-to-copy map and checksums with the private copies.

Save the outputs and exit codes of `setup_mcp.py --check`, `setup_mcp.py
--check-local`, and `doctor.py transport --no-write --json --timeout 2
--overall-timeout 20` under `logs/`. Preserve drift, timeouts and auth
rejections as baseline observations. For each occupied catalog port record
the owning PID, account and process start time. Identify the configured
shared watchdog through Task Scheduler, observation of the Windows process
and any existing watchdog report. Collect its status without running it.
Keep process arguments, private backup hashes, and config contents out of
the issue and PR. A port and its owner account establish a socket binding.
Confirm the expected launcher and route before any authenticated probe.

Record the single route and client selected for RF-000, its key limits, its
stop conditions, and the selected rollback. Record the planned Proof-or-Stop
producers `test_health`, `pretest_guardrails`, `docs_runtime_checks`, and
`debt_governance_gates` for `done`. Bind their receipts to the same task,
source, policy and command set. The `local_single_host` trust tier has a
maximum outcome of `DEGRADED`.

### RF-000: authenticated pilot

Run the RF-000 authenticated pilot after the owner accepts the #13493
baseline and the launcher, active watchdog path and client matrix are
verified. The owner may grant that approval while #13493 remains open for
the pilot result. The Windows launcher uses `-AuthenticatedPilot` for one
explicit `-Servers`
selection bound to `127.0.0.1`. Pre-launch probes stay unauthenticated. The
launcher verifies ownership of the connected socket before submitting an
authenticated readiness request. It sends that request over the same socket
without a proxy or redirects. The pinned proxy serves `/ping` before its
authentication middleware, so the authenticated readiness request initializes
the MCP protocol on `/mcp`. `-DryRun` rejects a loaded
`BIOETL_MCP_SHARED_API_KEY`. HTTP 401/403 is an authentication rejection.
Verify that an active watchdog leaves a known live listener in this state
for operator review.

The exception under consideration is limited to one proxy and one actually
loaded client on a single-user host, bound to loopback. Passing the temporary
key with `--apiKey` exposes it in process arguments; never put it in output,
logs, reports, Git configs, or fixtures. A multi-user host or non-loopback
access requires a separate env-only solution, not this exception. A successful
pilot does not authorize additional `--apiKey` launches.

Prepare the pinned proxy in an owner-controlled local cache before loading
the temporary key. Install without package scripts or the temporary key,
and verify the registry integrity. Pass the qualified private cache with
`-PilotProxyCache`. The launcher checks access, path ancestry and the Node.js
signature, then invokes the pinned entry directly with tunnelling disabled.

Before proceeding, verify the listener belongs to the launched process or its
expected proxy before sending any key, and prohibit redirects for authenticated
probes. Test correct and incorrect keys, the no-key behavior, a foreign listener
receiving no header, and a redirect that is not followed. If the watchdog is
active, also test that a known live listener returning 401/403 does not trigger
repeated recovery and that an absent listener follows the existing recovery
policy. Stop on a key leak, recovery loop, or incompatible client projection.

Back up the single chosen client projection before temporarily changing it;
after the pilot restore it from that backup, or record the explicitly agreed
comparison point for RF-003. Confirm the loaded client's request and proxy
readiness without printing the key. If a stop condition occurs, stop the pilot,
restore the projection, and leave RF-002 and RF-003 blocked.

For a VS Code pilot, use a dedicated profile with MCP autostart disabled.
Approve trust only for the selected workspace and server. Verify the client
loaded the intended workspace entry before requesting the bounded read.

Use a new or empty staging directory with `setup_mcp.py --root <staging>
--workspace-root <checkout> --profile
stable --transport-mode shared --shared-auth-server <server>` to render
four local candidates for one selected route. Repeat with `--check-local`
and the same inputs to check exact parity. Inspect the distinct client
formats before considering a rollout.

| Projection | Key reference |
| --- | --- |
| `.vscode/mcp.json` and `.cursor/mcp.json` | `headers` with `${env:BIOETL_MCP_SHARED_API_KEY}` |
| `.qodo/mcp.json` | `headers` with `${BIOETL_MCP_SHARED_API_KEY}` and `--mcp-file` in the CLI |
| `.codex/settings.json` | `env_http_headers` with the environment variable name |

When a registered native Codex binding owns the selected route over stdio,
pass the owner-approved `--native-pilot-alias <alias>` to both staging and
`--check-local`. Keep the original stdio entry and use a distinct native
`--config mcp_servers.<alias>=<table>` override for the alias. Preserve the
original tool restrictions and verify them in native `config/read` before
making any request. Keep a disabled source route disabled for the alias.
If another client runs the live pilot, inspect
the Codex alias with `enabled = false` and keep the temporary key out of the
Codex process. Verify that the original native routes resolve unchanged.

### RF-002: eight-route recovery evidence

Repository work may proceed independently of the RF-000 and RF-001 issue
states, but do not perform the live recovery until the RF-000 pilot has passed
and its launcher and active watchdog path have been verified. A successful
pilot alone does not authorize another `--apiKey` launch. Obtain a separate
owner decision before any additional launch with a key.

On the owner's Windows host, compare the catalog entries for `filesystem`,
`fetch`, `github`, `context7`, `ast-grep`, `deja`, `adr-analysis`, and
`code-analyzer` with the actual loaded profile and workspace. Record the
address, port, PID, process start time, and evidence that the listener's
server, workspace, and profile match the intended route. Mask secrets, including
process arguments, in all evidence. A port, PID file, HTTP response, or old
status report alone does not establish ownership.

Capture bounded transport diagnostics with `doctor.py transport --no-write
--json` on that host and record the result for each route, including the six
historical timeouts. Distinguish connection refusal, HTTP 401/403, and
transport or readiness timeout; a transport response is not proof of MCP
protocol readiness or authorized readiness. Record the reason for each proposed
start. Confirm already-running routes in place, without restarting them.

Use the verified RF-000 mechanism only for absent listeners. Never send a key
to an unverified listener or follow redirects with a key. Stop on unknown
ownership, repeated 401/403, or unavailability after an authorized attempt;
do not switch clients. Record protected routes separately, including the
authorized readiness result and the decision authorizing each keyed launch.

The Windows launcher accepts one explicit catalog route with
`-EnvironmentAuthenticated`. Supply its `BIOETL_MCP_SHARED_API_KEY` to that
launcher process via an approved local credential handoff. The ingress
receives the key in its environment. Its child command and stdio environment
contain no key. The launcher probes authenticated `/mcp` initialization on
the socket accepted by the verified ingress PID.

- `filesystem` and `fetch` require `-PilotProxyCache` with pinned
  `mcp-proxy@6.5.4` and the adjacent `@modelcontextprotocol/sdk@1.27.1`
  from an owner-private dependency lock. The shared wrappers resolve their
  registered read-only owners.
  When the registered Fetch runtime is unavailable, `-QualifiedFetchRuntime`
  selects an explicit owner-private Windows environment for Fetch only. The
  adapter verifies the pinned Windows interpreter and package closure before
  loading dependencies. The launcher leaves the native Fetch registration in
  place, and each Fetch worker runs in a Windows job that is closed on exit.
- `deja` uses the same cache. Its protected wrapper binds the existing
  native Deja registration to the physical project checkout. It attaches to
  the current read-only generation and stops serving requests on identity
  change or loss of the owner.
- `github`, `adr-analysis` and `code-analyzer` require
  `-ManagedOwnerProfile <registered-id>`. Their ingress uses the live,
  registered owner through its verified loopback socket. It runs with a
  signed base Python whose files are under owner-controlled ACLs. Select it
  explicitly with `-ManagedPythonPath` if the project venv points to a
  broader installation. GitHub also requires an owner-approved association
  in `github-project/workspace-bindings.json` under the registered state
  directory. The version-1 record contains `workspaces` mapping the
  physical checkout path to its registered profile ID.

Validate the environment-authenticated launcher and its fake backend before
deployment with `scripts/ops/runtime/mcp/tests/start-shared-auth.fixture.ps1`
and `node --test scripts/ops/runtime/mcp/tests/shared_env_proxy.test.mjs`.

Run `health-shared.ps1` for the selected routes, but do not treat its TCP and
`/ping` result as owner or authorization evidence. Operational writes are
limited to `logs/mcp-shared/health.json`, `status.json`, PID files and logs
under `logs/mcp-shared/`, plus npm cache warming during an authorized start.
Keep `memory` outside this recovery without explicit read-write permission;
verify remote `ref` separately. Mark all host-only observations not actually
performed as `NOT_PROVEN`.

### Stage the eight shared client routes

After verifying the four original client files against their rollback copies,
run the setup generator with `--shared-recovery`, `--recovery-baseline` pointing
at those copies, `--profile stable`, and `--transport-mode shared`. Set
`--workspace-root` to the actual workspace and `--root` to a new staging
directory.

The candidate contains three project files for Codex, VS Code, and Cursor.
It retains the baseline's unrelated routes and top-level settings.
An empty server map in the local Qodo projection disables its MCP routes.
Routine setup and the shared HTTP materializer preserve that choice.
Run the explicit Qodo-only setup command to restore its routes.
The six protected shared routes reference `BIOETL_MCP_SHARED_API_KEY`.
Context7 and ast-grep reference their own bearer credentials through
`BIOETL_MCP_CONTEXT7_BEARER_TOKEN` and `BIOETL_MCP_AST_GREP_BEARER_TOKEN`.

Ordinary `stable/shared` checks validate the installed recovery routes against
the catalog and their required authentication references. Routine setup and
the shared HTTP materializer preserve the verified client files. If a
partially recovered set or route drift blocks the checks, prepare a new
candidate from the verified rollback copies before retrying.

Repeat the same arguments with `--check-local` to compare the complete JSON
documents against the rollback copies and the current catalog. Use
`--check` independently to validate the tracked portable manifests. Confirm
route discovery and a bounded read in each actual client session before
accepting the cutover.

## Toolkit / gateway

- Do **not** enable Docker Desktop MCP Toolkit full catalog / `MCP_DOCKER --profile default`.
- Disable Toolkit servers `jetbrains` and `node-code-sandbox`.
- The Grok projector disables saved `grafana` and `prometheus` routes even
  when applying a profile without the optional Docker gateway switch.
- Host-wide enforcement requires separately qualified Docker API access
  controls for each reachable Windows and WSL endpoint and any active Toolkit
  client. Compose container names and MCP registration settings control the
  project workflow. They provide no authorization decision for independent
  Docker API calls.

## Thrash recovery

```powershell
# Windows (when clients idle preferred)
.\scripts\ops\runtime\docker\cleanup-mcp-orphans.ps1 -KillHostGateways
```

**Never** kills `bioetl`, `bioetl-neo4j`, `bioetl-*`, or label `bioetl.mcp.shared=true`.

## Stop plane

```bash
./scripts/ops/runtime/mcp/stop-shared.sh
```

## Related issues

- #6589 Phase 3 umbrella
- #6590 generator/ensure
- #6594 Devin local shared
- #6593 plane reliability
- #6592 expand anti-thrash
- #6591 docs/closeout
- #6293 no long-lived stdio Compose
