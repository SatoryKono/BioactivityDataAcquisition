#Requires -Version 5.1
<#
.SYNOPSIS
  Apply Docker-stable MCP posture on this host (profile + orphan cleanup).

.DESCRIPTION
  1) Regenerates *local* IDE MCP projections with --profile stable|core
     (tracked .mcp.json stays full SSOT).
  2) Stops/removes orphan mcp/* / docker-mcp labeled containers.
  3) Optionally runs ensure-stable for bioetl (+ neo4j).

.EXAMPLE
  .\scripts\ops\runtime\docker\apply-docker-stable-mcp.ps1
  .\scripts\ops\runtime\docker\apply-docker-stable-mcp.ps1 -McpProfile core -WithNeo4j
#>
[CmdletBinding()]
param(
    [ValidateSet('stable', 'shared', 'core', 'ops', 'graph', 'full')]
    [Alias('Profile')]
    [string]$McpProfile = 'stable',
    [ValidateSet('stdio', 'shared', 'hybrid')]
    [string]$TransportMode = 'stdio',
    [switch]$WithSharedMcp,
    [switch]$WithNeo4j,
    [switch]$SkipEnsureStable,
    [switch]$SkipSetupMcp,
    [switch]$KillHostGateways,
    # Remove any non-bioetl container (Toolkit thrash / digest-only images).
    [switch]$ForceAllForeign
)

$ErrorActionPreference = 'Continue'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
Set-Location $Root

if ($WithSharedMcp -and $TransportMode -eq 'stdio') {
    $TransportMode = 'shared'
    if ($McpProfile -eq 'stable') { $McpProfile = 'shared' }
}

Write-Host "=== apply-docker-stable-mcp profile=$McpProfile transport=$TransportMode ==="

if ($WithSharedMcp) {
    $startShared = Join-Path $Root 'scripts\ops\runtime\mcp\start-shared.ps1'
    if (Test-Path $startShared) {
        $selectShared = @'
import json
import sys

from scripts.ai.codex.setup_mcp import (
    MCP_PROFILES,
    MCP_SHARED_SERVER_ENDPOINTS,
    mcp_profile_requirements,
)

profile = sys.argv[1]
selected = MCP_PROFILES[profile]
required, optional = mcp_profile_requirements(
    profile, selected if selected is not None else tuple(MCP_SHARED_SERVER_ENDPOINTS)
)
print(json.dumps({
    "required": ",".join(name for name in required if name in MCP_SHARED_SERVER_ENDPOINTS),
    "optional": ",".join(name for name in optional if name in MCP_SHARED_SERVER_ENDPOINTS),
}))
'@
        $serverPlan = $selectShared | & python - $McpProfile
        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($serverPlan)) {
            throw "Cannot select shared MCP servers for profile '$McpProfile'."
        }
        $groups = $serverPlan | ConvertFrom-Json -ErrorAction Stop
        if (-not $groups.required -and -not $groups.optional) {
            throw "Profile '$McpProfile' has no shared MCP servers."
        }
        foreach ($group in @('required', 'optional')) {
            $servers = $groups.$group
            if (-not $servers) { continue }
            $startArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $startShared, '-Servers', $servers)
            if ($group -eq 'optional' -and $groups.required) { $startArgs += '-SkipPrewarm' }
            Write-Host "Starting $group shared MCP servers for profile '$McpProfile'..."
            & powershell.exe @startArgs 2>&1 | ForEach-Object { Write-Host $_ }
            $startExit = $LASTEXITCODE
            if ($startExit -eq 0) { continue }
            $failure = "Startup failed for $group shared MCP servers in profile '$McpProfile' (exit code $startExit)."
            if ($group -eq 'required') { throw $failure }
            Write-Warning $failure
        }
    } else {
        Write-Warning "start-shared.ps1 not found: $startShared"
    }
}

if (-not $SkipSetupMcp) {
    $setup = Join-Path $Root 'scripts\ai\codex\setup_mcp.py'
    if (Test-Path $setup) {
        Write-Host "Materializing local MCP projections with --profile $McpProfile --transport-mode $TransportMode ..."
        # Tracked portable inventory remains full; only local IDE projections filter.
        $prevPy = $env:PYTHONPATH
        if ($prevPy) {
            $env:PYTHONPATH = "$Root;$prevPy"
        } else {
            $env:PYTHONPATH = $Root
        }
        try {
            & python $setup --profile $McpProfile --transport-mode $TransportMode --skip-codex-validation 2>&1 | ForEach-Object { Write-Host $_ }
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "setup_mcp.py exited $LASTEXITCODE (local projections may be partial)"
            }
        } finally {
            if ($null -eq $prevPy) {
                Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
            } else {
                $env:PYTHONPATH = $prevPy
            }
        }
    } else {
        Write-Warning "setup_mcp.py not found: $setup"
    }
}

$cleanup = Join-Path $PSScriptRoot 'cleanup-mcp-orphans.ps1'
if (Test-Path $cleanup) {
    Write-Host 'Cleaning MCP orphan containers...'
    $cargs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $cleanup, '-IncludeGatewayHint')
    if ($KillHostGateways) { $cargs += '-KillHostGateways' }
    if ($ForceAllForeign) { $cargs += '-ForceAllForeign' }
    & powershell.exe @cargs
}

if (-not $SkipEnsureStable) {
    $ensure = Join-Path $PSScriptRoot 'ensure-stable.ps1'
    $ensureArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ensure, '-SkipHostHarden')
    if ($WithNeo4j) { $ensureArgs += '-WithNeo4j' }
    Write-Host 'Ensuring BioETL stacks (no WSL hard restart)...'
    $p = Start-Process -FilePath 'powershell.exe' -ArgumentList $ensureArgs `
        -WorkingDirectory $Root -Wait -PassThru -NoNewWindow
    if ($p.ExitCode -ne 0) {
        Write-Warning "ensure-stable exit=$($p.ExitCode)"
        exit $p.ExitCode
    }
}

Write-Host @"

Done. Docker-stable MCP posture:
  - Local IDE MCP profile=$McpProfile transport=$TransportMode
  - Shared plane: $(if ($WithSharedMcp) { 'start-shared invoked' } else { 'not requested (-WithSharedMcp)' })
  - Orphan mcp/* containers removed (bioetl-* / bioetl.mcp.shared protected)
  - BioETL stacks: ensure-stable (unless -SkipEnsureStable)

Restart AI clients (Grok/Cursor/Codex) so they reload MCP config.
Tracked .mcp.json remains the full portable inventory by design.
See docs/00-project/ai/agents/policy/MCP_SHARED_RUNTIME.md
"@
exit 0
