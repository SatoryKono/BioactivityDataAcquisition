______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-10-15'

______________________________________________________________________

# OpenAI Codex CLI: Setup and Usage via WSL2

Guide for running OpenAI Codex CLI on Windows through WSL2 Debian,
with VPN proxy workaround.

## Prerequisites

| Component          | Version | Notes                          |
| ------------------ | ------- | ------------------------------ |
| WSL2               | 2.6+    | `wsl --version`                |
| Debian (WSL)       | any     | `wsl --install -d Debian`      |
| Node.js (in WSL)   | 22.x    | Installed to `/usr/local/`     |
| Codex CLI (in WSL) | 0.112+  | `npm install -g @openai/codex` |
| Python (Windows)   | 3.12+   | Proxy helper only (`wsl_proxy.py`); not the BioETL runtime baseline |

> **Why WSL2?** Codex CLI is a Rust binary that doesn't run natively on
> Windows. WSL2 provides a Linux environment where it works correctly.

______________________________________________________________________

## Architecture

```
┌─────────────────────────────────────────────────┐
│  Windows Host                                   │
│                                                 │
│  scripts/ops/runtime/wsl/wsl_proxy.py ──► VPN ──► Internet  │
│        ▲  (port 3128)                           │
│        │                                        │
│  ┌─────┼───────────────────────────────────┐    │
│  │  WSL2 Debian                            │    │
│  │     │                                   │    │
│  │  http_proxy=http://HOST_IP:3128         │    │
│  │     │                                   │    │
│  │  codex ──► proxy ──► api.openai.com     │    │
│  │  npx   ──► proxy ──► registry.npmjs.org │    │
│  └─────────────────────────────────────────┘    │
└─────────────────────────────────────────────────┘
```

WSL2 on Windows 10 cannot route HTTPS traffic through the host VPN
directly (mirrored networking requires Windows 11 23H2+). The proxy
bridges this gap.

______________________________________________________________________

## File Inventory

| File                   | Location                   | Purpose                                  |
| ---------------------- | -------------------------- | ---------------------------------------- |
| `wsl_proxy.py`         | `scripts/ops/runtime/wsl/`             | HTTP CONNECT proxy (Python stdlib)       |
| `start-wsl-proxy.bat`  | `scripts/ops/runtime/wsl/`             | Start proxy in background                |
| `codex.bat`            | `scripts/ops/`             | Launch interactive Codex from Windows    |
| `codex-exec.bat`       | `scripts/ops/`             | Launch full-auto Codex from Windows      |
| `setup-wsl.sh` | `scripts/ai/codex/helper/` | Codex WSL bootstrap (deps + env); dual-OS venv: `setup_env_wsl.sh` |
| `.wsl_proxy_env.sh`    | `scripts/engineering/dev/bash/` | Auto-configure proxy env vars            |
| `.codex/config.toml`   | repo root                  | Portable project baseline (`agents.max_threads` only) |
| `~/.codex/config.toml` | WSL home                   | User Codex config (model, trust, MCP)    |
| `~/.bashrc`            | WSL home                   | Sources DNS + proxy scripts              |

______________________________________________________________________

## Quick Start

### 1. Start the proxy (Windows)

Determine the Windows address of the WSL virtual adapter and the matching WSL
client subnet, then pass both explicitly:

```cmd
scripts\ops\runtime\wsl\start-wsl-proxy.bat 172.30.32.1 172.30.32.0/20
```

Or manually:

```cmd
python scripts\ops\runtime\wsl\wsl_proxy.py --bind-host 172.30.32.1 --allow-cidr 172.30.32.0/20
```

The no-argument Python default is loopback-only. A wildcard bind is rejected
unless both `--allow-wildcard` and at least one `--allow-cidr` are supplied.
Prefer the exact WSL adapter address shown above. Independently configure and
verify Windows Firewall so TCP 3128 accepts only the same WSL subnet; the Python
process cannot enforce the host firewall policy. Verify:

```cmd
netstat -an | findstr 3128
```

### 2. Open WSL2

```cmd
wsl -d Debian
```

### 3. Use Codex

