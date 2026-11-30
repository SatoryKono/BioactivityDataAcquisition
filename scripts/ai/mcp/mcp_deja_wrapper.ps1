#!/usr/bin/env pwsh
param([switch]$AttachRegistered)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "../../..")).Path
if ($AttachRegistered) {
    . (Join-Path $PSScriptRoot "support/run_owned_stdio.ps1")
    $profileRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::UserProfile)
    $manifestPath = Join-Path $profileRoot '.config\pc-agent\codex-routes.json'
    $manifestFile = Get-Item -LiteralPath $manifestPath -ErrorAction Stop
    if ($manifestFile.PSIsContainer -or $manifestFile.Length -gt 65536 -or
        ($manifestFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Registered Deja requires a regular native route manifest.'
    }
    $manifest = Get-Content -LiteralPath $manifestFile.FullName -Raw | ConvertFrom-Json
    $registration = $manifest.entries.deja
    $nativeArgs = @($registration.args)
    if ($manifest.schema -ne 1 -or $manifest.git_common -ne (Join-Path $repoRoot '.git') -or
        $nativeArgs.Count -ne 6 -or ($nativeArgs[0..2] -join ' ') -cne '-I -S -B' -or
        $nativeArgs[3] -notmatch '^[A-Za-z]:[\\/].*[\\/]deja-owner\.py$' -or
        $nativeArgs[4] -cne 'client' -or $nativeArgs[5] -cnotmatch '\A[a-z0-9_-]+\z' -or
        $registration.command -notmatch '^[A-Za-z]:[\\/].*[\\/]python\.exe$') {
        throw 'Registered Deja route does not match the project or attach policy.'
    }
    $python = Get-Item -LiteralPath $registration.command -ErrorAction Stop
    if ($python.PSIsContainer -or ($python.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        (Get-AuthenticodeSignature -LiteralPath $python.FullName -ErrorAction Stop).Status -ne 'Valid') {
        throw 'Registered Deja requires a signed base Python.'
    }
    $bootstrap = @'
from pathlib import Path
import sys

workspace = Path(sys.argv[1])
sys.path.insert(0, str(workspace))
from scripts.ops.runtime.mcp.shared_deja_owner import run_registered_deja_stdio
raise SystemExit(run_registered_deja_stdio(workspace))
'@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($bootstrap))
    $eval = "exec(__import__('base64').b64decode('$encoded'))"
    $arguments = '-I -S -B -c "' + $eval + '" "' + $repoRoot + '"'
    exit (Invoke-OwnedMcpStdio -Python $python.FullName -Arguments $arguments)
}
. (Join-Path $PSScriptRoot "support/load_repo_env.ps1")
$env:BIOETL_SKIP_ENV_LOCAL = "1"
Import-BioetlRepoEnv -RepoRoot $repoRoot
Remove-Item Env:BIOETL_SKIP_ENV_LOCAL -ErrorAction SilentlyContinue
. (Join-Path $PSScriptRoot "support/token_validation.ps1")

if (-not $env:NPM_CONFIG_CACHE) {
    $env:NPM_CONFIG_CACHE = Join-Path $repoRoot ".cache/npm-cache"
}

# Auto-recall path configuration
$env:DEJA_AUTO_RECALL_PATH = Join-Path $repoRoot "AGENTS.md"

Exit-McpValidateOnly -ServerName "deja"

# Package: @vshulcz/deja-vu (bin: deja). MCP transport is the `mcp` subcommand
# (not `--stdio` — that flag is invalid for this CLI).
& npx -y "@vshulcz/deja-vu@0.17.0" mcp
exit $LASTEXITCODE
