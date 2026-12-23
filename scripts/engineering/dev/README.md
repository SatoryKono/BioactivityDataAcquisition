# scripts/dev — Developer Workflows

Local developer setup and test utilities.

## Canonical Bootstrap

For normal local onboarding, prefer the maintained project entrypoints:

```bash
make install
make test-deps
make setup-plugins
make precommit-install  # hook-only reinstall via the same maintained hook installer
python -m scripts.engineering.dev setup-mcp  # optional MCP tooling via canonical backend
```

`make setup-plugins` is the operator alias for `python -m scripts.ops setup-plugins`
(see `scripts/ops/__main__.py`). `python -m scripts.engineering.dev setup` is a
retained legacy command that now fails fast with guidance to use `make install`
or `setup-mcp`. `scripts/engineering/dev/dev_setup.sh` is **not present** in the
tree (this README is the evidence anchor); treat any remaining mentions as
historical only. Low-level `uv sync --extra …` is what `make install` runs —
not a second canonical sequence.

## Stable Dual-OS Environments

If you work from both Windows PowerShell and WSL against the same checkout, do
not share a single `.venv`. Use separate environment directories instead:

```text
.venv-win  # PowerShell / native Windows Python
$HOME/.venvs/bioetl  # WSL / Linux Python by default
```

Bootstrap commands:

```powershell
.\scripts\engineering\dev\setup_env_windows.ps1
```

```bash
bash scripts/engineering/dev/setup_env_wsl.sh
```

### Portable Zed tasks and language servers

Reviewed project templates live in `configs/ide/zed/settings.json` and
`configs/ide/zed/tasks.json`. The local `.zed/` directory is ignored by Git.
For a new checkout, copy those two files into `.zed/`; for an existing checkout,
review and merge instead of overwriting customizations. Do not copy the separate
`agent-settings.json` user template into the worktree configuration.

The six base tasks invoke `.venv-win/Scripts/python.exe` through PowerShell
`& (Join-Path $env:ZED_WORKTREE_ROOT ...)`. Zed inserts task variables without
shell quotes, so the executable and `$env:ZED_FILE` stay single arguments when
the checkout path contains spaces or apostrophes. The interpreter diagnostic
quotes its full Python `-c` payload because PowerShell otherwise treats
semicolons as shell commands. Ruff checks use that interpreter, not a bare
executable from `PATH`.

Two current-file pytest modes are intentionally distinct:

- `pytest: current test file (project settings)` preserves `pyproject.toml`
  addopts, including strict markers/config and importlib imports. It owns the
  `python-test` gutter tag, but is not the full CI merge gate.
- `pytest: current test file (quick; project addopts disabled)` explicitly clears
  addopts for diagnosis and passes `-p no:benchmark`, because clearing addopts
  would otherwise reload pytest-benchmark. Other ini policy, including
  warnings-as-errors, remains active. A quick pass is not equivalent to a
  project-settings pass.

Both tasks keep the cache provider enabled and write to
`.cache/pytest/windows`, already excluded from Git and Zed scanning. This isolates
native-Windows tasks from the old shared `.pytest_cache`, which was inaccessible
on the audited workstation. The old directory and its ACL are not modified.
The WSL shard runner and PowerShell wrapper retain their own cache policies.
Both tasks save the current file, use replay-only VCR and disable bytecode writes.
Diagnostics do not save buffers. Tasks retain visible output and disallow
concurrent duplicates of themselves; different tasks can still overlap.

LSP binary paths are not changed by these templates. Select the checkout's
`.venv-win/Scripts/python.exe` with `toolchain: select`. This selects the analysis
interpreter, not necessarily the server executable. Open a Python file, run
`dev: open language server logs`, and inspect basedpyright's `Setting pythonPath`
separately from its server root and version. Ruff workspace registration alone
does not prove which binary/version was selected.

The base profile deliberately does not prescribe autosave or format-on-save,
redeclare tool settings owned by `pyproject.toml` and `.editorconfig`, force
Docker Compose extensions, or expose the former full audit/generator task menu.
Canonical lane membership and locking remain covered by the lane-runner tests.
The optional Compose contract is checked only when local Compose settings exist.
Cache/scan exclusions, replay-only defaults, task execution and secret guards
remain explicit contracts, rather than personal IDE preferences.