```bash
cx                              # interactive mode
cxe "fix the failing test"      # full-auto mode (no confirmations)
codex review                    # code review mode
```

### 4. Alternative: launch from Windows

```cmd
scripts\ops\codex.bat                           # interactive
scripts\ops\codex.bat "add retry logic"         # interactive with prompt
scripts\ops\codex-exec.bat "fix the bug"        # full-auto
```

### 5. Optional: install `codex` into Windows PATH

If you want to run Codex from any `cmd.exe` or PowerShell session without
prefixing the repo path:

```cmd
scripts\ops\install-codex-cmd.bat
```

This creates user-level shims in `%USERPROFILE%\bin` and adds that directory to
your user `PATH`. Installed commands:

```cmd
codex
codex-exec "your prompt"
cx
cxe "your prompt"
```

Windows launcher behavior:

- by default, `scripts\ops\codex.bat` and `scripts\ops\codex-exec.bat` use the
  current default WSL distro;
- set `BIOETL_WSL_DISTRO` if Codex should target a specific distro explicitly.

______________________________________________________________________

## Initial Setup (one-time)

### Install Codex in WSL2

```bash
wsl -d Debian

# Node.js (if not installed)
curl -fsSL https://nodejs.org/dist/v22.14.0/node-v22.14.0-linux-x64.tar.xz \
  | sudo tar -xJ -C /usr/local --strip-components=1

# Codex CLI
npm install -g @openai/codex
codex --version
```

### Authenticate

```bash
codex login --device-auth
```

Follow the prompts: open the URL in your browser and enter the one-time code.

> **VPN note:** The proxy must be running for authentication to work.
> Make sure `http_proxy` / `https_proxy` are set (happens automatically
> via `~/.bashrc` → `scripts/engineering/dev/bash/.wsl_proxy_env.sh`).

### Verify

```bash
codex login status
# Expected: "Logged in using ChatGPT"
```

______________________________________________________________________

## Configuration

### Project config (`.codex/config.toml`)

The tracked file is the portable trusted-project baseline. Authentication,
model selection, providers, sandbox, approval policy, and MCP credentials stay
in the user Codex home and **MUST NOT** be committed here.
`scripts/ai/codex/native_runtime_contract.py` accepts only `agents.max_threads
= 3` and rejects every other top-level key, secret-bearing assignment, and
workstation path.

```toml
# Dotted key keeps the root table open so a --profile overlay cannot
# accidentally bind `model = "..."` under [agents].
agents.max_threads = 3
```

`agents.max_threads` is the legacy alias of
`agents.max_concurrent_threads_per_session`. Keep both the alias and the value
`3`. Changing either requires a versioned Codex CLI compatibility check and
new concurrency evidence. Key semantics were validated for Codex CLI 0.146.1.
The profile benchmark that selected the local default used Codex CLI 0.147.0.
Neither note authorizes extra keys in this file.

Do not copy `model`, `approval_policy`, `sandbox_mode`, `[features]`, or
`[sandbox_workspace_write]` into `.codex/config.toml`.

### Local model profiles (`~/.codex/`)

Benchmark-selected model profiles live only in the user Codex home. They are
not a repository setting.

| Profile | File | Model | Reasoning effort | Use |
| --- | --- | --- | --- | --- |
| fast | `fast.config.toml` | `gpt-5.6-luna` | `low` | explicit opt-in |
| balanced (default) | `config.toml`, `balanced.config.toml` | `gpt-5.6-sol` | `high` | focused implementation and review |
| deep | `deep.config.toml` | `gpt-5.6-sol` | `max` | V4 architecture and difficult diagnosis |

Audit without writing, then apply only with a backup under `~/.codex/backups/`:

```bash
python -m scripts.ai.codex.profile_config audit
python -m scripts.ai.codex.profile_config apply --backup-dir ~/.codex/backups/<empty-dir> --confirm
```

`apply` rewrites top-level `model` and `model_reasoning_effort` to the frozen
benchmark, even when the local model is newer. Audit first and do not apply a
downgrade without a new benchmark. The command does not change
`agents.max_threads` and does not read or write `.env`.

