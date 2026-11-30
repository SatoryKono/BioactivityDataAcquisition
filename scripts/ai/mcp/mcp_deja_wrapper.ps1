#!/usr/bin/env pwsh
param([switch]$AttachRegistered)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-DejaPhysicalGitItem([string]$Path) {
    if ($Path -notmatch '\A[A-Za-z]:[\\/]' -or $Path.Substring(2).Contains(':')) {
        throw 'Registered Deja requires a local absolute Git path.'
    }
    $ancestors = [Collections.Generic.Stack[string]]::new()
    for ($part = [IO.Path]::GetFullPath($Path); $part; $part = [IO.Path]::GetDirectoryName($part)) {
        $ancestors.Push($part)
    }
    while ($ancestors.Count -gt 0) {
        $item = Get-Item -LiteralPath ($ancestors.Pop()) -Force -ErrorAction Stop
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Registered Deja Git path traverses a reparse point.'
        }
    }
    return $item
}

function Read-DejaGitPath([string]$Path, [string]$Base, [string]$Prefix = '') {
    $marker = Get-DejaPhysicalGitItem $Path
    if ($marker.PSIsContainer -or $marker.Length -gt 8192) {
        throw 'Invalid registered Deja Git marker.'
    }
    $text = (Get-Content -LiteralPath $marker.FullName -Raw -Encoding UTF8).Trim()
    if (-not $text.StartsWith($Prefix, [StringComparison]::Ordinal) -or $text.Length -le $Prefix.Length) {
        throw 'Invalid registered Deja Git marker.'
    }
    $target = $text.Substring($Prefix.Length)
    if ($target -notmatch '\A[^\r\n\x00]+\z') { throw 'Invalid registered Deja Git path.' }
    if ($target -notmatch '\A[A-Za-z]:[\\/]') {
        if ([IO.Path]::IsPathRooted($target)) { throw 'Invalid registered Deja Git path.' }
        $target = Join-Path $Base $target
    }
    return [IO.Path]::GetFullPath($target)
}

function Assert-DejaGitCommonDirectory([string]$Workspace, [string]$Expected) {
    $common = Get-DejaPhysicalGitItem $Expected
    if (-not $common.PSIsContainer) { throw 'Registered Deja Git common directory is invalid.' }
    $marker = Get-DejaPhysicalGitItem (Join-Path $Workspace '.git')
    if ($marker.PSIsContainer) {
        if ($marker.FullName -ne $common.FullName) {
            throw 'Registered Deja belongs to another Git repository.'
        }
        return
    }

    $gitDir = Read-DejaGitPath $marker.FullName $Workspace 'gitdir: '
    if ([IO.Path]::GetDirectoryName($gitDir) -ne (Join-Path $common.FullName 'worktrees')) {
        throw 'Registered Deja belongs to another Git repository.'
    }
    if ((Read-DejaGitPath (Join-Path $gitDir 'gitdir') $gitDir) -ne $marker.FullName -or
        (Read-DejaGitPath (Join-Path $gitDir 'commondir') $gitDir) -ne $common.FullName) {
        throw 'Registered Deja linked worktree Git metadata differs.'
    }
}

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
    if ($manifest.schema -ne 1) { throw 'Unknown registered Deja route schema.' }
    Assert-DejaGitCommonDirectory -Workspace $repoRoot -Expected $manifest.git_common
    $registration = $manifest.entries.deja
    $nativeArgs = @($registration.args)
    if ($nativeArgs.Count -ne 6 -or ($nativeArgs[0..2] -join ' ') -cne '-I -S -B' -or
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