`configs/ide/zed/agent-settings.json` is an **opt-in user-settings fragment**.
It provides a read-only Ask profile, an explicitly selected Write profile,
confirmation defaults, guards for `.env*` and private-key file mutations, and
no automatic MCP/subagent attachment. Merge it only after review through Zed's
user settings UI; no user-global settings are changed by repository setup.
These are conservative guardrails, not a complete shell sandbox: arbitrary shell
commands require confirmation, but regex rules cannot recognize every indirect
mutation. A passing template test proves configuration intent, not that the
current editor loaded or enforced it. External agents have their own controls.

The task syntax and Agent policy shapes were checked against installed Zed
`1.27.0`, commit `c84af5b99cbc366d675064e52b23664a015b6e35`, using its
[task documentation](https://github.com/zed-industries/zed/blob/c84af5b99cbc366d675064e52b23664a015b6e35/docs/src/tasks.md),
[tool permission documentation](https://github.com/zed-industries/zed/blob/c84af5b99cbc366d675064e52b23664a015b6e35/docs/src/ai/tool-permissions.md),
and [Agent profile documentation](https://github.com/zed-industries/zed/blob/c84af5b99cbc366d675064e52b23664a015b6e35/docs/src/ai/agent-profiles.md).
`$ZED_WORKTREE_ROOT` is a task variable, not an assumed LSP binary-path expansion.

Optional agent diagnostics are intentionally excluded from the default setup.
Select one tool or both with `-AgentTools agentdebugx|proofagent|all` on Windows,
or `--agent-tools agentdebugx|proofagent|all` on WSL. The installers use exact
lock-backed pins, attempt requested tools independently, and keep core setup
usable when a vendor package fails. See
`scripts/ai/agent_tools/README.md` for commands, uninstall, and rollback.

### PyCharm portable templates

After clean clone (or when local `.idea` drifted), sync shared IDE templates:

```powershell
.\scripts\engineering\dev\sync_pycharm_ide_templates.ps1
.\scripts\engineering\dev\sync_pycharm_ide_templates.ps1 -DryRun
```

```bash
bash scripts/engineering/dev/sync_pycharm_ide_templates.sh
bash scripts/engineering/dev/sync_pycharm_ide_templates.sh --dry-run
```

Source of truth: `configs/ide/pycharm/`. Do not commit machine-local `.idea/` state.
Full guide: `docs/03-guides/development/pycharm-setup.md`.

Preferred runners automatically select the OS-appropriate environment:

```powershell
.\scripts\engineering\dev\run_pytest.ps1 tests\unit --narrow --timeout=120 --lf
.\scripts\engineering\dev\run_mypy.ps1
```

```bash
bash scripts/engineering/dev/run_pytest.sh tests/unit --narrow --timeout=120 --lf
bash scripts/engineering/dev/run_mypy.sh
bash scripts/engineering/dev/pretest_guardrails.sh --mode check --scope full
bash scripts/engineering/dev/pretest_guardrails.sh --mode auto --scope full  # explicit write-capable metadata refresh
bash scripts/engineering/dev/run_pytest_sharded.sh
bash scripts/engineering/dev/run_pytest_sharded.sh --stream
bash scripts/engineering/dev/run_pytest_sharded.sh --tail
```

JUnit output uses `scripts/engineering/dev/pytest_junit_subtests.py`, loaded
through `pytest_plugins` in `tests/conftest.py`. The pinned pytest reporter
counts successful subtests without preserving separate testcase nodes; this
adapter gives only the XML writer distinct child identities while preserving
pytest failure propagation. The telemetry consumer still rejects mismatched
counts. Remove the adapter only when the pinned upstream reporter passes the
existing serial and xdist pass/fail/skip regressions without it. The pytest
dependency stays below 9.2 while this adapter uses private reporter APIs; expand
that bound only after running those regressions with the new version.

For fast, reproducible narrow slices during refactoring, use the explicit
`--narrow` mode:

```bash
bash scripts/engineering/dev/run_pytest.sh --narrow --collect-only tests/architecture/test_boundary_assertions.py
bash scripts/engineering/dev/run_pytest.sh --narrow tests/architecture/test_boundary_assertions.py
bash scripts/engineering/dev/run_mypy.sh --narrow --config-file pyproject.toml --strict src/bioetl/domain/__init__.py
python -m scripts.engineering.dev probe-quality --timeout 15
```

`--narrow` intentionally favors startup stability over full plugin/import graph
coverage:

- `run_pytest.* --narrow` disables plugin autoload and uses a minimal explicit
  plugin allowlist suitable for narrow architecture and unit slices
- `run_mypy.* --narrow` adds `--follow-imports=skip` so single-file strict
  probes do not walk the whole repository graph

`run_mypy.sh` and `run_mypy.ps1` also default to platform-specific cache
directories (`.mypy_cache/linux` and `.mypy_cache/windows`) to avoid cache
corruption when the same checkout is used from both WSL/Linux and Windows. To
override that behavior, pass `--cache-dir ...` explicitly or set
`BIOETL_MYPY_CACHE_DIR`.

`run_pytest.ps1` and `run_pytest.sh` both add default pytest flags unless you ask
for help/version. Local wrappers now keep coverage opt-in so the default startup
path stays lightweight; use `--with-coverage` or
`BIOETL_PYTEST_WITH_COVERAGE=1` when you intentionally want local coverage
instrumentation. `--collect-only` continues to avoid coverage instrumentation:

```text
-q --maxfail=1
```

Behavior differs slightly by platform:

- `bash scripts/engineering/dev/run_pytest.sh` runs `bash scripts/ops/launchers/codex/setup_plugins.sh --pytest-only`
  first, so missing pytest plugins can be auto-installed in the selected Python environment.
- `.\scripts\engineering\dev\run_pytest.ps1` assumes `.venv-win` is already prepared via
  `.\scripts\engineering\dev\setup_env_windows.ps1` or `make setup-plugins`.

Auto-preflight is now limited to full-repo selections (`tests`, no explicit
path) plus architecture/config-heavy slices such as `tests/architecture/`,
`tests/integration/config/`, and `tests/integration/ci/`. For other local runs,
invoke `bash scripts/engineering/dev/pretest_guardrails.sh --scope full`
explicitly when you want the cleanup + governance pass. The preflight cleans
common cache/build artifacts, refreshes the scripts inventory manifest, checks
inventory/lifecycle/catalog governance, verifies docs, and runs a targeted
fail-fast architecture slice for the recurring doc/governance regressions.
The same preflight also checks the committed RF-06 hotspot-family baseline
artifact via `python -m scripts.engineering.qa report-family-baseline --check`.
It now also validates the `src/memory/` subsystem, runs a refresh smoke on a
temporary output root, exercises the lightweight pre/post workflow smoke, and
performs a dry-run episodic prune check.
When `--report-json` is supplied, the report also includes compact
`memory_rag_validation` counts and Git/source-surface identity from the
temporary full build; it never embeds the rebuild-only catalog or chunks.

The canonical shard membership and ignore/deselect rules for
`run_pytest_sharded.sh` are now externalized in
`configs/quality/pytest_shards.yaml`. Update that inventory rather than editing
the shard plan inline in the shell runner.

Canonical test-health lane names live in
`configs/quality/test_matrix.yaml` under `test_lanes.lanes`. Developer wrapper
commands such as `run-tests unit`, `run-tests arch`, and `test-changed` are
local convenience aliases; do not treat those command names as comparable
CI/local telemetry suites unless the command explicitly records a canonical
`suite_name`.

For architecture-focused local runs, prefer the explicit aliases:

- `S7-architecture-fast-boundary`
- `S7-architecture-slow-governance`

For a deterministic parallel-safe unit wave, prefer the canonical QA lane
instead of ad hoc shard lists:

```bash
python -m scripts.engineering.qa run-tests --suite unit-parallel-safe --skip-preflight -- --no-cov
```

## Integration And E2E Quick Paths

For the tracked integration/VCR execution policy, prefer explicit replay for
normal local runs and targeted `new_episodes` only when intentionally
refreshing cassettes.

```powershell
# Windows PowerShell replay
.\scripts\engineering\dev\run_pytest.ps1 tests\integration\ --vcr-record=none -m "integration and not e2e"
.\scripts\engineering\dev\run_pytest.ps1 tests\e2e\ -m e2e --vcr-record=none

# Windows targeted cassette refresh
.\scripts\engineering\dev\run_pytest.ps1 tests\integration\adapters\test_pubmed.py --vcr-record=new_episodes -v
```

```bash
# WSL/Linux replay
bash scripts/engineering/dev/run_pytest.sh tests/integration/ --vcr-record=none -m "integration and not e2e"
bash scripts/engineering/dev/run_pytest.sh tests/e2e/ -m e2e --vcr-record=none

# WSL/Linux targeted cassette refresh
bash scripts/engineering/dev/run_pytest.sh tests/integration/adapters/test_pubmed.py --vcr-record=new_episodes -v
```

See `docs/03-guides/testing.md` and
`configs/quality/integration_vcr_policy.yaml` for the canonical policy scope,
supported test families, cassette lifecycle, and CI/live-contract split.

If you need MkDocs/site tooling, install the separate docs toolchain extra:

```bash
uv sync --extra dev --extra tests --extra tracing --extra docs
# or, without uv:
pip install -e ".[dev,tracing,docs]"
```

## Unified Entry Point

```bash
python -m scripts.engineering.dev --help
python -m scripts.engineering.dev <command> [args...]
```

## Commands

| Command              | Script                                                       | Description                                                      |
| -------------------- | ------------------------------------------------------------ | ---------------------------------------------------------------- |
| `setup`              | hard-fail guidance in `python -m scripts.engineering.dev`    | Legacy compatibility command; points users to maintained setup paths |
| `setup --quick`      | hard-fail guidance in `python -m scripts.engineering.dev`    | Legacy compatibility command; no shell bootstrap remains         |
| `setup --ci`         | hard-fail guidance in `python -m scripts.engineering.dev`    | Legacy compatibility command; CI should use maintained repo commands |
| `install-deps`       | `scripts/engineering/dev/install_deps.py`                    | Auxiliary helper script, not a full project bootstrap            |
| `probe-quality`      | `scripts/engineering/dev/quality_gate_probe.py`              | Measure narrow pytest/mypy startup latency and timeout behavior  |
| `pretest-guardrails` | `scripts/engineering/dev/pretest_guardrails.sh`              | Run cleanup + repo/docs/memory/architecture preflight            |
| `run-tests`          | `scripts/engineering/dev/run_tests.py`                       | Run tests                                                        |
| `pytest-sharded`     | `scripts/engineering/dev/run_pytest_sharded.sh`              | Run the recommended path-based pytest shards                     |
| `mock-metrics`       | `scripts/engineering/dev/metrics_mock_server.py`             | Start local HTTPS mock metrics server                            |
| `mock-quarantine`    | `scripts/engineering/dev/quarantine_explorer_mock_server.py` | Start mock quarantine explorer API server                        |
| `test-changed`       | `scripts/engineering/dev/run_tests.py changed`               | Run tests for changed files only                                 |
| `setup-mcp`          | `python -m scripts.ai.codex.setup_mcp`                       | Public dev-router command for canonical Codex MCP/workspace setup |

## When to Use

| Command              | When                                                                                                                         | Trigger                                                |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `setup`              | Legacy compatibility entrypoint only; expect a hard-fail message that points to `make install` or `setup-mcp`               | Manual, only if intentionally verifying the retired command |
| `setup --quick`      | Legacy compatibility entrypoint only; expect the same hard-fail guidance as `setup`                                          | Manual, exceptional use only                           |
| `setup --ci`         | Legacy compatibility entrypoint only; expect the same hard-fail guidance as `setup`; CI should use maintained repo commands | CI migration/legacy compatibility only                 |
| `install-deps`       | Specialized helper for one auxiliary package; not for normal repo setup                                                      | Manual, rare maintenance task                          |
| `pretest-guardrails` | Before broad bash pytest runs when you want drift/governance/memory issues caught up front                                   | Manual, or auto-triggered by bash pytest runners       |
| `run-tests`          | Local test execution; supports modes: `all`, `unit`, `arch`, `integration`, `contract`, `smoke`, `security`, `memory`, `cov` | Manual, during development                             |
| `pytest-sharded`     | Faster local feedback for the large pytest suite by running stable path-based shards through the maintained wrapper          | Manual, during development                             |
| `mock-metrics`       | When developing or testing Grafana dashboards locally; starts an HTTPS Prometheus mock server with sample data                        | Manual, during dashboard development                   |
| `mock-quarantine`    | When validating `5. Silver Reject Explorer` against `/ops/quarantine/*` without real Delta data                              | Manual, during dashboard/API smoke checks              |
| `test-changed`       | Quick feedback during development; canonical changed-file runner with fast unit fallback                                     | Manual, during development                             |
| `setup-mcp`          | One-time AI tooling setup through the public dev router; synchronizes tracked workspace MCP settings plus Codex runtime config | Manual, initial setup                                  |

## Run mock metrics over HTTPS

The mock metrics server listens exclusively on `127.0.0.1:8000` and requires
TLS 1.2 or newer. Supply a PEM certificate with the `127.0.0.1` IP address in
its subject alternative name and the corresponding unencrypted PEM private key.
Keep the private key outside the repository in a directory accessible only to
its owner. For local development with OpenSSL, for example:

```bash
cert_dir=$(mktemp -d)
chmod 700 "$cert_dir"
openssl req -x509 -newkey rsa:2048 -nodes -days 7 \
  -keyout "$cert_dir/key.pem" -out "$cert_dir/cert.pem" \
  -subj '/CN=127.0.0.1' -addext 'subjectAltName=IP:127.0.0.1'
python -m scripts.engineering.dev mock-metrics \
  --certfile "$cert_dir/cert.pem" --keyfile "$cert_dir/key.pem"
```

From another terminal, use the same certificate path to verify the server:

```bash
curl --cacert /path/to/cert.pem https://127.0.0.1:8000/health
curl --cacert /path/to/cert.pem https://127.0.0.1:8000/metrics
```

For a local Prometheus scraper, use `scheme: https` and set
`tls_config.ca_file` to the trusted certificate (or its issuing CA). Missing
or invalid certificate/key files fail startup. Plaintext HTTP is rejected.
Delete the temporary certificate and private key when no longer needed.

## Other Files

| File                                                         | Description                                                                               |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| `scripts/engineering/dev/run_tests.sh`                       | Run tests (shell variant)                                                                 |
| `scripts/engineering/dev/run_tests.ps1`                      | Run tests (PowerShell variant)                                                            |
| `scripts/engineering/dev/run_mypy.sh`                        | Run mypy with local-environment fallbacks (shell variant)                                 |
| `scripts/engineering/dev/run_mypy.ps1`                       | Run mypy with local-environment fallbacks (PowerShell variant)                            |
| `scripts/engineering/dev/pretest_guardrails.sh`              | Run cleanup + repo/docs/memory/architecture preflight before broad bash pytest runs       |
| `scripts/engineering/dev/run_pytest.sh`                      | Run pytest directly                                                                       |
| `scripts/engineering/dev/run_pytest.ps1`                     | Run pytest directly (PowerShell variant)                                                  |
| `scripts/engineering/dev/run_pytest_sharded.sh`              | Run the recommended path-based pytest shard plan (shell variant)                          |
| `scripts/engineering/dev/quality_gate_probe.py`              | Diagnose narrow pytest/mypy startup latency and timeout behavior                          |
| `scripts/engineering/dev/quarantine_explorer_mock_server.py` | Start mock `/ops/quarantine/*` endpoints for Silver Reject Explorer smoke checks          |
| `scripts/engineering/dev/setup_env_windows.ps1`              | Create/update the stable Windows virtualenv at `.venv-win`                                |
| `scripts/engineering/dev/setup_env_wsl.sh`                   | Create/update the stable WSL virtualenv outside the repo (default: `$HOME/.venvs/bioetl`) |
| `scripts/engineering/dev/.wsl-vpn-fix.ps1`                   | Recover Windows-side VPN proxy settings for WSL interoperability                          |
| `scripts/engineering/dev/.setup_wsl_codex.sh`                | WSL/Codex DNS and connectivity bootstrap helper for the documented WSL setup flow         |

## WSL setup

Canonical entrypoint: `scripts/engineering/dev/setup_bioetl_wsl.ps1`.