Illustrative user-local keys, which must stay out of the repository file:

```toml
model = "gpt-5.6-sol"
model_reasoning_effort = "high"

[projects.'BioactivityDataAcquisition']
trust_level = "trusted"

[features]
multi_agent = true
```

> Do not define `[model_providers.openai]` in modern Codex CLI configs.
> `openai` is a built-in provider ID, and overriding it now fails during
> startup. If you need API-key-based auth, set `OPENAI_API_KEY` in the
> environment instead of redefining the built-in provider block.

### MCP Servers

The generated workspace config from `python -m scripts.engineering.dev setup-mcp`
registers the active BioETL MCP server set:

| Server | Transport | Purpose |
| --- | --- | --- |
| `memory` | `npx @modelcontextprotocol/server-memory` | Persistent assistant memory file |
| `filesystem` | Project wrapper via Windows interop | Read-only access through the registered Windows owner for the physical BioETL checkout (`%LOCALAPPDATA%\pc-agent\mcp-shared\filesystem-v1\project-launcher.json`); fail-closed if the launcher/owner is missing |
| `fetch` | Project wrapper via Windows interop | Public HTTP(S) through the account-local registered Windows owner (`%LOCALAPPDATA%\pc-agent\mcp-shared\public-fetch-v1\project-launcher.json`); fail-closed if the launcher/owner is missing |
| `github` | Project wrapper | GitHub API access |
| `docker` | Project wrapper | Docker MCP gateway access |
| `context7` | Project wrapper | Documentation/context lookup |
| `ast-grep` | Project wrapper | Structural code search |
| `mcp-code-interpreter` | Project wrapper | Sandboxed code interpreter |
| `prometheus` | Project wrapper | Prometheus queries and target discovery |
| `grafana` | Project wrapper | Grafana dashboards, datasources, and observability context |
| `brave-search` | Project wrapper | Web search when credentials are available |
| `neo4j-cypher` | Project wrapper | Neo4j Cypher access |
| `neo4j-memory` | Project wrapper | Neo4j-backed project memory access |
| `mermaid` | Project wrapper | Mermaid rendering/diagram tooling |
| `deepwiki` | Remote HTTP MCP | DeepWiki repository documentation lookup |
| `ref` | Remote HTTP MCP with OAuth | Ref Tools documentation search and URL retrieval |

Retired MCP servers such as `sequential-thinking`, `pdf`, `needle`,
`docker-docs`, `dockerhub`, `paper-search`, `biomoltechDocs`, and
`mintlify` are intentionally not registered in generated configs. See
`docs/00-project/ai/mcp-governance.md` for the active/retired inventory.

After the initial setup, manual MCP re-registration is not necessary on every
new Codex session. `bash scripts/ai/codex/run-codex.sh`,
`scripts/ops/launchers/codex/codex.sh`, and
`scripts/ops/launchers/codex/codex-exec.sh` verify the persisted workspace
projections and the managed `~/.codex/config.toml` block before launch. Current
files are left untouched; missing or stale state is regenerated automatically.
The setup flow also installs a managed `~/.local/bin/codex` shim. It preserves
native Codex CLI arguments and uses the same focused launcher helper to load
`REF_TOOL_API_KEY` from the repository `.env` before Ref MCP startup, while
leaving other wrapper-scoped credentials out of the Codex parent environment.
Setup refuses to overwrite a non-BioETL command already present at that path.

______________________________________________________________________

## VPN Workaround Details

### Problem

WSL2 on Windows 10 uses a NAT-based virtual network. When a VPN is active,
WSL2 traffic cannot reach external hosts because:

1. VPN routes bypass the WSL2 virtual adapter
1. DNS resolution in WSL2 fails (queries go to the gateway, not VPN DNS)
1. Mirrored networking (`networkingMode=mirrored`) requires Windows 11 23H2+

### Solution: Two-layer workaround

**Layer 1: Codex WSL bootstrap** (`scripts/ai/codex/helper/setup-wsl.sh`)

Resolves OpenAI and npm hosts using:

- `dig` (fast, works when WSL DNS is functional)
- `powershell.exe Resolve-DnsName` fallback (uses Windows DNS via VPN)

Caches IPv4 addresses in `/etc/hosts`. Runs automatically from `~/.bashrc`
if `api.openai.com` is missing from `/etc/hosts`.

Manual refresh:

```bash
bash "$BIOETL_DIR/scripts/ai/codex/helper/setup-wsl.sh"
```

**Layer 2: Proxy** (`scripts/ops/runtime/wsl/wsl_proxy.py`)

Minimal HTTP CONNECT proxy running on Windows, bound to the explicitly selected
WSL adapter address with a client CIDR allowlist.
WSL2 routes all HTTP/HTTPS traffic through it via `http_proxy` / `https_proxy`
environment variables (set by `scripts/engineering/dev/bash/.wsl_proxy_env.sh`).

The proxy runs on the Windows host where VPN routing works correctly.

______________________________________________________________________

## WSL2 Shell Configuration

### `~/.bashrc` additions

```bash
# BioETL project alias
export BIOETL_DIR="BioactivityDataAcquisition"
alias cdp="cd $BIOETL_DIR"
alias cx="cd $BIOETL_DIR && codex"
alias cxe="cd $BIOETL_DIR && codex exec --full-auto"

# Ensure OpenAI DNS (VPN workaround)
if ! grep -q "api.openai.com" /etc/hosts 2>/dev/null; then
  bash "$BIOETL_DIR/scripts/ai/codex/helper/setup-wsl.sh" 2>/dev/null
fi

# WSL2 proxy (VPN workaround)
source "$BIOETL_DIR/scripts/engineering/dev/bash/.wsl_proxy_env.sh" 2>/dev/null
```

### Proxy control aliases

```bash
proxy-on     # enable proxy (auto-detects Windows host IP)
proxy-off    # disable proxy (when VPN is off)
```

### `/etc/wsl.conf`

```ini
[network]
generateHosts = false       # preserve our DNS entries
generateResolvConf = false   # keep custom resolv.conf
```

______________________________________________________________________

## Troubleshooting

### Codex can't connect to OpenAI

1. **Check proxy is running** (Windows):

   ```cmd
   netstat -an | findstr 3128
   ```

   If not listening, rerun the explicit launcher command from Quick Start and
   verify the matching Windows Firewall scope.

1. **Check proxy env** (WSL):

   ```bash
   echo $http_proxy
   # Expected: http://172.x.x.x:3128
   ```

   If empty, run `proxy-on` or `source ~/.bashrc`.

1. **Test connectivity** (WSL):

   ```bash
   curl -x $http_proxy -sI https://api.openai.com | head -3
   # Expected: HTTP/1.1 200 Connection Established
   ```

### DNS not resolving

```bash
# Refresh DNS cache
bash "$BIOETL_DIR/scripts/ai/codex/helper/setup-wsl.sh"

# Verify
grep openai /etc/hosts
```

### MCP servers timeout

All servers have `startup_timeout_sec = 30` in `~/.codex/config.toml`.
If still failing, increase to 60 or check that `registry.npmjs.org`
is in `/etc/hosts` and the proxy is running.

### Token expired

```bash
codex login --device-auth
# Open URL in browser, enter the code
```

### Model mismatch

The tracked project config does not select a model. `grep model` on
`.codex/config.toml` is expected to print nothing. Compare the user profile
with the benchmark:

```bash
python -m scripts.ai.codex.profile_config audit
```

### VPN is off, proxy not needed

```bash
proxy-off    # disable proxy vars
```

When VPN is back on:

```bash
proxy-on     # re-enable proxy vars
```

______________________________________________________________________

## Useful Commands

| Command                  | Description                      |
| ------------------------ | -------------------------------- |
| `cx`                     | Interactive Codex in project dir |
| `cxe "prompt"`           | Full-auto Codex                  |
| `codex review`           | Code review                      |
| `codex resume`           | Resume previous session          |
| `codex login status`     | Check auth status                |
| `proxy-on` / `proxy-off` | Toggle proxy                     |
| `cdp`                    | cd to project directory          |

______________________________________________________________________

*Last updated: 2026-03-10*
